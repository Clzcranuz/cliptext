import pytest
from fastapi.testclient import TestClient

from cliptext.app import create_app

HOST = 'cliptext.example.ts.net:8443'
OWNER = 'owner@example.invalid'
MOBILE = {'Host': HOST, 'Tailscale-User-Login': OWNER}


def test_mobile_listener_requires_owner_before_config_or_artifacts(tmp_path):
    app = create_app(tmp_path, mobile=(8767, HOST, OWNER))
    with TestClient(app, base_url='http://127.0.0.1:8767') as mobile:
        assert mobile.get('/', headers=MOBILE).status_code == 200
        assert mobile.get('/api/config', headers=MOBILE).status_code == 200
        for headers in ({'Host': HOST}, {**MOBILE, 'Tailscale-User-Login': 'other@example.invalid'},
                        {**MOBILE, 'Host': '127.0.0.1:8766'}):
            for path in ('/', '/api/config', '/api/library'):
                assert mobile.get(path, headers=headers).status_code == 403
    with TestClient(app, base_url='http://127.0.0.1:8766') as local:
        assert local.get('/api/config').status_code == 200
        assert local.get('/api/config', headers=MOBILE).status_code == 403


@pytest.mark.parametrize('origin,expected', [(None, 403), ('https://wrong.example', 403),
                                                (f'https://{HOST}', 400)])
def test_mobile_upload_mutations_require_exact_https_origin(tmp_path, origin, expected):
    app = create_app(tmp_path, mobile=(8767, HOST, OWNER))
    with TestClient(app, base_url='http://127.0.0.1:8767') as client:
        token = client.get('/api/config', headers=MOBILE).json()['token']
        headers = {**MOBILE, 'X-Clip-Token': token}
        if origin:
            headers['Origin'] = origin
        # No job is created. 400 shows the authenticated request reached input validation.
        assert client.post('/api/batches', json={'text': 'invalid-url'}, headers=headers).status_code == expected
