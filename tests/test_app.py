import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from cliptext.app import create_app
from cliptext.jobs import JobStore


@pytest.fixture
def client(tmp_path):
    # Hold the expensive external media pipeline; real admission and storage still run.
    def wait_worker(store, job_id, cancel):
        cancel.wait(5)
        store.update(job_id, status='cancelled', stage='已取消')
    app = create_app(tmp_path, worker=wait_worker)
    with TestClient(app, base_url='http://localhost') as client:
        client.headers['X-Clip-Token'] = client.get('/api/config').json()['token']
        yield client


def test_upload_requires_session_token(client):
    client.headers.pop('X-Clip-Token')
    response = client.post('/api/jobs', files={'file': ('movie.mp4', b'video')})
    assert response.status_code == 403
    assert client.get('/api/jobs').json() == []


def test_host_header_rejects_other_websites(client):
    assert client.get('/api/config', headers={'Host': 'evil.example'}).status_code == 400


def test_empty_input_and_unsafe_url_do_not_create_job(client):
    assert client.post('/api/jobs').status_code == 400
    assert client.post('/api/jobs', data={'url': 'http://127.0.0.1:1234'}).status_code == 400
    assert client.get('/api/jobs').json() == []


def test_one_job_at_a_time_and_cancel(client):
    created = client.post('/api/jobs', files={'file': ('../測試.mp4', b'video')})
    assert created.status_code == 202
    job = created.json()
    assert '/' not in job['title']
    assert client.post('/api/jobs', files={'file': ('second.mp4', b'video')}).status_code == 409
    assert client.delete(f"/api/jobs/{job['id']}").status_code == 409
    assert client.post(f"/api/jobs/{job['id']}/cancel").status_code == 200
    for _ in range(100):
        if client.get(f"/api/jobs/{job['id']}").json()['status'] == 'cancelled':
            break
        time.sleep(0.01)
    assert client.delete(f"/api/jobs/{job['id']}").status_code == 200
    assert client.get(f"/api/jobs/{job['id']}").status_code == 404


def test_dual_input_and_unsupported_file_are_rejected(client):
    assert client.post('/api/jobs', data={'url': 'https://example.com/v.mp4'}, files={'file': ('a.mp4', b'x')}).status_code == 400
    assert client.post('/api/jobs', files={'file': ('index.m3u8', b'#EXTM3U')}).status_code == 400
    assert client.get('/api/jobs').json() == []


def test_download_only_allows_known_artifacts(client):
    job = client.post('/api/jobs', files={'file': ('a.mp4', b'video')}).json()
    assert client.get(f"/api/jobs/{job['id']}/download/job.json").status_code == 404
    assert client.get(f"/api/jobs/{job['id']}/download/txt").status_code == 404


def test_restart_marks_unfinished_job_interrupted(tmp_path):
    store = JobStore(tmp_path)
    job = store.reserve('sample', 'auto', False)
    restarted = JobStore(tmp_path)
    assert restarted.get(job['id'])['status'] == 'interrupted'
    assert restarted.active is None
    store.close()
    restarted.close()


def test_port_stripped_loopback_origin_requires_same_origin_metadata(client):
    response = client.post('/api/jobs', data={'url':'https://example.com/video.mp4'}, headers={
        'Host':'127.0.0.1:8766', 'Origin':'http://127.0.0.1', 'Sec-Fetch-Site':'same-origin'})
    assert response.status_code == 202
    assert response.json()['url']=='https://example.com/video.mp4'


@pytest.mark.parametrize('origin,site', [
    ('http://127.0.0.1','same-site'),
    ('http://127.0.0.1','cross-site'),
    ('http://127.0.0.1','none'),
    ('http://127.0.0.1',''),
    ('http://127.0.0.1:8765','same-origin'),
    ('http://evil.example','same-origin'),
    ('null','same-origin'),
])
def test_origin_compatibility_never_accepts_other_sites_or_ports(client,origin,site):
    response=client.post('/api/jobs',data={'url':'https://example.com/video.mp4'},headers={
        'Host':'127.0.0.1:8766','Origin':origin,'Sec-Fetch-Site':site})
    assert response.status_code==403
    assert client.get('/api/jobs').json()==[]


@pytest.mark.parametrize('secret',[None,'invalid'])
def test_origin_compatibility_still_requires_secret_token(client,secret):
    client.headers.pop('X-Clip-Token')
    if secret is not None:
        client.headers['X-Clip-Token']=secret
    response=client.post('/api/jobs',data={'url':'https://example.com/video.mp4'},headers={
        'Host':'127.0.0.1:8766','Origin':'http://127.0.0.1','Sec-Fetch-Site':'same-origin'})
    assert response.status_code==403
    assert client.get('/api/jobs').json()==[]


@pytest.mark.parametrize('host',['127.0.0.1:8765','localhost:8766','evil.example:8766'])
def test_port_stripped_compatibility_is_limited_to_exact_loopback_host(client,host):
    response=client.post('/api/jobs',data={'url':'https://example.com/video.mp4'},headers={
        'Host':host,'Origin':'http://127.0.0.1','Sec-Fetch-Site':'same-origin'})
    assert response.status_code==403
    assert client.get('/api/jobs').json()==[]


def test_normal_exact_origin_still_works_without_fetch_metadata(client):
    response=client.post('/api/jobs',data={'url':'https://example.com/video.mp4'},headers={
        'Host':'127.0.0.1:8766','Origin':'http://127.0.0.1:8766'})
    assert response.status_code==202
