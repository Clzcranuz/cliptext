
import pytest
from fastapi.testclient import TestClient

from cliptext.app import create_app
from cliptext.jobs import JobStore, Busy
from cliptext.media import MediaError


def completed(store, title='影片'):
    job = store.reserve(title, 'zh', False)
    (store.directory / job['id'] / 'transcript.txt').write_text('原文不可變')
    store.update(job['id'], status='complete', text='原文不可變')
    store.active = None
    return job['id']


def test_groups_titles_and_trash_survive_restart_without_rewriting_jobs(tmp_path):
    store = JobStore(tmp_path)
    try:
        key = completed(store)
        before = (tmp_path/key/'job.json').read_bytes()
        group = store.create_group('  健身  ')
        store.rename(key, '  我的動作  ')
        store.manage([key], 'move', group['id'])
        store.manage([key], 'trash')
        assert store.listing() == []
        with pytest.raises(KeyError):
            store.get(key)
        state = store.library_state()
        assert state['jobs'][0]['title'] == '我的動作'
        assert state['jobs'][0]['deleted_at']
        assert (tmp_path/key/'job.json').read_bytes() == before
    finally:
        store.close()
    restarted = JobStore(tmp_path)
    try:
        restarted.manage([key], 'restore')
        assert restarted.get(key)['group_id'] == group['id']
        assert restarted.get(key)['title'] == '我的動作'
        assert restarted.get(key)['original_title'] == '影片'
        assert (tmp_path/key/'transcript.txt').read_text() == '原文不可變'
        restarted.rename_group(group['id'], '訓練')
        restarted.remove_group(group['id'])
        assert restarted.get(key)['group_id'] is None
        assert restarted.listing()[0]['text'] == '原文不可變'
    finally:
        restarted.close()


def test_batch_rejection_is_all_or_nothing_and_busy_jobs_cannot_be_trashed(tmp_path):
    store = JobStore(tmp_path)
    try:
        key = completed(store)
        active = store.reserve('處理中', 'zh', False)['id']
        for action in ['trash', 'move']:
            with pytest.raises(Busy):
                store.manage([key, active], action)
            assert not store.get(key)['deleted_at']
        with pytest.raises(KeyError):
            store.manage([key, 'missing'], 'trash')
        assert not store.get(key)['deleted_at']
        with pytest.raises(MediaError):
            store.manage([key], 'move', 'missing-group')
        assert store.get(key)['group_id'] is None
    finally:
        store.close()


def test_group_validation_and_failed_disk_write_preserve_state(tmp_path, monkeypatch):
    store = JobStore(tmp_path)
    try:
        key = completed(store)
        group = store.create_group('運動')
        for name in ['', '  ', 'x'*61, '運動']:
            with pytest.raises(MediaError):
                store.create_group(name)
        monkeypatch.setattr(store, '_save_library', lambda state: (_ for _ in ()).throw(OSError('disk full')))
        with pytest.raises(OSError):
            store.manage([key], 'move', group['id'])
        assert store.get(key)['group_id'] is None
    finally:
        store.close()


def test_corrupt_library_is_not_silently_reset(tmp_path):
    (tmp_path/'library.json').write_text('{broken')
    with pytest.raises(MediaError):
        JobStore(tmp_path)
    assert (tmp_path/'library.json').read_text() == '{broken'


def test_real_api_management_auth_validation_and_download_restore(tmp_path):
    app = create_app(tmp_path, worker=lambda *args: None)
    with TestClient(app, base_url='http://127.0.0.1:8766') as client:
        key = completed(app.state.store)
        assert client.post('/api/groups', json={'name':'健身'}).status_code == 403
        client.headers['X-Clip-Token'] = client.get('/api/config').json()['token']
        group = client.post('/api/groups', json={'name':'健身'}).json()
        assert client.patch('/api/jobs/'+key, json={'title':'動作整理'}).status_code == 200
        assert client.post('/api/library/jobs', json={'ids':[key], 'action':'move', 'group_id':group['id']}).status_code == 200
        assert client.patch('/api/jobs/'+key, json={'title':'','status':'complete'}).status_code == 422
        assert client.patch('/api/jobs/'+key, json={'title':'不能半改','group_id':'missing'}).status_code == 400
        assert client.get('/api/jobs/'+key).json()['title'] == '動作整理'
        assert client.delete('/api/jobs/'+key).status_code == 200
        assert client.get('/api/jobs/'+key).status_code == 404
        assert client.get('/api/jobs/'+key+'/download/txt').status_code == 404
        assert len(client.get('/api/library').json()['jobs']) == 1
        assert client.post('/api/library/jobs', json={'ids':[key], 'action':'restore'}).status_code == 200
        assert client.get('/api/jobs/'+key+'/download/txt').text == '原文不可變'
        assert client.patch('/api/groups/'+group['id'], json={'name':'訓練'}).status_code == 200
        assert client.delete('/api/groups/'+group['id']).status_code == 200
        assert client.get('/api/jobs/'+key).json()['group_id'] is None
        assert client.post('/api/library/jobs', json={'ids':[], 'action':'trash'}).status_code == 422
        assert client.post('/api/library/jobs', json={'ids':[key], 'action':'purge'}).status_code == 422


def test_batch_accepts_every_selected_item_beyond_five_hundred(tmp_path):
    app = create_app(tmp_path, worker=lambda *args: None)
    with TestClient(app, base_url='http://127.0.0.1:8766') as client:
        keys = [completed(app.state.store, f'影片{i}') for i in range(501)]
        client.headers['X-Clip-Token'] = client.get('/api/config').json()['token']
        response = client.post('/api/library/jobs', json={'ids':keys, 'action':'trash'})
        assert response.status_code == 200
        assert client.get('/api/jobs').json() == []
        assert client.post('/api/library/jobs', json={'ids':keys, 'action':'restore'}).status_code == 200
        assert len(client.get('/api/jobs').json()) == 501
