import time
from pathlib import Path
from fastapi.testclient import TestClient
from cliptext import app as module


def test_repair_profile_requires_both_local_assets_before_reserving(tmp_path,monkeypatch):
    monkeypatch.setattr(module,'ROOT',tmp_path)
    app=module.create_app(tmp_path/'jobs',worker=lambda *a:None)
    with TestClient(app,base_url="http://127.0.0.1:8766") as client:
        token=client.get('/api/config').json()['token']
        result=client.post('/api/jobs',headers={'X-Clip-Token':token},data={'language':'zh','profile':'speech-repair'},files={'file':('x.mp4',b'video','video/mp4')})
        assert result.status_code==400
        assert client.get('/api/jobs').json()==[]


def test_repair_profile_is_persisted_and_unknown_profile_rejected(tmp_path,monkeypatch):
    monkeypatch.setattr(module,'ROOT',tmp_path)
    for name in ('data/models/whisper-large-v3-turbo/config.json','data/models/whisper-large-v3-turbo/weights.safetensors','data/models/silero-vad.jit'):
        p=tmp_path/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'fixture')
    seen=[]
    def worker(store,jid,cancel):
        seen.append(store.get(jid).get('speech_profile'));store.update(jid,status='complete')
    app=module.create_app(tmp_path/'jobs',worker=worker)
    with TestClient(app,base_url="http://127.0.0.1:8766") as client:
        token=client.get('/api/config').json()['token'];headers={'X-Clip-Token':token}
        result=client.post('/api/jobs',headers=headers,data={'language':'zh','profile':'speech-repair'},files={'file':('x.mp4',b'video','video/mp4')})
        assert result.status_code==202
        for _ in range(100):
            if seen:break
            time.sleep(.005)
        assert seen==['speech-repair']
        assert result.json()['speech_profile']=='speech-repair'
        assert client.post('/api/jobs',headers=headers,data={'language':'zh','profile':'pretend-complete'},files={'file':('x.mp4',b'video','video/mp4')}).status_code==422
