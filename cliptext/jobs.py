import copy
import json
import logging
import math
import shutil
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from .media import (MAX_BATCH_LINKS, ROOT, Cancelled, MediaError, analyze_frames, download_video,
                    extract_audio, inspect_media, render_srt, run, sample_frames)

ACTIVE = {'uploading', 'queued', 'running', 'cancelling'}
LOG = logging.getLogger(__name__)


class Busy(Exception):
    pass


class JobStore:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.jobs = {}
        self.active = None
        self.events = {}
        self.library = {'groups': [], 'items': {}}
        library_path = directory / 'library-v2.json'
        legacy = not library_path.exists()
        if legacy:
            library_path = directory / 'library.json'
        if library_path.exists():
            try:
                library = json.loads(library_path.read_text(encoding='utf-8'))
                if not (isinstance(library, dict) and set(library) == {'groups', 'items'}):
                    raise ValueError('Invalid library structure')
                if not (isinstance(library['groups'], list) and isinstance(library['items'], dict)):
                    raise ValueError('Invalid library structure')
                group_ids = set()
                group_names = set()
                for group in library['groups']:
                    if not (isinstance(group, dict) and set(group) == {'id', 'name'}):
                        raise ValueError('Invalid library structure')
                    if not (isinstance(group['id'], str) and group['id'] and group['id'] not in group_ids):
                        raise ValueError('Invalid library structure')
                    if not (isinstance(group['name'], str) and 0 < len(group['name'].strip()) <= 60):
                        raise ValueError('Invalid library structure')
                    if not (group['name'].casefold() not in group_names):
                        raise ValueError('Invalid library structure')
                    group_ids.add(group['id']); group_names.add(group['name'].casefold())
                for key, item in library['items'].items():
                    if not (isinstance(key, str) and isinstance(item, dict)):
                        raise ValueError('Invalid library structure')
                    if not (set(item) <= {'title', 'group_id' if legacy else 'group_ids', 'deleted_at'}):
                        raise ValueError('Invalid library structure')
                    if not ('title' not in item or isinstance(item['title'], str) and 0 < len(item['title'].strip()) <= 200):
                        raise ValueError('Invalid library structure')
                    if legacy:
                        if not (item.get('group_id') is None or isinstance(item['group_id'], str) and item['group_id'] in group_ids):
                            raise ValueError('Invalid library structure')
                        previous = item.pop('group_id', None)
                        item['group_ids'] = [previous] if previous else []
                    memberships = item.get('group_ids', [])
                    if not (isinstance(memberships, list) and all(isinstance(key, str) and key in group_ids for key in memberships)
                            and len(memberships) == len(set(memberships))):
                        raise ValueError('Invalid library structure')
                    if not (item.get('deleted_at') is None or isinstance(item['deleted_at'], str)):
                        raise ValueError('Invalid library structure')
                self.library = library
            except (ValueError, OSError, TypeError, KeyError) as exc:
                raise MediaError(f'本機分組管理資料無法讀取，已停止以免覆寫。請保留 data/jobs/{library_path.name} 並檢查備份。') from exc
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='cliptext')
        for path in directory.glob('*/job.json'):
            try:
                job = json.loads(path.read_text(encoding='utf-8'))
                if job['id'] != path.parent.name:
                    continue
                self.jobs[job['id']] = job
                if job['status'] in ACTIVE:
                    self.update(job['id'], status='interrupted', stage='上次處理已中斷', error='工具曾關閉；已完成的成果保留，請重新提交影片。')
            except (ValueError, KeyError, OSError):
                LOG.warning('Skipping unreadable job record: %s', path.name)

    def _save(self, job):
        directory = self.directory / job['id']
        temporary = directory / 'job.json.tmp'
        temporary.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(directory / 'job.json')

    def _reserve(self, title, language, analyze, **fields):
        job_id = uuid.uuid4().hex
        job = {'id': job_id, 'title': title, 'created_at': datetime.now(timezone.utc).isoformat(),
               'status': 'uploading', 'stage': '接收影片', 'language': language, 'analyze': analyze,
               'duration': None, 'source_file': None, 'text': '', 'segments': [], 'frames': [],
               'warnings': [], 'error': None, 'speech_status': 'pending', 'vision_status': 'pending' if analyze else 'skipped',
               **fields}
        directory = self.directory / job_id
        directory.mkdir()
        try:
            self._save(job)
        except BaseException:
            shutil.rmtree(directory)
            raise
        self.jobs[job_id] = job
        self.events[job_id] = threading.Event()
        return copy.deepcopy(job)

    def reserve(self, title, language, analyze):
        with self.lock:
            if self.active or any(job['status'] in ACTIVE for job in self.jobs.values()):
                raise Busy('正在處理另一支影片。連結可加入批次佇列；上傳檔案請等佇列完成。')
            job = self._reserve(title, language, analyze)
            self.active = job['id']
            return job

    def enqueue(self, urls, language, analyze, worker):
        with self.lock:
            if any(job['status'] == 'uploading' for job in self.jobs.values()):
                raise Busy('正在接收檔案；請等上傳完成後再加入連結。')
            pending = sum(job['status'] in ACTIVE for job in self.jobs.values())
            if pending + len(urls) > MAX_BATCH_LINKS:
                raise Busy(f'佇列最多 {MAX_BATCH_LINKS} 支未完成影片，目前已有 {pending} 支；請減少連結或稍後再提交。')
            batch_id = uuid.uuid4().hex
            jobs = []
            try:
                for index, url in enumerate(urls, 1):
                    jobs.append(self._reserve(f'網路影片 {index}', language, analyze, url=url,
                                             batch_id=batch_id, batch_index=index, status='queued', stage='排隊等待'))
                for job in jobs:
                    self.submit(job['id'], worker, queued=True)
            except BaseException:
                for job in jobs:
                    self.discard(job['id'])
                raise
            return {'batch_id': batch_id, 'jobs': [self.get(job['id']) for job in jobs]}

    def get(self, job_id, *, include_deleted=False):
        with self.lock:
            if job_id not in self.jobs:
                raise KeyError(job_id)
            item = self.library['items'].get(job_id, {})
            if item.get('deleted_at') and not include_deleted:
                raise KeyError(job_id)
            job = copy.deepcopy(self.jobs[job_id])
            job['original_title'] = job['title']
            job.update(item)
            job.setdefault('group_ids', [])
            job['group_id'] = job['group_ids'][0] if job['group_ids'] else None
            job.setdefault('deleted_at', None)
            return job

    def listing(self):
        with self.lock:
            return [self.get(key) for key in sorted(self.jobs, key=lambda k: self.jobs[k]['created_at'], reverse=True)
                    if not self.library['items'].get(key, {}).get('deleted_at')]

    def library_state(self):
        with self.lock:
            return {'groups': copy.deepcopy(self.library['groups']),
                    'jobs': [self.get(key, include_deleted=True) for key in
                             sorted(self.jobs, key=lambda k: self.jobs[k]['created_at'], reverse=True)]}

    def _save_library(self, library):
        temporary = self.directory / 'library-v2.json.tmp'
        temporary.write_text(json.dumps(library, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(self.directory / 'library-v2.json')
        self.library = library

    def _group_name(self, name, excluding=None):
        name = name.strip()
        if not name or len(name) > 60:
            raise MediaError('分組名稱須為 1–60 個字元。')
        if any(group['id'] != excluding and group['name'].casefold() == name.casefold() for group in self.library['groups']):
            raise MediaError('已有同名分組，請換一個名稱。')
        return name

    def create_group(self, name):
        with self.lock:
            group = {'id': uuid.uuid4().hex, 'name': self._group_name(name)}
            library = copy.deepcopy(self.library)
            library['groups'].append(group)
            self._save_library(library)
            return copy.deepcopy(group)

    def rename_group(self, group_id, name):
        with self.lock:
            if not any(group['id'] == group_id for group in self.library['groups']):
                raise KeyError(group_id)
            name = self._group_name(name, group_id)
            library = copy.deepcopy(self.library)
            for group in library['groups']:
                if group['id'] == group_id:
                    group['name'] = name
            self._save_library(library)

    def remove_group(self, group_id):
        with self.lock:
            if not any(group['id'] == group_id for group in self.library['groups']):
                raise KeyError(group_id)
            library = copy.deepcopy(self.library)
            library['groups'] = [group for group in library['groups'] if group['id'] != group_id]
            for item in library['items'].values():
                if group_id in item.get('group_ids', []):
                    item['group_ids'] = [key for key in item['group_ids'] if key != group_id]
            self._save_library(library)

    def _checked_groups(self, group_ids):
        if not isinstance(group_ids, list) or any(not isinstance(key, str) for key in group_ids):
            raise MediaError('請選擇有效的分組清單。')
        keys = list(dict.fromkeys(group_ids))
        known = {group['id'] for group in self.library['groups']}
        if any(key not in known for key in keys):
            raise MediaError('分組已不存在，請重新選擇。')
        return keys

    def rename(self, job_id, title, *, group_id=None, move=False, group_ids=None):
        with self.lock:
            job = self.get(job_id)
            if self.active == job_id or self.jobs[job_id]['status'] in ACTIVE:
                raise Busy('請等影片處理結束後再管理。')
            title = title.strip()
            if not title or len(title) > 200:
                raise MediaError('影片名稱須為 1–200 個字元。')
            memberships = None
            if group_ids is not None:
                memberships = self._checked_groups(group_ids)
            elif move:
                memberships = self._checked_groups(job['group_ids'] + [group_id]) if group_id is not None else []
            library = copy.deepcopy(self.library)
            library['items'].setdefault(job_id, {})['title'] = title
            if memberships is not None:
                library['items'][job_id]['group_ids'] = memberships
            self._save_library(library)

    def manage(self, job_ids, action, group_id=None, *, group_ids=None, expected=None):
        with self.lock:
            if not job_ids or action not in ('move', 'add_groups', 'remove_groups', 'trash', 'restore'):
                raise MediaError('請選擇影片及支援的管理操作。')
            keys = list(dict.fromkeys(job_ids))
            memberships = []
            if action in ('add_groups', 'remove_groups'):
                memberships = self._checked_groups(group_ids or [])
                if not memberships:
                    raise MediaError('請至少選擇一個分組。')
            elif action == 'move' and group_id is not None:
                memberships = self._checked_groups([group_id])
            if expected is not None and set(expected) != set(keys):
                raise MediaError('核對清單與選取影片不一致。')
            for key in keys:
                job = self.get(key, include_deleted=True)
                if expected is not None and expected[key] != {field: job.get(field) for field in ('title', 'group_ids', 'deleted_at', 'status')}:
                    raise Busy('影片或分組已變更，未執行管理操作。')
                if self.active == key or job['status'] in ACTIVE:
                    raise Busy('請等影片處理結束後再管理。')
                if bool(job['deleted_at']) != (action == 'restore'):
                    raise MediaError('影片位置已變更，請重新整理後再操作。')
            library = copy.deepcopy(self.library)
            now = datetime.now(timezone.utc).isoformat()
            for key in keys:
                item = library['items'].setdefault(key, {})
                if action in ('move', 'add_groups'):
                    item['group_ids'] = list(dict.fromkeys(item.get('group_ids', []) + memberships)) if memberships else []
                elif action == 'remove_groups':
                    item['group_ids'] = [group for group in item.get('group_ids', []) if group not in memberships]
                else:
                    item['deleted_at'] = now if action == 'trash' else None
            self._save_library(library)

    def update(self, job_id, **changes):
        with self.lock:
            self.jobs[job_id].update(changes)
            self._save(self.jobs[job_id])

    def submit(self, job_id, worker, *, queued=False):
        if not queued:
            self.update(job_id, status='queued', stage='排隊等待')
        cancel = self.events[job_id]
        def work():
            try:
                with self.lock:
                    # Batch admission holds this lock through scheduling. A rejected
                    # submission removes all reservations before any worker can start.
                    if job_id not in self.jobs:
                        return
                    if cancel.is_set():
                        raise Cancelled()
                    self.active = job_id
                    self.update(job_id, status='running', stage='開始處理')
                worker(self, job_id, cancel)
            except Cancelled:
                self.update(job_id, status='cancelled', stage='已取消')
            except MediaError as exc:
                self.update(job_id, status='failed', stage='無法完成', error=str(exc))
            except Exception:
                LOG.exception('Job failed: %s', job_id)
                self.update(job_id, status='failed', stage='無法完成', error='處理時遇到錯誤，請查看啟動視窗的紀錄，或改試其他檔案。')
            finally:
                (self.directory / job_id / 'audio.wav').unlink(missing_ok=True)
                with self.lock:
                    if self.active == job_id:
                        self.active = None
                    self.events.pop(job_id, None)
        self.executor.submit(work)

    def cancel(self, job_id):
        with self.lock:
            job = self.get(job_id)
            if job['status'] not in ACTIVE or job_id not in self.events:
                raise Busy('這項工作已結束。')
            self.events[job_id].set()
            if job['status'] == 'queued' and self.active != job_id:
                self.update(job_id, status='cancelled', stage='已取消排隊')
            else:
                self.update(job_id, status='cancelling', stage='正在取消')

    def delete(self, job_id):
        with self.lock:
            self.get(job_id)
            if self.active == job_id or job_id in self.events:
                raise Busy('請先取消正在處理的影片，再刪除。')
            shutil.rmtree(self.directory / job_id)
            del self.jobs[job_id]

    def discard(self, job_id):
        with self.lock:
            if self.active == job_id:
                self.active = None
            self.events.pop(job_id, None)
            self.delete(job_id)

    def close(self):
        with self.lock:
            for event in self.events.values():
                event.set()
        self.executor.shutdown(wait=True, cancel_futures=True)


def process_job(store: JobStore, job_id: str, cancel: threading.Event):
    directory = store.directory / job_id
    job = store.get(job_id)
    store.update(job_id, status='running', stage='讀取影片')
    if job.get('url'):
        store.update(job_id, stage='取得網路影片')
        source, title = download_video(job['url'], directory, cancel)
        store.update(job_id, source_file=source.name, title=title)
    else:
        source = directory / job['source_file']
    info = inspect_media(source)
    store.update(job_id, **info)
    warnings = []
    if info['has_audio']:
        store.update(job_id, stage='提取聲音', speech_status='running')
        try:
            audio = directory / 'audio.wav'
            extract_audio(source, audio, cancel)
            store.update(job_id, stage='辨識語音', speech_progress=None)
            repair = job.get('speech_profile') == 'speech-repair'
            model = ROOT / 'data' / 'models' / ('whisper-large-v3-turbo' if repair else 'whisper-small')
            if not (model / 'config.json').exists():
                raise MediaError('語音模型尚未下載，請執行 scripts/setup.sh。')
            output = directory / 'transcript.json'
            last_progress = -1
            def progress():
                nonlocal last_progress
                progress_file = output.with_suffix('.progress.json')
                try:
                    note = json.loads(progress_file.read_text())
                    ratio = note['seconds'] / note.get('total_seconds', info['duration'])
                except (OSError, ValueError, TypeError, KeyError, ZeroDivisionError):
                    return
                if not math.isfinite(ratio) or ratio < 0:
                    return
                percent = int(min(0.99, ratio) * 100)
                if percent > last_progress:
                    store.update(job_id, speech_progress=percent)
                    last_progress = percent
            command = [sys.executable, '-m', 'cliptext.complete_audio', str(audio), str(output), str(model), str(ROOT / 'data/models/silero-vad.jit')] if repair else [sys.executable, '-m', 'cliptext.transcribe', str(audio), str(output), str(model), job['language']]
            run(command, cancel, max(3600, int(info['duration'] * 2)), on_tick=progress)
            result = json.loads(output.read_text(encoding='utf-8'))
            (directory / 'transcript.txt').write_text(result['text'], encoding='utf-8')
            (directory / 'transcript.srt').write_text(render_srt(result['segments']), encoding='utf-8')
            unresolved = result.get('uncovered_intervals', [])
            recovery_failed = result.get('recovery_failures', [])
            store.update(job_id, **result, speech_progress=100, speech_status='partial' if unresolved or recovery_failed else 'complete' if result['text'] else 'empty')
            if repair:
                warnings.append('本機Turbo及人聲檢測的機器稿；非口述聲與未辨識口述分列，並非人工校訂。')
            if recovery_failed:
                warnings.append('部分區間補辨識失敗，已保留取得的逐字稿；請對照原片核對。')
            if unresolved:
                def timestamp(seconds):
                    return f'{int(seconds // 60):02}:{int(seconds % 60):02}'
                intervals = '、'.join(f"{timestamp(gap['start'])}–{timestamp(gap['end'])}" for gap in unresolved[:3])
                warnings.append(f'這些有聲區間仍未辨識出文字：{intervals}。可能是音樂、非口述聲或漏句，請播放核對；畫面字幕請查看「畫面辨識」。')
            if not result['text']:
                warnings.append('未辨識到清楚語音；若影片有說話聲，可指定語言後重新嘗試。')
        except MediaError as exc:
            warnings.append(str(exc))
            store.update(job_id, speech_status='failed', warnings=warnings)
    else:
        store.update(job_id, speech_status='no_audio')
        warnings.append('影片沒有音軌，無法產生口述逐字稿。')
    if cancel.is_set():
        raise Cancelled()
    if job['analyze'] and info['has_video']:
        store.update(job_id, stage='辨識畫面', vision_status='running', warnings=warnings)
        try:
            frames = sample_frames(source, directory, info['duration'], cancel)
            store.update(job_id, frames=frames)
            frames = analyze_frames(directory, frames, cancel)
            (directory / 'frames.json').write_text(json.dumps(frames, ensure_ascii=False, indent=2), encoding='utf-8')
            store.update(job_id, frames=frames, vision_status='complete')
        except MediaError as exc:
            warnings.append(f'畫面分析未完成：{exc}')
            store.update(job_id, vision_status='failed')
    elif job['analyze']:
        store.update(job_id, vision_status='no_video')
        warnings.append('檔案只有聲音，沒有可分析的畫面。')
    if cancel.is_set():
        raise Cancelled()
    final = store.get(job_id)
    failed = final['speech_status'] == 'failed' and final['vision_status'] != 'complete'
    partial = final['speech_status'] == 'partial' or 'failed' in (final['speech_status'], final['vision_status'])
    status = 'failed' if failed else 'partial' if partial else 'complete'
    store.update(job_id, status=status, stage='處理未完成' if failed else '部分完成' if partial else '處理完成', warnings=warnings)
