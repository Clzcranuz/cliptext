"""Read public Bilibili player metadata without browser credentials."""
from urllib.parse import parse_qs, urlsplit

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError

HEADERS = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://www.bilibili.com/'}


class BilibiliPublicIE(InfoExtractor):
    IE_NAME = 'BilibiliPublic'
    _VALID_URL = r'https?://(?:(?:www\.|m\.)?bilibili\.com/video/(?P<id>BV[0-9A-Za-z]+)|b23\.tv/(?P<short>[0-9A-Za-z]+))'

    def _real_extract(self, url):
        match = self._match_valid_url(url)
        if match.group('short'):
            response = self._request_webpage(url, match.group('short'), expected_status=(403, 412))
            url = response.url
            if urlsplit(url).hostname not in ('www.bilibili.com', 'm.bilibili.com', 'bilibili.com'):
                raise ExtractorError('B站短連結未導向影片。', expected=True)
            match = self._match_valid_url(url)
            if not match or not match.group('id'):
                raise ExtractorError('B站短連結未導向影片。', expected=True)
        bvid = match.group('id')
        payload = self._download_json('https://api.bilibili.com/x/web-interface/wbi/view', bvid, query={'bvid': bvid}, headers=HEADERS)
        data = payload.get('data') or {}
        if payload.get('code') != 0 or data.get('bvid') != bvid:
            raise ExtractorError('無法讀取指定的 B站影片。', expected=True)
        rights = data.get('rights') or {}
        if any(rights.get(k) for k in ('pay', 'ugc_pay', 'arc_pay')) or data.get('is_upower_exclusive'):
            raise ExtractorError('此影片需要付費觀看，無法取得完整公開影片。', expected=True)
        try:
            page = int(parse_qs(urlsplit(url).query).get('p', ['1'])[0])
        except ValueError:
            raise ExtractorError('B站分集編號不正確。', expected=True)
        part = next((p for p in data.get('pages', []) if p.get('page') == page), None)
        if not part:
            raise ExtractorError('找不到指定的 B站分集。', expected=True)
        player = self._download_json('https://api.bilibili.com/x/player/wbi/playurl', bvid,
            query={'bvid': bvid, 'cid': part['cid'], 'qn': 32, 'fnval': 4048, 'fourk': 0}, headers=HEADERS)
        play = player.get('data') or {}
        duration = (play.get('timelength') or 0) / 1000
        if player.get('code') != 0 or duration <= 0 or abs(duration - part['duration']) > 5:
            raise ExtractorError('未取得完整 B站影片，已停止以免輸出試看片段。', expected=True)
        formats = []
        dash = play.get('dash') or {}
        for kind in ('video', 'audio'):
            tracks = [t for t in dash.get(kind) or [] if t.get('baseUrl') or t.get('base_url')]
            if kind == 'audio' and duration > 3600 and tracks:
                aac = [t for t in tracks if str(t.get('codecs', '')).startswith('mp4a')]
                tracks = [min(aac or tracks, key=lambda t: abs((t.get('bandwidth') or 0) - 80000))]
            for index, track in enumerate(tracks):
                address = track.get('baseUrl') or track.get('base_url')
                if not address:
                    continue
                formats.append({'format_id': f'{kind}-{index}', 'url': address, 'ext': 'mp4' if kind == 'video' else 'm4a',
                    'protocol': 'https', 'vcodec': track.get('codecs') if kind == 'video' else 'none',
                    'acodec': 'none' if kind == 'video' else track.get('codecs', 'mp4a'),
                    'height': track.get('height'), 'width': track.get('width'), 'tbr': (track.get('bandwidth') or 0) / 1000})
        if not any(f['vcodec'] == 'none' for f in formats):
            raise ExtractorError('未取得 B站完整音軌。', expected=True)
        formats.sort(key=lambda f: (f.get('height') or 0, f['tbr']))
        title = data.get('title') or bvid
        if len(data.get('pages', [])) > 1:
            title += f" · P{page} {part.get('part', '')}"
        return {'id': f'{bvid}-p{page}', 'title': title, 'duration': duration, 'formats': formats, 'http_headers': HEADERS,
            'downloader_options': {'http_chunk_size': 2 * 1024 * 1024}}
