"""Opt-in local speech repair. Nonvoice is classified separately, never filled with text."""
import json
import hashlib
import math
import sys
import wave
from pathlib import Path

import numpy as np

RATE = 16000


def uncovered(voices, segments):
    missing = []
    for voice in voices:
        cursor = voice['start']
        overlaps = any(min(voice['end'], x['end']) > max(voice['start'], x['start']) for x in segments)
        if not overlaps:
            missing.append(dict(voice))
            continue
        for segment in sorted(segments, key=lambda s: s['start']):
            start = max(voice['start'], segment['start'])
            end = min(voice['end'], segment['end'])
            if end <= start:
                continue
            if start - cursor >= .064:
                missing.append({'start': cursor, 'end': start})
            cursor = max(cursor, end)
        if voice['end'] - cursor >= .064:
            missing.append({'start': cursor, 'end': voice['end']})
    return missing


def decode_speech(audio, voices, speech, progress=None):
    duration = len(audio) / RATE
    for voice in voices:
        if not (math.isfinite(voice['start']) and math.isfinite(voice['end']) and 0 <= voice['start'] < voice['end'] <= duration):
            raise ValueError('Invalid voice interval')
    segments = []
    attempts = []
    failures = []

    def decode(start, end, target=None):
        first, last = round(start * RATE), round(end * RATE)
        try:
            result = speech(audio[first:last], language='zh', condition_on_previous_text=False,
                            temperature=0, no_speech_threshold=.6, logprob_threshold=-1., verbose=False, word_timestamps=target is not None)
        except Exception as exc:
            failures.append({'start': start, 'end': end, 'error': type(exc).__name__})
            return
        accepted = []
        for item in result.get('segments', []):
            if item.get('no_speech_prob', 0) > .6 or item.get('avg_logprob', 0) < -1 or item.get('compression_ratio', 0) > 2.4:
                continue
            begin, stop = float(item['start']), float(item['end'])
            if not (math.isfinite(begin) and math.isfinite(stop)):
                raise ValueError('Nonfinite decoder interval')
            begin = max(0., min(end-start, begin)) + start
            stop = max(0., min(end-start, stop)) + start
            text = str(item['text']).strip()
            if text and stop > begin:
                if target and not (begin >= target['start']-.064 and stop <= target['end']+.064):
                    words = []
                    for word in item.get('words', []):
                        a, b = float(word['start'])+start, float(word['end'])+start
                        if not (math.isfinite(a) and math.isfinite(b) and start <= a <= b <= end):
                            raise ValueError('Invalid decoder word interval')
                        if a == b:
                            continue
                        if a >= target['start']-.064 and b <= target['end']+.064:
                            words.append({'start': a, 'end': b, 'word': str(word['word'])})
                    if not words:
                        continue
                    begin, stop = words[0]['start'], words[-1]['end']
                    text = ''.join(w['word'] for w in words).strip()
                if target and any(min(stop, old['end'])-max(begin, old['start']) > .064 for old in segments):
                    continue
                if text:
                    accepted.append({'start': begin, 'end': stop, 'text': text})
        segments.extend(accepted)
        attempts.append({'start': start, 'end': end, 'target': target, 'accepted_segments': len(accepted),
                         'context_result': [{k: item[k] for k in ('start', 'end', 'text', 'words', 'no_speech_prob', 'avg_logprob', 'compression_ratio') if k in item} for item in result.get('segments', [])]})

    # Padded, merged voice windows retain weak boundary words and cap decode length.
    windows = []
    for voice in sorted(voices, key=lambda s: s['start']):
        start, end = max(0., voice['start']-.4), min(duration, voice['end']+.4)
        if windows and start <= windows[-1]['end']:
            windows[-1]['end'] = max(windows[-1]['end'], end)
        else:
            windows.append({'start': start, 'end': end})
    for window in windows:
        start = window['start']
        while start < window['end']:
            end = min(window['end'], start+28.)
            decode(start, end)
            start = end
            if progress:
                progress(end)
    # One bounded contextual pass over remaining detected speech. Never lower guards.
    gaps = uncovered(voices, segments)
    for gap in gaps:
        start = max(0., gap['start']-1.)
        end = min(duration, gap['end']+1.)
        while start < end:
            stop = min(end, start+20.)
            decode(start, stop, gap)
            start = stop
    unique = {(s['start'], s['end'], s['text']): s for s in segments}
    segments = sorted(unique.values(), key=lambda s: (s['start'], s['end']))
    return {'text': '\n'.join(s['text'] for s in segments), 'segments': segments, 'language': 'zh',
            'processed_seconds': duration, 'recovery_intervals': gaps,
            'uncovered_intervals': uncovered(voices, segments), 'recovery_failures': failures,
            'repair_profile': 'local-turbo-vad-v1', 'coverage_alignment_tolerance_seconds': .064, 'speech_intervals': voices, 'decode_attempts': attempts}


