import ipaddress
import json
import math
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from threading import Event
from urllib.parse import urlsplit

import av

ROOT = Path(__file__).resolve().parent.parent
MAX_BYTES = 500 * 1024 * 1024
MAX_DURATION = 4 * 3600
MAX_BATCH_LINKS = 20


class MediaError(Exception):
    pass


class Cancelled(Exception):
    pass


def find_urls(text: str) -> list[str]:
    urls = re.findall(r'https?\\?://[^\s<>"\u3000]+', text.strip())
    urls = (re.sub(r'^(https?)\\:', r'\1:', url) for url in urls)
    return list(dict.fromkeys(u.rstrip('。，、！；：！？）】》」』.,;!?)') for u in urls))


def extract_urls(text: str) -> list[str]:
    urls = find_urls(text)
    if not urls:
        raise MediaError('沒有找到影片連結，請貼上 HTTP／HTTPS 網址或完整分享文字。')
    if len(urls) > MAX_BATCH_LINKS:
        raise MediaError(f'每批最多 {MAX_BATCH_LINKS} 個不同連結，請分批提交。')
    for index, url in enumerate(urls, 1):
        try:
            extract_url(url)
        except MediaError as exc:
            raise MediaError(f'第 {index} 個連結：{exc}') from exc
    return urls


def extract_url(text: str) -> str:
    urls = find_urls(text)
    if len(urls) != 1:
        raise MediaError('請貼上一個影片連結；也可以貼含有一個連結的分享文字。')
    url = urls[0]
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise MediaError('連結格式不正確，請重新複製影片連結。') from exc
    host = parts.hostname
    if not host or parts.username or parts.password:
        raise MediaError('連結格式不正確，請使用不含帳號密碼的公開影片連結。')
    if host.lower() == 'localhost' or host.lower().endswith(('.local', '.localhost')):
        raise MediaError('請使用公開影片連結，或直接上傳本地影片。')
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address and not address.is_global:
        raise MediaError('不支援本機或內網連結，請改用上傳檔案。')
    try:
        if parts.port and parts.port not in (80, 443):
            raise MediaError('影片連結只支援標準 HTTP／HTTPS 連接埠。')
    except ValueError as exc:
        raise MediaError('連結的連接埠格式不正確。') from exc
    return url


def check_public_host(url: str):
    parts = urlsplit(url)
    try:
        addresses = socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise MediaError('無法連上影片網站，請檢查網路或改用上傳檔案。') from exc
    if any(not ipaddress.ip_address(entry[4][0]).is_global for entry in addresses):
        raise MediaError('此網址指向本機或內網，請改用上傳檔案。')


def run(command: list[str], cancel: Event, timeout: int = 300, *, size_directory: Path | None = None, max_bytes: int = MAX_BYTES, on_tick=None) -> str:
    if cancel.is_set():
        raise Cancelled()
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    started = time.monotonic()
    try:
        while True:
            if size_directory and sum(p.stat().st_size for p in size_directory.glob('source*') if p.is_file()) > max_bytes:
                raise MediaError('下載已超過 500 MB，已停止。請改用較小的影片。')
            try:
                out, err = process.communicate(timeout=0.3)
                break
            except subprocess.TimeoutExpired:
                if on_tick:
                    on_tick()
                if cancel.is_set():
                    raise Cancelled()
                if time.monotonic() - started > timeout:
                    raise MediaError('處理時間超過上限，請改試較短的影片。')
        if process.returncode:
            detail = err.decode('utf-8', errors='replace')[-2500:]
            if any(word in detail.lower() for word in ('sign in', 'login', 'cookies', '403', 'captcha')):
                raise MediaError('網站要求登入或拒絕下載。請在原平台保存影片後，改用上傳檔案。')
            if 'Unsupported URL' in detail:
                raise MediaError('暫不支援這種影片連結，請改用上傳影片或錄屏檔案。')
            if 'CLIPTEXT_NETWORK_BLOCKED' in detail:
                raise MediaError('連結導向非公開位址，已停止取得影片。請改用上傳檔案。')
            if 'CLIPTEXT_EXTERNAL_BLOCKED' in detail:
                raise MediaError('這個來源需要額外的平台處理元件，請先改用上傳檔案。')
            raise MediaError('媒體處理失敗。請確認影片能正常播放，或改用上傳檔案。')
        return out.decode('utf-8', errors='replace')
    finally:
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=3)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
        if process.stdout:
            process.stdout.close()
        if process.stderr:
            process.stderr.close()


