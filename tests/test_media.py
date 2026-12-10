import subprocess
from pathlib import Path

import pytest

from cliptext.media import MediaError, extract_url, inspect_media, render_srt


def test_share_text_extracts_url_without_chinese_punctuation():
    assert extract_url('分享這支影片 https://www.youtube.com/watch?v=abc123。 複製打開') == 'https://www.youtube.com/watch?v=abc123'


@pytest.mark.parametrize('value', ['hello', 'file:///etc/passwd', 'http://127.0.0.1/a', 'http://[::1]/a', 'http://192.168.1.2/a', 'https://user:pass@example.com/v', 'https://a.com/x https://b.com/y', 'https://[broken'])
def test_unsafe_or_ambiguous_sources_are_rejected(value):
    with pytest.raises(MediaError):
        extract_url(value)


def test_srt_carries_millisecond_rounding_into_next_minute():
    assert render_srt([{'start': 59.9996, 'end': 61.25, 'text': ' 你好\n世界 '}]) == '1\n00:01:00,000 --> 00:01:01,250\n你好\n世界\n'


def test_empty_speech_has_no_fake_subtitle():
    assert render_srt([]) == ''


def test_corrupt_media_is_rejected(tmp_path):
    source = tmp_path / 'bad.mp4'
    source.write_bytes(b'not a video')
    with pytest.raises(MediaError):
        inspect_media(source)


def test_real_silent_video_is_identified_as_without_audio(tmp_path):
    source = tmp_path / 'silent.mp4'
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=c=blue:s=320x240:d=1', '-y', str(source)], check=True)
    info = inspect_media(source)
    assert info['has_video'] is True
    assert info['has_audio'] is False
    assert 0.9 < info['duration'] < 1.2


def test_markdown_escaped_share_link_preserves_path_query_and_safety():
    from cliptext.media import extract_urls

    url = 'https://v.douyin.com/example-share-id/?id=1%3A2'
    assert extract_url(r'复制打开抖音 https\://v.douyin.com/example-share-id/?id=1%3A2。') == url
    assert extract_urls(r'https\://v.douyin.com/example-share-id/?id=1%3A2 ' + url) == [url]
    with pytest.raises(MediaError):
        extract_url(r'http\://127.0.0.1/x')