def detect_voice(audio, model_path):
    import torch
    torch.set_num_threads(1)
    model = torch.jit.load(str(model_path), map_location='cpu')
    model.eval()
    model.reset_states()
    probabilities = []
    with torch.inference_mode():
        for first in range(0, len(audio), 512):
            samples = audio[first:first+512]
            if len(samples) < 512:
                samples = np.pad(samples, (0, 512-len(samples)))
            probability = float(model(torch.from_numpy(samples.copy()), RATE).item())
            if not math.isfinite(probability) or not 0 <= probability <= 1:
                raise ValueError('Invalid VAD probability')
            probabilities.append(probability)
    return voice_intervals(probabilities, len(audio)/RATE), probabilities


def voice_intervals(probabilities, duration):
    # Conservative onset and hysteresis. Keep short voice spans; pad during ASR.
    voices = []
    start = None
    silence = None
    for index, probability in enumerate(probabilities):
        time = index * 512 / RATE
        if probability >= .35:
            if start is None:
                start = max(0., time-.15)
            silence = None
        elif start is not None and probability < .20:
            if silence is None:
                silence = time
            if time-silence >= .3:
                voices.append({'start': start, 'end': min(duration, silence+.15)})
                start = silence = None
        elif start is not None:
            silence = None
    if start is not None:
        voices.append({'start': start, 'end': duration})
    return voices


def assess_machine_result(result, vision_status, nonlexical=()):
    """Machine completion preserves timing uncertainties; it is not word-level certification."""
    duration = result['processed_seconds']
    if not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0:
        raise ValueError('Invalid processed duration')
    voices, segments = result['speech_intervals'], result['segments']
    for row in voices + segments + result['uncovered_intervals']:
        if not (math.isfinite(row['start']) and math.isfinite(row['end']) and 0 <= row['start'] < row['end'] <= duration):
            raise ValueError('Invalid assessment interval')
    spoken = [s for s in segments if str(s.get('text', '')).strip()]
    nonlexical = list(nonlexical)
    if any(v not in voices or any(min(v['end'], s['end']) > max(v['start'], s['start']) for s in spoken) for v in nonlexical):
        raise ValueError('Nonlexical decision must match an exact untranscribed voice interval')
    voices = [v for v in voices if v not in nonlexical]
    gaps = uncovered(voices, spoken)
    whole_missing = [v for v in voices if not any(min(v['end'], s['end']) > max(v['start'], s['start']) for s in spoken)]
    blocking = [g for g in gaps if g['end']-g['start'] >= 8 or any(g['start'] == v['start'] and g['end'] == v['end'] for v in whole_missing)]
    warnings = [g for g in gaps if g not in blocking]
    return {'policy': 'machine-completion-v1', 'eligible': not blocking and not result['recovery_failures'] and vision_status == 'complete',
            'long_gap_threshold_seconds': 8, 'whole_untranscribed_voice_always_blocks': True,
            'alignment_warnings': warnings, 'blocking_intervals': blocking,
            'no_voice_detected': not result['speech_intervals'], 'owner_confirmed_nonlexical': nonlexical, 'word_accuracy_certified': False}


