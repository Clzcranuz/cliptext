import pytest
from yt_dlp import YoutubeDL
from yt_dlp.utils import ExtractorError

from cliptext.douyin import DouyinPublicIE, select_aweme


def test_feed_never_substitutes_recommended_video_for_requested_video():
    wrong = {'aweme_id': '123', 'video': {'play_addr': {}}}
    right = {'aweme_id': '1000000000000000001', 'video': {'play_addr': {}}}
    assert select_aweme({'status_code': 0, 'aweme_list': [wrong, right]}, '1000000000000000001') is right


@pytest.mark.parametrize('payload', [
    {'status_code': 0, 'aweme_list': [{'aweme_id': '123', 'video': {}}]},
    {'status_code': 0, 'aweme_list': []},
    {'status_code': 1, 'aweme_list': []},
    {'status_code': 0, 'aweme_list': [{'aweme_id': '1000000000000000001'}]},
])
def test_missing_or_malformed_target_is_rejected(payload):
    with pytest.raises(ExtractorError):
        select_aweme(payload, '1000000000000000001')


@pytest.mark.parametrize('url', [
    'https://www.douyin.com/video/1000000000000000001',
    'https://www.iesdouyin.com/share/video/1000000000000000001/',
])
def test_public_extractor_handles_standard_and_share_pages(url):
    assert DouyinPublicIE.suitable(url)


def test_custom_extractor_precedes_builtin_for_standard_douyin_url():
    with YoutubeDL({'quiet': True}, auto_init=False) as downloader:
        downloader.add_info_extractor(DouyinPublicIE())
        downloader.add_default_info_extractors()
        matching = [ie for ie in downloader._ies.values() if ie.suitable('https://www.douyin.com/video/1000000000000000001')]
        assert matching[0].ie_key() == 'DouyinPublic'


def test_real_extractor_uses_public_api_contract_and_returns_playable_target(monkeypatch):
    target = '1000000000000000001'
    item = {
        'aweme_id': target, 'desc': '测试视频',
        'video': {'duration': 10000, 'width': 640, 'height': 360,
                  'play_addr': {'url_list': ['https://media.example/video.mp4']}},
        'author': {}, 'statistics': {}, 'music': {},
    }
    # The observed API rejects the downloader's default desktop UA with 2154.
    # Pin the actual request contract through its effect on extraction output.
    def public_api(url, video_id, **kwargs):
        if (url != 'https://aweme.snssdk.com/aweme/v1/feed/'
                or video_id != target
                or kwargs.get('query') != {'aweme_id': target, 'aid': '1128'}
                or kwargs.get('headers', {}).get('User-Agent') != 'ClipText/1.0'):
            return {'status_code': 2154, 'aweme_list': []}
        return {'status_code': 0, 'aweme_list': [item]}
    with YoutubeDL({'quiet': True}, auto_init=False) as downloader:
        extractor = DouyinPublicIE(downloader)
        monkeypatch.setattr(extractor, '_download_json', public_api)
        result = extractor._real_extract(f'https://www.douyin.com/video/{target}')
    assert result['id'] == target
    assert result['title'] == '测试视频'
    assert result['duration'] == 10
    assert result['formats'][0]['url'] == 'https://media.example/video.mp4'
