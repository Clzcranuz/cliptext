"""Isolated native downloader; network checks apply to redirects and media fragments."""
import ipaddress
import json
import sys
from pathlib import Path


def select_sources(formats):
    native = [f for f in formats if f.get('protocol') in ('http', 'https', 'http_dash_segments', 'm3u8_native', 'm3u8') and not f.get('has_drm')]
    native = [{**f, 'protocol': 'm3u8_native'} if f['protocol'] == 'm3u8' else f for f in native]
    combined = [f for f in native if f.get('vcodec') != 'none' and f.get('acodec') != 'none']
    if combined:
        return [combined[-1]]
    video = [f for f in native if f.get('vcodec') != 'none' and (f.get('height') or 0) <= 720]
    audio = [f for f in native if f.get('acodec') != 'none' and f.get('vcodec') == 'none']
    preferred_video = [f for f in video if f.get('ext') == 'mp4' and str(f.get('vcodec')).startswith('avc')]
    preferred_audio = [f for f in audio if f.get('ext') in ('m4a', 'mp4')]
    selected = []
    if video:
        selected.append((preferred_video or video)[-1])
    if audio:
        selected.append((preferred_audio or audio)[-1])
    if not selected:
        raise ValueError('No supported native media format')
    return selected


def public_network_only(event, args):
    if event == 'socket.connect':
        address = args[1]
        try:
            valid = isinstance(address, tuple) and ipaddress.ip_address(address[0].split('%')[0]).is_global
        except ValueError:
            valid = False
        if not valid:
            raise OSError('CLIPTEXT_NETWORK_BLOCKED')
    # External tools could connect outside Python's audited sockets. This first
    # version intentionally accepts only yt-dlp native HTTP/HLS download paths.
    if event in ('subprocess.Popen', 'os.system', 'os.posix_spawn'):
        raise OSError('CLIPTEXT_EXTERNAL_BLOCKED')


def main():
    from yt_dlp import YoutubeDL
    from .douyin import DouyinPublicIE
    from .bilibili import BilibiliPublicIE
    from .xiaohongshu import XiaoHongShuMobileIE
    from .media import MAX_BYTES, MAX_DURATION
    url, target = sys.argv[1:]
    directory = Path(target)
    sys.addaudithook(public_network_only)
    def limit(info, *, incomplete=False):
        if info.get('is_live'):
            return 'Live videos are not supported'
        if (info.get('duration') or 0) > MAX_DURATION:
            return 'Video exceeds 4 hours'
        return None
    options = {
        'quiet': True, 'no_warnings': True, 'noprogress': True, 'noplaylist': True,
        'socket_timeout': 20, 'retries': 1, 'extractor_retries': 1,
        'max_filesize': MAX_BYTES, 'match_filter': limit, 'playlistend': 1,
        'format': 'best/bestvideo/bestaudio',
        'outtmpl': str(directory / 'source.%(ext)s'), 'hls_prefer_native': True,
        'fixup': 'never', 'postprocessors': [], 'proxy': '', 'js_runtimes': {},
    }
    with YoutubeDL(options, auto_init=False) as downloader:
        downloader.add_info_extractor(BilibiliPublicIE())
        downloader.add_info_extractor(XiaoHongShuMobileIE())
        downloader.add_info_extractor(DouyinPublicIE())
        downloader.add_default_info_extractors()
        info = downloader.extract_info(url, download=False)
        if not info or info.get('_type') in ('playlist', 'multi_video'):
            raise ValueError('Please use a single video')
        rejection = limit(info)
        if rejection:
            raise ValueError(rejection)
        sources = select_sources(info.get('formats') or [info])
    for index, source in enumerate(sources):
        track = {k: v for k, v in info.items() if k not in ('requested_formats', 'requested_downloads', '__files_to_move', '_filename')}
        track.update(source)
        track_options = {**options, 'outtmpl': str(directory / f'source{index}.%(ext)s')}
        if info.get('extractor_key') == BilibiliPublicIE.ie_key():
            track_options['retries'] = 5
        with YoutubeDL(track_options) as downloader:
            downloader.process_info(track)
    files = [p for p in sorted(directory.glob('source*.*')) if p.suffix not in ('.part', '.ytdl')]
    if len(files) != len(sources):
        raise ValueError('No complete media file')
    print(json.dumps({'files': [p.name for p in files], 'title': str(info.get('title') or '網路影片')[:200]}, ensure_ascii=False))


if __name__ == '__main__':
    main()
