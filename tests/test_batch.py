"""Queue admission/lifecycle with injected workers; no external downloads/inference."""
import threading
import time

import pytest
from fastapi.testclient import TestClient

from cliptext.app import create_app
from cliptext.jobs import JobStore
from cliptext.media import MediaError


def wait_until(predicate):
    for _ in range(300):
        if predicate():
            return
        time.sleep(.01)
    assert predicate()


def session(tmp_path, worker):
    app = create_app(tmp_path, worker=worker)
    client = TestClient(app, base_url='http://localhost')
    client.headers['X-Clip-Token'] = client.get('/api/config').json()['token']
    return client, app.state.store


def held_worker(store, key, cancel):
    cancel.wait(3)
    store.update(key, status='cancelled', stage='已取消')


def test_twenty_links_admitted_and_over_limit_creates_nothing(tmp_path):
    client, store = session(tmp_path, held_worker)
    with client:
        assert client.get('/api/config').json()['max_batch_links'] == 20
        response = client.post('/api/batches', json={'text':'\n'.join(f'https://example.com/{i}' for i in range(21))})
        assert response.status_code == 400
        assert client.get('/api/jobs').json() == []
        response = client.post('/api/batches', json={'text':'\n'.join(f'https://example.com/{i}' for i in range(20))})
        assert response.status_code == 202
        jobs = response.json()['jobs']
        assert len(jobs) == 20
        assert [j['batch_index'] for j in jobs] == list(range(1,21))
        assert len({j['batch_id'] for j in jobs}) == 1
        assert client.post('/api/batches', json={'text':'https://example.com/overflow'}).status_code == 409
        assert len(client.get('/api/jobs').json()) == 20


@pytest.mark.parametrize('text', ['', '沒有網址', 'https://example.com/a\nhttp://127.0.0.1/v',
    'https://example.com/a\nhttps://localhost/v', 'https://example.com/a\nhttps://user:secret@example.com/v'])
def test_invalid_batch_rejected_before_any_job(tmp_path, text):
    client, store = session(tmp_path, held_worker)
    with client:
        assert client.post('/api/batches', json={'text':text}).status_code in (400,422)
        assert store.listing() == []


def test_full_shares_deduplicated_and_order_options_preserved(tmp_path):
    client, store = session(tmp_path, held_worker)
    with client:
        response = client.post('/api/batches', json={'text':'1.23 复制打开抖音 https://v.douyin.com/one/ 03/04\n小紅書 https://www.xiaohongshu.com/explore/two?xsec_token=abc。\nhttps://v.douyin.com/one/', 'language':'zh', 'analyze':False})
        assert response.status_code == 202
        jobs = response.json()['jobs']
        assert [j['url'] for j in jobs] == ['https://v.douyin.com/one/', 'https://www.xiaohongshu.com/explore/two?xsec_token=abc']
        assert all(j['language']=='zh' and not j['analyze'] for j in jobs)


def test_failure_continues_and_queued_cancel_never_runs(tmp_path):
    entered = threading.Event()
    release = threading.Event()
    seen = []
    def worker(store, key, cancel):
        seen.append(store.get(key)['batch_index'])
        if len(seen) == 1:
            entered.set()
            assert release.wait(3)
            raise MediaError('故意失敗的測試輸入')
        store.update(key, status='complete', stage='完成')
    client, store = session(tmp_path, worker)
    with client:
        jobs = client.post('/api/batches', json={'text':'\n'.join(f'https://example.com/{i}' for i in range(3))}).json()['jobs']
        assert entered.wait(2)
        try:
            assert client.post(f"/api/jobs/{jobs[1]['id']}/cancel").status_code == 200
            assert store.get(jobs[1]['id'])['status'] == 'cancelled'
            assert client.delete(f"/api/jobs/{jobs[2]['id']}").status_code == 409
            # Reloaded HTTP state retains all pending records.
            assert len(client.get('/api/library').json()['jobs']) == 3
        finally:
            release.set()
        wait_until(lambda: not store.events)
        assert seen == [1,3]
        assert [store.get(j['id'])['status'] for j in jobs] == ['failed','cancelled','complete']


def test_batch_queues_after_existing_upload_and_never_overlaps(tmp_path):
    first = threading.Event()
    release = threading.Event()
    seen = []
    def worker(store, key, cancel):
        seen.append(key)
        if len(seen)==1:
            first.set()
            assert release.wait(3)
        store.update(key,status='complete',stage='完成')
    client, store = session(tmp_path, worker)
    with client:
        single = client.post('/api/jobs',files={'file':('a.mp4',b'x')}).json()
        assert first.wait(2)
        try:
            batch = client.post('/api/batches',json={'text':'https://example.com/1\nhttps://example.com/2'}).json()['jobs']
            assert seen == [single['id']]
            assert client.post('/api/jobs',files={'file':('b.mp4',b'x')}).status_code == 409
        finally:
            release.set()
        wait_until(lambda: not store.events)
        assert seen == [single['id']] + [j['id'] for j in batch]


