import hashlib,json,time
from pathlib import Path
from fastapi.testclient import TestClient
from cliptext import app as module
from cliptext.complete_audio import voice_intervals


def setup(tmp_path,monkeypatch):
    monkeypatch.setattr(module,'ROOT',tmp_path)
    for name in ['whisper-large-v3-turbo/config.json','whisper-large-v3-turbo/weights.safetensors','silero-vad.jit']:
        p=tmp_path/'data/models'/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'fixture')
    def worker(store,jid,cancel):
        directory=store.directory/jid
        probabilities=[.9 if 1 <= n*.032 < 9.25 else .01 for n in range(625)]
        audit={'probabilities':probabilities,'frame_seconds':.032,'speech_intervals':voice_intervals(probabilities,20.)}
        data=json.dumps(audit).encode();(directory/'voice-activity.json').write_bytes(data)
        result={'repair_profile':'local-turbo-vad-v1','processed_seconds':20.,'text':'口述','segments':[{'start':1.,'end':9.,'text':'口述'}],'speech_intervals':audit['speech_intervals'],'uncovered_intervals':[{'start':9.,'end':9.4}],'recovery_failures':[],'voice_detection':{'audit_sha256':hashlib.sha256(data).hexdigest()}}
        (directory/'transcript.json').write_text(json.dumps(result));(directory/'transcript.txt').write_text('口述')
        store.update(jid,**result,status='partial',speech_status='partial',vision_status='complete',warnings=['這些有聲區間仍未辨識出文字：00:09'])
    app=module.create_app(tmp_path/'jobs',worker=worker)
    client=TestClient(app,base_url='http://127.0.0.1:8766');headers={'X-Clip-Token':client.get('/api/config').json()['token']}
    response=client.post('/api/jobs',headers=headers,data={'language':'zh','profile':'speech-repair'},files={'file':('x.mp4',b'original','video/mp4')});assert response.status_code==202
    jid=response.json()['id']
    for _ in range(100):
        if app.state.store.active is None:break
        time.sleep(.005)
    return app,client,headers,jid


def test_derived_assessment_preserves_source_text_preimage_and_is_idempotent(tmp_path,monkeypatch):
    app,client,headers,jid=setup(tmp_path,monkeypatch);directory=tmp_path/'jobs'/jid
    source=(directory/'source.mp4').read_bytes();raw=(directory/'transcript.json').read_bytes();before=(directory/'job.json').read_bytes()
    try:
        r=client.post('/api/jobs/'+jid+'/assess-machine',headers=headers)
        assert r.status_code==200
        assert r.json()['status']=='complete' and r.json()['machine_assessment']['alignment_warnings']
        assert (directory/'source.mp4').read_bytes()==source and (directory/'transcript.json').read_bytes()==raw
        assert (directory/'before-machine-assessment.json').read_bytes()==before
        assessed=(directory/'job.json').read_bytes();assert client.post('/api/jobs/'+jid+'/assess-machine',headers=headers).status_code==200
        assert (directory/'job.json').read_bytes()==assessed
        assert client.post('/api/jobs/'+jid+'/assess-machine').status_code==403
    finally:app.state.store.close()


def test_changed_voice_evidence_cannot_be_reused_as_completed(tmp_path,monkeypatch):
    app,client,headers,jid=setup(tmp_path,monkeypatch);directory=tmp_path/'jobs'/jid
    try:
        assert client.post('/api/jobs/'+jid+'/assess-machine',headers=headers).status_code==200
        (directory/'voice-activity.json').write_text('{}')
        assert client.post('/api/jobs/'+jid+'/assess-machine',headers=headers).status_code==400
    finally:app.state.store.close()


def test_voice_probability_and_interval_conflict_blocks_completion(tmp_path,monkeypatch):
    app,client,headers,jid=setup(tmp_path,monkeypatch);directory=tmp_path/'jobs'/jid
    try:
        audit=json.loads((directory/'voice-activity.json').read_text());audit['probabilities']=[.9]*625
        data=json.dumps(audit).encode();(directory/'voice-activity.json').write_bytes(data)
        raw=json.loads((directory/'transcript.json').read_text());raw['voice_detection']['audit_sha256']=hashlib.sha256(data).hexdigest()
        (directory/'transcript.json').write_text(json.dumps(raw))
        assert client.post('/api/jobs/'+jid+'/assess-machine',headers=headers).status_code==400
        assert client.get('/api/jobs/'+jid).json()['status']=='partial'
    finally:app.state.store.close()


def test_owner_adjudication_exempts_only_exact_confirmed_nonlexical_span(tmp_path,monkeypatch):
    app,client,headers,jid=setup(tmp_path,monkeypatch);directory=tmp_path/'jobs'/jid
    try:
        from cliptext.complete_audio import voice_intervals
        audit=json.loads((directory/'voice-activity.json').read_text());audit['probabilities']=[.9 if 1<=n*.032<9.25 or 13<=n*.032<15.2 else .01 for n in range(625)];audit['speech_intervals']=voice_intervals(audit['probabilities'],20.)
        data=json.dumps(audit).encode();(directory/'voice-activity.json').write_bytes(data)
        raw=json.loads((directory/'transcript.json').read_text());raw['speech_intervals']=audit['speech_intervals'];raw['voice_detection']['audit_sha256']=hashlib.sha256(data).hexdigest();(directory/'transcript.json').write_text(json.dumps(raw))
        fingerprint=hashlib.sha256((directory/'transcript.json').read_bytes()).hexdigest();span=audit['speech_intervals'][-1]
        assert client.post('/api/jobs/'+jid+'/assess-machine',headers=headers,json={'transcript_sha256':'0'*64,'intervals':[span],'basis':'owner-confirmed-nonlexical'}).status_code==400
        response=client.post('/api/jobs/'+jid+'/assess-machine',headers=headers,json={'transcript_sha256':fingerprint,'intervals':[span],'basis':'owner-confirmed-nonlexical'})
        assert response.status_code==200 and response.json()['status']=='complete'
        assert response.json()['owner_voice_adjudication']['intervals']==[span]
        assert response.json()['machine_assessment']['owner_confirmed_nonlexical']==[span]
        assert any('非詞語聲' in w for w in response.json()['warnings'])
        assessed=(directory/'job.json').read_bytes();assert client.post('/api/jobs/'+jid+'/assess-machine',headers=headers).status_code==200
        assert (directory/'job.json').read_bytes()==assessed
    finally:app.state.store.close()
