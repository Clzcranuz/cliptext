import json
import subprocess
import sys
import wave
from pathlib import Path
from threading import Event

import pytest

from cliptext import jobs
from cliptext.media import MediaError


@pytest.fixture
def model_config(tmp_path, monkeypatch):
    model = tmp_path / 'data' / 'models' / 'whisper-small'
    model.mkdir(parents=True)
    (model / 'config.json').write_text('{}', encoding='utf-8')
    monkeypatch.setattr(jobs, 'ROOT', tmp_path)


def test_digital_silence_produces_no_invented_transcript(tmp_path):
    audio = tmp_path / 'silence.wav'
    with wave.open(str(audio), 'wb') as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16000)
        output.writeframes(b'\x00\x00' * 16000)
    result = tmp_path / 'result.json'
    subprocess.run([sys.executable, '-m', 'cliptext.transcribe', str(audio), str(result), str(tmp_path / 'no-model-needed'), 'auto'], check=True, timeout=15)
    assert json.loads(result.read_text()) == {'text':'','segments':[],'language':None,
        'processed_seconds':1, 'recovery_intervals':[], 'uncovered_intervals':[], 'recovery_failures':[]}


@pytest.mark.usefixtures('model_config')
def test_vision_failure_preserves_completed_transcript(tmp_path, monkeypatch):
    store = jobs.JobStore(tmp_path)
    job = store.reserve('video.mp4', 'zh', True)
    directory = tmp_path / job['id']
    (directory / 'source.mp4').write_bytes(b'source')
    store.update(job['id'], source_file='source.mp4')
    monkeypatch.setattr(jobs, 'inspect_media', lambda _: {'duration':1,'has_audio':True,'has_video':True})
    monkeypatch.setattr(jobs, 'extract_audio', lambda *args: None)
    def inference(command, *args, **kwargs):
        Path(command[4]).write_text(json.dumps({'text':'你好','segments':[{'start':0,'end':1,'text':'你好'}],'language':'zh'}))
        return ''
    monkeypatch.setattr(jobs, 'run', inference)
    monkeypatch.setattr(jobs, 'sample_frames', lambda *args: [])
    def fail_vision(*args):
        raise MediaError('test unavailable')
    monkeypatch.setattr(jobs, 'analyze_frames', fail_vision)
    try:
        jobs.process_job(store, job['id'], Event())
        result = store.get(job['id'])
        assert result['text'] == '你好'
        assert result['speech_status'] == 'complete'
        assert result['vision_status'] == 'failed'
        assert result['status'] == 'partial'
        assert (directory / 'transcript.srt').read_text() == '1\n00:00:00,000 --> 00:00:01,000\n你好\n'
    finally:
        store.close()


@pytest.mark.usefixtures('model_config')
def test_unresolved_audio_gaps_are_partial_and_keep_available_transcript(tmp_path, monkeypatch):
    store = jobs.JobStore(tmp_path)
    job = store.reserve('speech.mp4', 'zh', False)
    directory = tmp_path / job['id']
    (directory / 'source.mp4').write_bytes(b'source')
    store.update(job['id'], source_file='source.mp4')
    monkeypatch.setattr(jobs, 'inspect_media', lambda _: {'duration':23,'has_audio':True,'has_video':True})
    monkeypatch.setattr(jobs, 'extract_audio', lambda *args: None)
    result = {'text':'開頭', 'segments':[{'start':0, 'end':2, 'text':'開頭'}], 'language':'zh',
              'processed_seconds':23, 'recovery_intervals':[{'start':2,'end':23}],
              'uncovered_intervals':[{'start':2,'end':23}]}
    def inference(command, *args, **kwargs):
        Path(command[4]).write_text(json.dumps(result))
        return ''
    monkeypatch.setattr(jobs, 'run', inference)
    try:
        jobs.process_job(store, job['id'], Event())
        saved = store.get(job['id'])
        assert saved['status'] == saved['speech_status'] == 'partial'
        assert saved['text'] == '開頭'
        assert any('00:02' in warning and '00:23' in warning for warning in saved['warnings'])
        assert (directory / 'transcript.txt').read_text() == '開頭'
        assert (directory / 'transcript.srt').read_text().startswith('1\n00:00:00,000')
    finally:
        store.close()


@pytest.mark.usefixtures('model_config')
def test_speech_progress_is_monotonic_and_reaches_100_only_after_result(tmp_path, monkeypatch):
    store = jobs.JobStore(tmp_path)
    job = store.reserve('speech.mp4', 'zh', False)
    job_id = job['id']
    store.update(job_id, source_file='source.mp4')
    monkeypatch.setattr(jobs, 'inspect_media', lambda _: {'duration': 12, 'has_audio': True, 'has_video': False})
    monkeypatch.setattr(jobs, 'extract_audio', lambda *args: None)

    def inference(command, *args, on_tick, **kwargs):
        output = Path(command[4])
        note = output.with_suffix('.progress.json')
        assert store.get(job_id).get('speech_progress') is None
        for seconds, expected in ((4, 40), (3, 40), (10, 99)):
            note.write_text(json.dumps({'seconds': seconds, 'total_seconds': 10}))
            on_tick()
            assert store.get(job_id)['speech_progress'] == expected
        output.write_text(json.dumps({'text': '完成', 'segments': [], 'language': 'zh'}))
        return ''

    monkeypatch.setattr(jobs, 'run', inference)
    try:
        jobs.process_job(store, job_id, Event())
        saved = store.get(job_id)
        assert saved['speech_progress'] == 100
        assert saved['speech_status'] == 'complete'
    finally:
        store.close()