def test_restart_marks_queue_interrupted_without_network_calls(tmp_path):
    client, store = session(tmp_path, held_worker)
    with client:
        jobs = client.post('/api/batches',json={'text':'https://example.com/1\nhttps://example.com/2'}).json()['jobs']
        restarted = JobStore(tmp_path)
        try:
            assert all(restarted.get(j['id'])['status']=='interrupted' for j in jobs)
            assert restarted.active is None
        finally:
            restarted.close()


def test_batch_security_and_unknown_options(tmp_path):
    client, store = session(tmp_path, held_worker)
    with client:
        body = {'text':'https://example.com/v'}
        assert client.post('/api/batches',json=body,headers={'X-Clip-Token':'wrong'}).status_code == 403
        assert client.post('/api/batches',json=body,headers={'Origin':'https://evil.example'}).status_code == 403
        assert client.post('/api/batches',json={**body,'language':'invalid'}).status_code == 422
        assert client.post('/api/batches',json={**body,'extra':True}).status_code == 422
        assert store.listing() == []


def test_all_twenty_finish_serially_with_distinct_outputs(tmp_path):
    concurrent = 0
    maximum = 0
    sequence = []
    def worker(store, key, cancel):
        nonlocal concurrent, maximum
        concurrent += 1
        maximum = max(maximum, concurrent)
        job = store.get(key)
        sequence.append(job['batch_index'])
        text = f"測試逐字稿 {job['batch_index']}"
        (store.directory / key / 'transcript.txt').write_text(text)
        time.sleep(.005)
        store.update(key, status='complete', stage='完成', text=text)
        concurrent -= 1
    client, store = session(tmp_path, worker)
    with client:
        jobs = client.post('/api/batches',json={'text':'\n'.join(f'https://example.com/{i}' for i in range(20))}).json()['jobs']
        wait_until(lambda: not store.events)
        assert maximum == 1
        assert sequence == list(range(1,21))
        assert all(store.get(j['id'])['status']=='complete' for j in jobs)
        assert len({client.get(f"/api/jobs/{j['id']}/download/txt").text for j in jobs}) == 20


def test_cancel_running_continues_next_and_frees_capacity(tmp_path):
    entered = threading.Event()
    seen = []
    def worker(store,key,cancel):
        seen.append(key)
        if len(seen)==1:
            entered.set()
            assert cancel.wait(3)
            from cliptext.media import Cancelled
            raise Cancelled()
        store.update(key,status='complete',stage='完成')
    client, store = session(tmp_path, worker)
    with client:
        jobs = client.post('/api/batches',json={'text':'https://example.com/1\nhttps://example.com/2'}).json()['jobs']
        assert entered.wait(2)
        assert client.post(f"/api/jobs/{jobs[0]['id']}/cancel").status_code==200
        wait_until(lambda: not store.events)
        assert seen==[j['id'] for j in jobs]
        assert store.get(jobs[0]['id'])['status']=='cancelled'
        assert store.get(jobs[1]['id'])['status']=='complete'
        assert client.post('/api/batches',json={'text':'https://example.com/3'}).status_code==202


def test_failed_admission_rolls_back_before_worker_starts(tmp_path,monkeypatch):
    started = []
    client, store = session(tmp_path,lambda *args: started.append(True))
    original = store._save
    count = 0
    def save(job):
        nonlocal count
        count += 1
        if count == 2:
            raise OSError('simulated full disk')
        original(job)
    monkeypatch.setattr(store,'_save',save)
    try:
        with pytest.raises(OSError):
            store.enqueue(['https://example.com/1','https://example.com/2'],'auto',False,lambda *args: started.append(True))
        assert store.listing()==[]
        assert store.events=={}
        assert list(tmp_path.glob('*/job.json'))==[]
        assert started==[]
    finally:
        store.close()


def test_scheduling_failure_rolls_back_all_before_worker(tmp_path,monkeypatch):
    seen = []
    client, store = session(tmp_path,lambda *args: seen.append(True))
    original = store.executor.submit
    count = 0
    def submit(*args,**kwargs):
        nonlocal count
        count += 1
        if count == 2:
            raise RuntimeError('simulated executor rejection')
        return original(*args,**kwargs)
    monkeypatch.setattr(store.executor,'submit',submit)
    try:
        with pytest.raises(RuntimeError):
            store.enqueue(['https://example.com/1','https://example.com/2'],'auto',False,lambda *args: seen.append(True))
    finally:
        store.close()
    assert seen == []
    assert store.listing() == []
    assert store.events == {}
    assert list(tmp_path.glob('*/job.json')) == []


def test_batch_cannot_overtake_file_still_being_received(tmp_path):
    from cliptext.jobs import Busy
    store = JobStore(tmp_path)
    upload = store.reserve('upload.mp4','auto',False)
    started = []
    try:
        with pytest.raises(Busy,match='接收檔案'):
            store.enqueue(['https://example.com/1'],'auto',False,lambda *args: started.append(True))
        assert store.active == upload['id']
        assert len(store.listing()) == 1
        assert started == []
    finally:
        store.discard(upload['id'])
        store.close()