def assess_saved_repair(store, job_id, adjudication=None):
    """Derive status from immutable repair artifacts, retaining the previous quality record."""
    from .media import MediaError
    with store.lock:
        job = store.get(job_id)
        if job.get('speech_profile') != 'speech-repair' or job.get('repair_profile') != 'local-turbo-vad-v1' or job['status'] not in {'partial', 'complete'} or store.active == job_id or job.get('speech_status') == 'failed' or job.get('error'):
            raise MediaError('只能評估已結束的本機語音修復結果。')
        directory = store.directory / job_id
        raw_path = directory / 'transcript.json'
        raw_bytes = raw_path.read_bytes()
        raw = json.loads(raw_bytes)
        fingerprint = hashlib.sha256(raw_bytes).hexdigest()
        previous = job.get('machine_assessment')
        if previous and previous.get('transcript_sha256') != fingerprint:
            raise MediaError('逐字稿證據已變更，未重用完成判定。')
        activity = directory / 'voice-activity.json'
        activity_bytes = activity.read_bytes()
        if hashlib.sha256(activity_bytes).hexdigest() != raw['voice_detection']['audit_sha256']:
            raise MediaError('人聲檢測證據已變更，未修改完成狀態。')
        audit = json.loads(activity_bytes)
        probabilities = audit['probabilities']
        expected_frames = math.ceil(round(raw['processed_seconds']*RATE)/512)
        if len(probabilities) != expected_frames or audit['speech_intervals'] != raw['speech_intervals'] or audit['frame_seconds'] != .032 or any(type(p) not in (int, float) or not math.isfinite(p) or not 0 <= p <= 1 for p in probabilities):
            raise MediaError('人聲檢測範圍不完整，未修改完成狀態。')
        if voice_intervals(probabilities, raw['processed_seconds']) != raw['speech_intervals']:
            raise MediaError('人聲機率與區間不一致，未修改完成狀態。')
        if raw['segments'] != job['segments'] or raw['text'] != job['text'] or raw['repair_profile'] != job['repair_profile']:
            raise MediaError('逐字稿證據與工作不一致，未修改完成狀態。')
        decision = adjudication or job.get('owner_voice_adjudication')
        if decision and (decision.get('basis') != 'owner-confirmed-nonlexical' or decision.get('transcript_sha256') != fingerprint):
            raise MediaError('非詞語聲裁定未綁定此逐字稿，未修改完成狀態。')
        if previous and adjudication and adjudication != job.get('owner_voice_adjudication'):
            raise MediaError('完成評估已凍結，未替換原裁定。')
        try:
            assessment = assess_machine_result(raw, job['vision_status'], decision['intervals'] if decision else [])
        except (ValueError, KeyError, TypeError) as exc:
            raise MediaError('修復證據不合法，未修改完成狀態。') from exc
        assessment.update(transcript_sha256=fingerprint, voice_audit_sha256=hashlib.sha256(activity_bytes).hexdigest())
        if previous:
            if previous != assessment:
                raise MediaError('評估證據已變更，未重用完成判定。')
            return job
        before = directory / 'before-machine-assessment.json'
        if not before.exists():
            temporary = before.with_suffix('.tmp')
            temporary.write_bytes((directory / 'job.json').read_bytes())
            temporary.replace(before)
        warnings = list(job.get('warnings', []))
        decision_fields = {'owner_voice_adjudication': decision} if decision else {}
        if assessment['eligible']:
            warnings = [w for w in warnings if not w.startswith('這些有聲區間仍未辨識出文字：')]
            if assessment['alignment_warnings']:
                warnings.append(f"機器流程已完成；保留{len(assessment['alignment_warnings'])}個短人聲／時間對齊疑點，並非逐字校訂。")
            if assessment['owner_confirmed_nonlexical']:
                warnings.append('Owner確認指定聲音為非詞語聲；保留原音與裁定區間，未補造文字。')
            if assessment['no_voice_detected']:
                warnings.append('人聲模型未檢出語音；此為機器判斷，畫面文字另見OCR。')
            store.update(job_id, status='complete', speech_status='complete' if raw['text'] else 'empty', stage='處理完成', warnings=warnings, machine_assessment=assessment, **decision_fields)
        else:
            store.update(job_id, machine_assessment=assessment, **decision_fields)
        return store.get(job_id)


def main():
    source, destination, model_path, vad_path = map(Path, sys.argv[1:])
    with wave.open(str(source)) as stream:
        if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (1, 2, RATE):
            raise ValueError('Expected mono 16 kHz PCM')
        audio = np.frombuffer(stream.readframes(stream.getnframes()), dtype=np.int16).astype(np.float32)/32768
    voices, probabilities = detect_voice(audio, vad_path)
    import mlx_whisper
    def speech(samples, **kwargs):
        return mlx_whisper.transcribe(samples, path_or_hf_repo=str(model_path), **kwargs)
    def progress(seconds):
        path = destination.with_suffix('.progress.json')
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'seconds': seconds, 'total_seconds': len(audio) / RATE}))
        temporary.replace(path)
    result = decode_speech(audio, voices, speech, progress)
    activity_path = destination.with_name('voice-activity.json')
    activity_path.write_text(json.dumps({'probabilities': probabilities, 'frame_seconds': .032,
                                        'speech_intervals': voices}), encoding='utf-8')
    result['voice_detection'] = {'model': 'silero-vad', 'onset': .35, 'release': .20,
                                 'frame_seconds': .032, 'audit_file': activity_path.name,
                                 'audit_sha256': hashlib.sha256(activity_path.read_bytes()).hexdigest()}
    destination.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')


if __name__ == '__main__':
    main()
