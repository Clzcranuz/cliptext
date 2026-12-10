"""Resolve public Douyin videos using the official feed response."""
from yt_dlp.extractor.tiktok import DouyinIE
from yt_dlp.utils import ExtractorError


def select_aweme(payload: dict, video_id: str) -> dict:
    if payload.get('status_code') != 0:
        raise ExtractorError('Douyin public video information is unavailable', expected=True)
    for item in payload.get('aweme_list') or []:
        if isinstance(item, dict) and str(item.get('aweme_id')) == video_id:
            if not isinstance(item.get('video'), dict):
                break
            return item
    raise ExtractorError('Requested Douyin video was not returned; no recommended video was substituted', expected=True)


class DouyinPublicIE(DouyinIE):
    IE_NAME = 'DouyinPublic'
    _VALID_URL = r'https?://(?:(?:www\.)?douyin\.com/video/|(?:www\.)?iesdouyin\.com/share/video/|m\.douyin\.com/share/video/)(?P<id>[0-9]+)'

    def _real_extract(self, url):
        video_id = self._match_id(url)
        payload = self._download_json(
            'https://aweme.snssdk.com/aweme/v1/feed/', video_id,
            note='Reading public Douyin video information',
            query={'aweme_id': video_id, 'aid': '1128'},
            headers={'User-Agent': 'ClipText/1.0'},
        )
        item = select_aweme(payload, video_id)
        return self._parse_aweme_video_app(item)