def inspect_media(path: Path) -> dict:
    try:
        with av.open(str(path), options={'protocol_whitelist': 'file'}) as container:
            duration = (container.duration or 0) / av.time_base
            if not math.isfinite(duration) or duration <= 0:
                raise MediaError('無法判斷影片長度，請改用一般 MP4、MOV 或音訊檔案。')
            if duration > MAX_DURATION:
                raise MediaError('支援 4 小時內的影片，請先裁切較長的影片。')
            audio = bool(container.streams.audio)
            video = bool(container.streams.video)
            if not (audio or video):
                raise MediaError('這個檔案沒有可讀取的聲音或畫面。')
            return {'duration': duration, 'has_audio': audio, 'has_video': video}
    except (av.FFmpegError, ValueError, OSError) as exc:
        raise MediaError('無法讀取這個檔案，請確認它是可播放的影片或音訊。') from exc


def render_srt(segments: list[dict]) -> str:
    def timestamp(seconds):
        millis = max(0, round(float(seconds) * 1000))
        hours, millis = divmod(millis, 3600000)
        minutes, millis = divmod(millis, 60000)
        seconds, millis = divmod(millis, 1000)
        return f'{hours:02}:{minutes:02}:{seconds:02},{millis:03}'
    blocks = []
    for segment in segments:
        text = str(segment['text']).strip()
        if text:
            blocks.append(f"{len(blocks) + 1}\n{timestamp(segment['start'])} --> {timestamp(segment['end'])}\n{text}\n")
    return '\n'.join(blocks)


def download_video(url: str, directory: Path, cancel: Event) -> tuple[Path, str]:
    check_public_host(url)
    try:
        result = json.loads(run([sys.executable, '-m', 'cliptext.download', url, str(directory)], cancel, 1800, size_directory=directory))
        paths = [directory / name for name in result['files']]
        if len(paths) == 2:
            path = directory / 'source.mp4'
            run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-y', '-protocol_whitelist', 'file,pipe', '-i', str(paths[0]), '-protocol_whitelist', 'file,pipe', '-i', str(paths[1]), '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy', '-c:a', 'aac', '-movflags', '+faststart', str(path)], cancel, 180)
            for track in paths:
                track.unlink()
        else:
            path = paths[0]
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            raise MediaError('沒有取得完整影片，或影片超過 500 MB。請改用較小的本地檔案。')
        return path, result['title']
    except BaseException:
        for path in directory.glob('source*'):
            if path.is_file():
                path.unlink(missing_ok=True)
        raise


def extract_audio(source: Path, destination: Path, cancel: Event):
    run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-y', '-protocol_whitelist', 'file,pipe', '-i', str(source), '-vn', '-ac', '1', '-ar', '16000', '-t', str(MAX_DURATION), str(destination)], cancel, 180)


def sample_frames(source: Path, directory: Path, duration: float, cancel: Event) -> list[dict]:
    count = min(12, max(1, math.ceil(duration / 10)))
    frames = []
    for i in range(count):
        seconds = min(duration - 0.05, (i + 0.5) * duration / count)
        target = directory / f'frame-{i}.jpg'
        run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-y', '-ss', str(max(0, seconds)), '-protocol_whitelist', 'file,pipe', '-i', str(source), '-frames:v', '1', '-vf', 'scale=1280:1280:force_original_aspect_ratio=decrease', str(target)], cancel, 30)
        if target.exists():
            frames.append({'index': i, 'time': seconds, 'file': target.name, 'text': '', 'labels': []})
    return frames


def analyze_frames(directory: Path, frames: list[dict], cancel: Event) -> list[dict]:
    helper = ROOT / 'build' / 'vision'
    if not helper.exists():
        raise MediaError('畫面辨識元件尚未安裝，請執行 scripts/setup.sh。')
    for frame in frames:
        result = json.loads(run([str(helper), str(directory / frame['file'])], cancel, 60))
        frame.update(result)
    return frames
