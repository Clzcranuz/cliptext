import wave
import numpy as np


def test_chunking_keeps_tail_timestamps_and_skips_silence(tmp_path):
    from cliptext.transcribe import transcribe_audio
    source=tmp_path/'audio.wav'
    with wave.open(str(source),'wb') as output:
        output.setnchannels(1);output.setsampwidth(2);output.setframerate(16000)
        output.writeframes(np.concatenate([np.full(32000,1000,dtype=np.int16),np.zeros(32000,dtype=np.int16),np.full(8000,1000,dtype=np.int16)]).tobytes())
    lengths=[];progress=[]
    def speech(samples,**kwargs):
        lengths.append(len(samples))
        return {'language':'zh','segments':[{'start':0,'end':len(samples)/16000,'text':'你好'}]}
    result=transcribe_audio(source,'model','auto',speech,chunk_seconds=2,progress=progress.append)
    assert lengths==[32000,8000]
    assert [(s['start'],s['end']) for s in result['segments']]==[(0,2),(4,4.5)]
    assert result['text']=='你好\n你好'
    assert progress==[2,4,4.5]


def test_short_recovery_finds_speech_after_premature_window_end(tmp_path):
    from cliptext.transcribe import transcribe_audio
    source = tmp_path / 'speech.wav'
    with wave.open(str(source), 'wb') as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(16000)
        output.writeframes(np.full(23 * 16000, 1000, dtype=np.int16).tobytes())
    calls = []; progress = []
    def speech(samples, **kwargs):
        calls.append(len(samples) / 16000)
        if len(calls) == 1:
            return {'language':'zh', 'segments':[{'start':0, 'end':2, 'text':'開頭'}]}
        return {'language':'zh', 'segments':[{'start':0.5, 'end':len(samples)/16000 + 5, 'text':'後面的口述'}]}
    result = transcribe_audio(source, 'model', 'auto', speech, progress=progress.append)
    assert calls == [23, 10, 11]
    assert result['segments'][0] == {'start':0, 'end':2, 'text':'開頭'}
    assert [s['start'] for s in result['segments']] == [0, 2.5, 12.5]
    assert result['segments'][-1]['end'] == 23
    assert progress == [23]
    assert result['processed_seconds'] == 23
    assert result['recovery_intervals'] == [{'start':2, 'end':23}]


def test_recovery_covers_leading_and_middle_gaps_without_replacing_speech(tmp_path):
    from cliptext.transcribe import transcribe_audio
    source = tmp_path / 'speech.wav'
    with wave.open(str(source), 'wb') as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(16000)
        output.writeframes(np.full(30 * 16000, 1000, dtype=np.int16).tobytes())
    calls = []
    def speech(samples, **kwargs):
        calls.append(len(samples)/16000)
        if len(calls) == 1:
            return {'language':'zh', 'segments':[{'start':10, 'end':12, 'text':'原句一'}, {'start':25, 'end':30, 'text':'原句二'}]}
        return {'language':'zh', 'segments':[{'start':0, 'end':min(1, len(samples)/16000), 'text':'找回'}]}
    result = transcribe_audio(source, 'model', 'zh', speech)
    assert calls == [30, 10, 10, 3]
    assert [s['start'] for s in result['segments']] == [0, 10, 12, 22, 25]
    assert result['recovery_intervals'] == [{'start':0, 'end':10}, {'start':12, 'end':25}]
    assert result['text'].count('原句一') == result['text'].count('原句二') == 1


def test_recovery_does_not_redecode_digital_silence_or_invent_words(tmp_path):
    from cliptext.transcribe import transcribe_audio
    source = tmp_path / 'speech.wav'
    with wave.open(str(source), 'wb') as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(16000)
        output.writeframes(np.concatenate([np.full(2*16000,1000,dtype=np.int16),np.zeros(21*16000,dtype=np.int16)]).tobytes())
    calls = []
    def speech(samples, **kwargs):
        calls.append(len(samples))
        return {'language':'zh', 'segments':[{'start':0, 'end':2, 'text':'僅此一句'}]}
    result = transcribe_audio(source, 'model', 'zh', speech)
    assert calls == [23*16000]
    assert result['text'] == '僅此一句'
    assert result['processed_seconds'] == 23


