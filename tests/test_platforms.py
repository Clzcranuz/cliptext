import pytest
from yt_dlp import YoutubeDL
from yt_dlp.utils import ExtractorError


def test_bilibili_full_lecture_and_selected_part(monkeypatch):
    from cliptext.bilibili import BilibiliPublicIE
    def api(url, video_id, **kwargs):
        if url.endswith('/view'):
            return {'code':0,'data':{'bvid':'BV1Example00','title':'lecture','rights':{},'pages':[{'page':1,'cid':123,'duration':6592,'part':'talk'}]}}
        return {'code':0,'data':{'timelength':6591971,'dash':{
            'video':[{'baseUrl':'https://media.example/v','codecs':'avc1','height':480,'bandwidth':80000}],
            'audio':[{'baseUrl':'https://media.example/a','codecs':'mp4a','bandwidth':78000}]}}}
    with YoutubeDL({'quiet':True}) as downloader:
        ie=BilibiliPublicIE(downloader);monkeypatch.setattr(ie,'_download_json',api)
        result=ie._real_extract('https://www.bilibili.com/video/BV1Example00?p=1')
        assert result['duration'] == 6591.971
        assert len(result['formats']) == 2
        assert any(f['vcodec'] == 'none' for f in result['formats'])
        assert result['http_headers']['Referer'].startswith('https://www.bilibili.com/')
        with pytest.raises(ExtractorError):
            ie._real_extract('https://www.bilibili.com/video/BV1Example00?p=2')
        original=api
        def preview(url,video_id,**kwargs):
            data=original(url,video_id,**kwargs)
            if url.endswith('playurl'): data['data']['timelength']=60000
            return data
        monkeypatch.setattr(ie,'_download_json',preview)
        with pytest.raises(ExtractorError,match='完整'):
            ie._real_extract('https://www.bilibili.com/video/BV1Example00')


def test_xhs_mobile_url_preserves_security_token_and_exact_note():
    from cliptext.xiaohongshu import mobile_note_url
    result=mobile_note_url('https://www.xiaohongshu.com/explore/abcdef123456?xsec_token=a%2Bb%3D&xsec_source=pc_feed')
    assert result=='https://www.xiaohongshu.com/discovery/item/abcdef123456?xsec_token=a%2Bb%3D&xsec_source=pc_feed'
    with pytest.raises(ExtractorError):
        mobile_note_url('https://evil.example/explore/abcdef123456')


def test_long_lecture_is_accepted_but_duration_remains_bounded():
    from cliptext.media import MAX_DURATION
    assert 6592 < MAX_DURATION <= 4*3600


def test_xhs_mobile_state_extracts_only_requested_video():
    from cliptext.xiaohongshu import select_note
    note={'noteId':'abc123','type':'video','video':{'media':{'stream':{}}}}
    assert select_note({'noteData':{'data':{'noteData':note}}},'abc123') is note
    with pytest.raises(ExtractorError):
        select_note({'noteData':{'data':{'noteData':note}}},'different')
    with pytest.raises(ExtractorError,match='圖文'):
        select_note({'noteData':{'data':{'noteData':{'noteId':'abc123','type':'normal'}}}},'abc123')


def test_bilibili_shortlink_to_non_video_is_clear_error(monkeypatch):
    from cliptext.bilibili import BilibiliPublicIE
    from types import SimpleNamespace
    with YoutubeDL({'quiet':True}) as downloader:
        ie=BilibiliPublicIE(downloader)
        monkeypatch.setattr(ie,'_request_webpage',lambda *a,**kw:SimpleNamespace(url='https://www.bilibili.com/404'))
        with pytest.raises(ExtractorError,match='影片'):
            ie._real_extract('https://b23.tv/test123')


def test_long_bilibili_prefers_speech_audio_without_shortening_content(monkeypatch):
    from cliptext.bilibili import BilibiliPublicIE
    def api(url,video_id,**kwargs):
        if url.endswith('/view'):
            return {'code':0,'data':{'bvid':'BV1Example00','title':'talk','rights':{},'pages':[{'page':1,'cid':123,'duration':6592}]}}
        return {'code':0,'data':{'timelength':6591971,'dash':{'video':[], 'audio':[
            {'codecs':'mp4a','bandwidth':80000},
            {'baseUrl':'https://media.example/low','codecs':'mp4a','bandwidth':35776},
            {'baseUrl':'https://media.example/speech','codecs':'mp4a','bandwidth':78377},
            {'baseUrl':'https://media.example/high','codecs':'mp4a','bandwidth':131240}]}}}
    with YoutubeDL({'quiet':True}) as downloader:
        ie=BilibiliPublicIE(downloader);monkeypatch.setattr(ie,'_download_json',api)
        result=ie._real_extract('https://www.bilibili.com/video/BV1Example00')
        assert [f['url'] for f in result['formats']]==['https://media.example/speech']
        assert result['duration']==6591.971
