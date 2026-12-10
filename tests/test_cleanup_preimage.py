from fastapi.testclient import TestClient
from cliptext.app import create_app


def test_stale_group_preimage_rejects_entire_trash_batch(tmp_path):
    app=create_app(tmp_path,worker=lambda *args:None)
    with TestClient(app,base_url='http://127.0.0.1:8766') as client:
        store=app.state.store;ids=[]
        for name in ('one','two'):
            job=store.reserve(name,'zh',False);store.update(job['id'],status='partial');store.active=None;ids.append(job['id'])
        a=store.create_group('A')['id'];b=store.create_group('B')['id']
        store.manage(ids,'add_groups',group_ids=[a])
        expected={jid:{k:store.get(jid).get(k) for k in ('title','group_ids','deleted_at','status')} for jid in ids}
        store.manage([ids[1]],'add_groups',group_ids=[b]);before=(tmp_path/'library-v2.json').read_bytes()
        response=client.post('/api/library/jobs',headers={'X-Clip-Token':client.get('/api/config').json()['token']},json={'ids':ids,'action':'trash','expected':expected})
        assert response.status_code==409
        assert (tmp_path/'library-v2.json').read_bytes()==before
        assert all(not store.get(jid)['deleted_at'] for jid in ids)
        expected={jid:{k:store.get(jid).get(k) for k in ('title','group_ids','deleted_at','status')} for jid in ids}
        assert client.post('/api/library/jobs',headers={'X-Clip-Token':client.get('/api/config').json()['token']},json={'ids':ids,'action':'remove_groups','group_ids':[a],'expected':expected}).status_code==200
        assert store.get(ids[1])['group_ids']==[b]