def test_empty_non_silent_recovery_remains_empty_and_bounded(tmp_path):
    from cliptext.transcribe import transcribe_audio
    source = tmp_path / 'music.wav'
    with wave.open(str(source), 'wb') as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(16000)
        output.writeframes(np.full(23*16000,1000,dtype=np.int16).tobytes())
    calls = []
    def speech(samples, **kwargs):
        calls.append(len(samples)/16000)
        assert kwargs['no_speech_threshold'] == 0.6
        return {'language':'zh', 'segments':[]}
    result = transcribe_audio(source, 'model', 'zh', speech)
    assert calls == [23, 10, 10, 3]
    assert result['segments'] == [] and result['text'] == ''
    assert result['processed_seconds'] == 23


def test_recovery_error_preserves_original_text_and_records_failed_interval(tmp_path):
    from cliptext.transcribe import transcribe_audio
    source = tmp_path / 'speech.wav'
    with wave.open(str(source), 'wb') as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(16000)
        output.writeframes(np.full(23*16000,1000,dtype=np.int16).tobytes())
    calls = []
    def speech(samples, **kwargs):
        calls.append(len(samples))
        if len(calls) > 1:
            raise RuntimeError('decoder interrupted')
        return {'language':'zh','segments':[{'start':0,'end':2,'text':'已辨識的原句'}]}
    result = transcribe_audio(source, 'model', 'zh', speech)
    assert result['text'] == '已辨識的原句'
    assert result['uncovered_intervals'] == [{'start':2,'end':23}]
    assert result['recovery_failures'] == [{'start':2,'end':23,'error':'RuntimeError'}]
    assert len(calls) == 2


def test_recovery_never_swallows_interrupts(tmp_path):
    import pytest
    from cliptext.transcribe import transcribe_audio
    source = tmp_path / 'speech.wav'
    with wave.open(str(source), 'wb') as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(16000)
        output.writeframes(np.full(23*16000,1000,dtype=np.int16).tobytes())
    calls = []
    def speech(samples, **kwargs):
        calls.append(len(samples))
        if len(calls) > 1:
            raise KeyboardInterrupt()
        return {'language':'zh','segments':[{'start':0,'end':2,'text':'原句'}]}
    with pytest.raises(KeyboardInterrupt):
        transcribe_audio(source, 'model', 'zh', speech)


def test_high_no_speech_probability_never_becomes_a_subtitle(tmp_path):
    from cliptext.transcribe import transcribe_audio
    source = tmp_path / 'tones.wav'
    with wave.open(str(source), 'wb') as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(16000)
        output.writeframes(np.full(23*16000,1000,dtype=np.int16).tobytes())
    def speech(samples, **kwargs):
        return {'language':'zh','segments':[{'start':0,'end':len(samples)/16000,
            'text':'Zither Harp','no_speech_prob':0.847,'avg_logprob':-0.91}]}
    result = transcribe_audio(source, 'model', 'zh', speech)
    assert result['text'] == '' and result['segments'] == []
    assert result['uncovered_intervals'] == [{'start':0,'end':23}]


def test_reports_real_decoder_progress_before_a_short_chunk_finishes(tmp_path):
    import sys
    from cliptext.transcribe import transcribe_audio

    source = tmp_path / 'short.wav'
    with wave.open(str(source), 'wb') as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(16000)
        output.writeframes(np.full(8 * 16000, 1000, dtype=np.int16).tobytes())
    progress = []

    def speech(samples, **kwargs):
        print('\r 25%|██▌       | 200/800 [00:01<00:03, 200frames/s]', file=sys.stderr)
        assert progress == [2.0]
        print('\r100%|██████████| 800/800 [00:04<00:00, 200frames/s]', file=sys.stderr)
        return {'language': 'zh', 'segments': [{'start': 0, 'end': 8, 'text': '短片有聲'}]}

    result = transcribe_audio(source, 'model', 'zh', speech, progress=progress.append)
    assert progress == [2.0, 8.0]
    assert result['text'] == '短片有聲'
