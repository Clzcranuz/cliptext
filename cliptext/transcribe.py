"""Run bounded speech chunks in a cancellable inference process."""
import json
import re
import sys
import wave
from contextlib import redirect_stderr
from pathlib import Path

import numpy as np


class DecoderProgress:
    # mlx-whisper 0.4.3 reports actual consumed frames on stderr. If the
    # format changes, the normal completed-chunk updates still work.
    pattern = re.compile(r'\|\s*(\d+)/(\d+)\s*\[')

    def __init__(self, stream, report):
        self.stream = stream
        self.report = report

    def write(self, text):
        if match := self.pattern.search(text):
            done, total = map(int, match.groups())
            if 0 < done < total:
                self.report(done / total)
        return self.stream.write(text)

    def __getattr__(self, name):
        return getattr(self.stream, name)


def transcribe_audio(source, model, language, speech=None, *, chunk_seconds=300, progress=None):
    segments = []
    detected = None
    recovery_intervals = []
    uncovered_intervals = []
    recovery_failures = []

    def decode(samples, offset, report=None):
        nonlocal speech, detected
        if not samples.size or float(np.max(np.abs(samples))) < 0.0005:
            return []
        if speech is None:
            import mlx_whisper
            speech = mlx_whisper.transcribe
        options = dict(path_or_hf_repo=model, language=None if language == 'auto' else language,
                       verbose=False, condition_on_previous_text=False, temperature=0,
                       no_speech_threshold=0.6, logprob_threshold=-1.0)
        if report is not None:
            with redirect_stderr(DecoderProgress(sys.stderr, report)):
                result = speech(samples, **options)
        else:
            result = speech(samples, **options)
        detected = detected or result.get('language')
        length = len(samples) / 16000
        decoded = []
        for segment in result['segments']:
            # Whisper may override no-speech detection using log probability.
            # Do not publish text it still rates as more likely non-speech.
            if segment.get('no_speech_prob', 0) > 0.6:
                continue
            text = segment['text'].strip()
            begin = max(0, min(length, float(segment['start'])))
            end = max(begin, min(length, float(segment['end'])))
            if text and end > begin:
                decoded.append({'start':offset + begin, 'end':offset + end, 'text':text})
        return decoded

    def gaps(decoded, length):
        cursor = 0
        for segment in sorted(decoded, key=lambda segment: segment['start']):
            if segment['start'] - cursor >= 8:
                yield cursor, segment['start']
            cursor = max(cursor, segment['end'])
        if length - cursor >= 8:
            yield cursor, length

    with wave.open(str(source)) as audio:
        if audio.getnchannels() != 1 or audio.getsampwidth() != 2 or audio.getframerate() != 16000:
            raise ValueError('Expected mono 16 kHz PCM audio')
        total = audio.getnframes()
        for start in range(0, total, chunk_seconds * 16000):
            samples = np.frombuffer(audio.readframes(chunk_seconds * 16000), dtype=np.int16).astype(np.float32) / 32768
            length = len(samples) / 16000
            report = (lambda fraction: progress(start / 16000 + length * fraction)) if progress else None
            decoded = decode(samples, 0, report)
            # A premature end token can skip later speech in the same window.
            # Retry only uncovered intervals, once, in bounded short windows.
            for begin, end in list(gaps(decoded, length)):
                first, last = round(begin * 16000), round(end * 16000)
                if float(np.max(np.abs(samples[first:last]))) < 0.0005:
                    continue
                recovery_intervals.append({'start':start / 16000 + begin, 'end':start / 16000 + end})
                try:
                    position = first
                    while position < last:
                        stop = min(last, position + 10 * 16000)
                        # Avoid decoding an isolated sub-two-second tail, which
                        # can turn a breath or music into an invented subtitle.
                        if last - stop < 2 * 16000:
                            stop = last
                        decoded.extend(decode(samples[position:stop], position / 16000))
                        position = stop
                except Exception as exc:
                    recovery_failures.append({'start':start / 16000 + begin,
                                              'end':start / 16000 + end, 'error':type(exc).__name__})
                    break
            decoded.sort(key=lambda segment: segment['start'])
            for begin, end in gaps(decoded, length):
                if float(np.max(np.abs(samples[round(begin * 16000):round(end * 16000)]))) >= 0.0005:
                    uncovered_intervals.append({'start':start / 16000 + begin, 'end':start / 16000 + end})
            segments.extend({**segment, 'start':start / 16000 + segment['start'], 'end':start / 16000 + segment['end']} for segment in decoded)
            if progress:
                progress(min(total, start + len(samples)) / 16000)
    return {'text':'\n'.join(s['text'] for s in segments), 'segments':segments, 'language':detected,
            'processed_seconds':total / 16000, 'recovery_intervals':recovery_intervals,
            'uncovered_intervals':uncovered_intervals, 'recovery_failures':recovery_failures}


def main():
    source, destination, model, language = sys.argv[1:]
    progress_path = Path(destination).with_suffix('.progress.json')
    with wave.open(source) as audio:
        total_seconds = audio.getnframes() / audio.getframerate()
    def progress(seconds):
        temporary = progress_path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'seconds':seconds, 'total_seconds':total_seconds}), encoding='utf-8')
        temporary.replace(progress_path)
    result = transcribe_audio(source, model, language, progress=progress)
    Path(destination).write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')


if __name__ == '__main__':
    main()
