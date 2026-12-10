import json
import pytest
from fastapi.testclient import TestClient
from cliptext.app import create_app
from cliptext.jobs import JobStore
from cliptext.media import MediaError


def completed(store):
    job=store.reserve('原影片','zh',False)
    store.update(job['id'],status='complete',text='原文')
    store.active=None
    return job['id']


def test_one_video_in_two_groups_and_removing_one_preserves_the_other(tmp_path):
    store=JobStore(tmp_path)
    try:
        key=completed(store)
        a=store.create_group('A')['id'];b=store.create_group('B')['id']
        store.rename(key,'原影片',group_ids=[a,b,a])
        assert store.get(key)['group_ids']==[a,b]
        store.remove_group(a)
        assert store.get(key)['group_ids']==[b]
        store.manage([key],'trash');store.manage([key],'restore')
        assert store.get(key)['group_ids']==[b]
    finally:store.close()
    again=JobStore(tmp_path)
    try:assert again.get(key)['group_ids']==[b]
    finally:again.close()


def test_legacy_file_is_read_compatibly_and_preserved_byte_for_byte(tmp_path):
    store=JobStore(tmp_path);key=completed(store);store.close()
    old={'groups':[{'id':'a','name':'A'},{'id':'b','name':'B'}],
         'items':{key:{'group_id':'a','title':'舊名稱','deleted_at':None}}}
    raw=json.dumps(old,ensure_ascii=False).encode()
    (tmp_path/'library.json').write_bytes(raw)
    store=JobStore(tmp_path)
    try:
        assert store.get(key)['group_ids']==['a']
        store.manage([key],'add_groups',group_ids=['b'])
        assert store.get(key)['group_ids']==['a','b']
        assert (tmp_path/'library.json').read_bytes()==raw
        assert (tmp_path/'library-v2.json').is_file()
    finally:store.close()
    again=JobStore(tmp_path)
    try:assert again.get(key)['group_ids']==['a','b']
    finally:again.close()


def test_batch_add_and_remove_are_additive_and_unknown_groups_change_nothing(tmp_path):
    store=JobStore(tmp_path)
    try:
        x=completed(store);y=completed(store)
        a=store.create_group('A')['id'];b=store.create_group('B')['id'];c=store.create_group('C')['id']
        store.rename(x,'原影片',group_ids=[a]);store.rename(y,'原影片',group_ids=[c])
        store.manage([x,y],'add_groups',group_ids=[b])
        assert store.get(x)['group_ids']==[a,b] and store.get(y)['group_ids']==[c,b]
        with pytest.raises(MediaError):store.manage([x,y],'add_groups',group_ids=[a,'missing'])
        assert store.get(x)['group_ids']==[a,b] and store.get(y)['group_ids']==[c,b]
        store.manage([x,y],'remove_groups',group_ids=[b])
        assert store.get(x)['group_ids']==[a] and store.get(y)['group_ids']==[c]
    finally:store.close()


def test_old_client_single_group_add_does_not_erase_other_groups(tmp_path):
    store=JobStore(tmp_path)
    try:
        key=completed(store);a=store.create_group('A')['id'];b=store.create_group('B')['id']
        store.manage([key],'move',a)
        store.rename(key,'原影片',group_id=b,move=True)
        assert store.get(key)['group_ids']==[a,b]
        store.manage([key],'move',None)
        assert store.get(key)['group_ids']==[]
    finally:store.close()


def test_v2_corruption_never_falls_back_to_stale_v1(tmp_path):
    (tmp_path/'library.json').write_text('{"groups":[],"items":{}}')
    (tmp_path/'library-v2.json').write_text('{broken')
    with pytest.raises(MediaError):JobStore(tmp_path)
    assert (tmp_path/'library-v2.json').read_text()=='{broken'


def test_api_multi_group_edit_batch_and_ambiguous_payload_rejection(tmp_path):
    app=create_app(tmp_path,worker=lambda *args:None)
    with TestClient(app,base_url='http://127.0.0.1:8766') as client:
        key=completed(app.state.store)
        client.headers['X-Clip-Token']=client.get('/api/config').json()['token']
        a=client.post('/api/groups',json={'name':'A'}).json()['id']
        b=client.post('/api/groups',json={'name':'B'}).json()['id']
        response=client.patch('/api/jobs/'+key,json={'title':'我的影片','group_ids':[a,b]})
        assert response.status_code==200 and response.json()['group_ids']==[a,b]
        assert client.patch('/api/jobs/'+key,json={'title':'不能改','group_ids':[a],'group_id':b}).status_code==400
        assert client.get('/api/jobs/'+key).json()['title']=='我的影片'
        assert client.post('/api/library/jobs',json={'ids':[key],'action':'move','group_ids':[b]}).status_code==400
        assert client.get('/api/jobs/'+key).json()['group_ids']==[a,b]
        assert client.post('/api/library/jobs',json={'ids':[key],'action':'remove_groups','group_ids':[a]}).status_code==200
        assert client.get('/api/jobs/'+key).json()['group_ids']==[b]
        assert client.patch('/api/jobs/'+key,json={'title':'我的影片','group_ids':[]}).status_code==200
        assert client.get('/api/jobs/'+key).json()['group_ids']==[]


@pytest.mark.parametrize('memberships', ['a',['missing'],['a','a'],[42]])
def test_invalid_v2_memberships_stop_without_rewriting_either_file(tmp_path,memberships):
    old=b'{"groups":[],"items":{}}'
    (tmp_path/'library.json').write_bytes(old)
    data={'groups':[{'id':'a','name':'A'}], 'items':{'job':{'group_ids':memberships}}}
    raw=json.dumps(data).encode();(tmp_path/'library-v2.json').write_bytes(raw)
    with pytest.raises(MediaError):JobStore(tmp_path)
    assert (tmp_path/'library.json').read_bytes()==old
    assert (tmp_path/'library-v2.json').read_bytes()==raw
