"""Use the official mobile share page; preserve the supplied share token."""
import re
from urllib.parse import urlsplit, urlunsplit

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, js_to_json

MOBILE_UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1'


def mobile_note_url(url):
    parts = urlsplit(url)
    match = re.fullmatch(r'/(?:explore|discovery/item)/([a-f0-9]+)', parts.path.rstrip('/'))
    if parts.hostname not in ('www.xiaohongshu.com', 'xiaohongshu.com') or not match:
        raise ExtractorError('小紅書分享連結未導向指定筆記。', expected=True)
    return urlunsplit(('https', 'www.xiaohongshu.com', '/discovery/item/' + match[1], parts.query, ''))


def select_note(state, note_id):
    note = (state.get('noteData') or {}).get('data', {}).get('noteData')
    if not note:
        note = ((state.get('note') or {}).get('noteDetailMap') or {}).get(note_id, {}).get('note')
    if not isinstance(note, dict) or note.get('noteId') != note_id:
        raise ExtractorError('未讀取到指定小紅書筆記，可能需要完整分享連結或登入。', expected=True)
    if note.get('type') != 'video':
        raise ExtractorError('這是圖文筆記，請貼上小紅書影片連結。', expected=True)
    return note


class XiaoHongShuMobileIE(InfoExtractor):
    IE_NAME = 'XiaoHongShuMobile'
    _VALID_URL = r'https?://(?:(?:www\.)?xiaohongshu\.com/(?:explore|discovery/item)/(?P<id>[\da-f]+)|(?:www\.)?xhslink\.com/(?P<short>[^\s?#]+))'

    def _download_webpage(self, url, *args, **kwargs):
        kwargs['headers'] = {**kwargs.get('headers', {}), 'User-Agent': MOBILE_UA}
        return super()._download_webpage(url, *args, **kwargs)

    def _real_extract(self, url):
        if self._match_valid_url(url).group('short'):
            response = self._request_webpage(url, 'share', headers={'User-Agent': MOBILE_UA})
            url = response.url
        url = mobile_note_url(url)
        note_id = self._match_id(url)
        webpage = self._download_webpage(url, note_id)
        state = self._search_json(r'window\.__INITIAL_STATE__\s*=', webpage, 'initial state', note_id, transform_source=js_to_json)
        note = select_note(state, note_id)
        video = note.get('video') or {}
        media = video.get('media') or {}
        if (media.get('video') or {}).get('drmType'):
            raise ExtractorError('不支援受保護的小紅書影片。', expected=True)
        formats = []
        for codec, tracks in (media.get('stream') or {}).items():
            for index, track in enumerate(tracks):
                address = track.get('masterUrl')
                if not address:
                    continue
                formats.append({'format_id': f'{codec}-{index}', 'url': address,
                    'ext':'mp4', 'protocol':'https', 'vcodec':track.get('videoCodec'),
                    'acodec':track.get('audioCodec'), 'height':track.get('height'),
                    'width':track.get('width'), 'filesize':track.get('size'),
                    'duration':(track.get('duration') or 0)/1000,
                    'preference':1 if codec=='h264' else 0})
        if not formats:
            raise ExtractorError('小紅書未提供可讀取的完整影片。', expected=True)
        return {'id':note_id, 'title':note.get('title') or note_id,
            'duration':max(f['duration'] for f in formats), 'formats':formats,
            'http_headers':{'User-Agent':MOBILE_UA, 'Referer':'https://www.xiaohongshu.com/'}}
