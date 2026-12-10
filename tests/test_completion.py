import importlib
import numpy as np
import pytest


def module():
    assert importlib.util.find_spec('cliptext.complete_audio') is not None, 'Missing bounded VAD-aware repair pipeline'
    return importlib.import_module('cliptext.complete_audio')


def test_repair_keeps_late_speech_with_global_timestamps():
    m=module(); audio=np.ones(60*16000,dtype=np.float32)*0.1
    def speech(samples,**kwargs):
        return {'language':'zh','segments':[{'start':0,'end':len(samples)/16000,'text':'後面的口述','no_speech_prob':0.01,'avg_logprob':-.2}]}
    r=m.decode_speech(audio,[{'start':40.,'end':44.}],speech)
    assert r['segments'][0]['start']>=39 and r['segments'][-1]['end']<=45
    assert r['text']=='後面的口述'
    assert r['processed_seconds']==60 and r['uncovered_intervals']==[]


def test_no_voice_does_not_call_decoder_or_invent_lyrics():
    m=module()
    def speech(*args,**kwargs):raise AssertionError('Nonvoice must not reach ASR')
    r=m.decode_speech(np.ones(23*16000,dtype=np.float32)*.1,[],speech)
    assert r['segments']==[] and r['text']=='' and r['uncovered_intervals']==[]


def test_detected_voice_without_text_stays_unresolved():
    m=module(); calls=[]
    def speech(samples,**kwargs):calls.append(len(samples));return {'segments':[],'language':'zh'}
    r=m.decode_speech(np.ones(20*16000,dtype=np.float32)*.1,[{'start':2.,'end':8.}],speech)
    assert r['text']=='' and r['uncovered_intervals']
    assert len(calls)<=4


def test_high_no_speech_probability_stays_unresolved():
    m=module()
    def speech(samples,**kwargs):return {'segments':[{'start':0,'end':8,'text':'Zither Harp','no_speech_prob':.95}],'language':'zh'}
    r=m.decode_speech(np.ones(10*16000,dtype=np.float32)*.1,[{'start':1.,'end':8.}],speech)
    assert r['text']=='' and r['uncovered_intervals']


def test_invalid_and_nonfinite_intervals_fail_closed():
    m=module()
    with pytest.raises(ValueError):m.decode_speech(np.ones(16000),[{'start':float('nan'),'end':1}],lambda *a,**k: {})


def test_failure_and_interrupt_never_promote_to_complete():
    m=module()
    def fail(*a,**k):raise RuntimeError('bad decode')
    r=m.decode_speech(np.ones(10*16000),[{'start':1.,'end':8.}],fail)
    assert r['recovery_failures'] and r['uncovered_intervals']
    def interrupt(*a,**k):raise KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):m.decode_speech(np.ones(10*16000),[{'start':1.,'end':8.}],interrupt)


def test_short_entire_detected_phrase_is_never_silently_complete():
    m=module();calls=[]
    def speech(samples,**kwargs):
        calls.append(1)
        return {'segments':[{'start':.4,'end':2.4,'text':'較早口述'}]} if len(calls)==1 else {'segments':[]}
    result=m.decode_speech(np.ones(10*16000),[{'start':1.,'end':3.},{'start':5.,'end':5.6}],speech)
    assert any(g['start']<=5 and g['end']>=5.6 for g in result['uncovered_intervals'])


def test_context_recovery_only_adopts_new_words_without_repeating_old_sentence():
    m=module();calls=[]
    def speech(samples,**kwargs):
        calls.append(1)
        if len(calls)==1:return {'segments':[{'start':.4,'end':2.4,'text':'前半句'}]}
        return {'segments':[{'start':0.,'end':3.,'text':'前半句後半句','words':[{'start':0.,'end':1.,'word':'前半句'},{'start':1.,'end':3.,'word':'後半句'}]}]}
    result=m.decode_speech(np.ones(10*16000),[{'start':1.,'end':5.}],speech)
    assert result['text'].count('前半句')==1
    assert result['text'].count('後半句')==1
    assert result['uncovered_intervals']==[]


def test_ambiguous_context_without_word_times_stays_pending_not_duplicated():
    m=module();calls=[]
    def speech(samples,**kwargs):
        calls.append(1)
        return {'segments':[{'start':.4,'end':2.4,'text':'前半句'}]} if len(calls)==1 else {'segments':[{'start':0.,'end':3.,'text':'前半句後半句'}]}
    result=m.decode_speech(np.ones(10*16000),[{'start':1.,'end':5.}],speech)
    assert result['text'].count('前半句')==1 and result['uncovered_intervals']


def test_vad_uncertain_continuous_voice_resets_silence_timer():
    m=module()
    assert hasattr(m,'voice_intervals'),'Missing independently testable VAD hysteresis'
    probabilities=[.9,.1]+[.25]*20+[.1]
    voices=m.voice_intervals(probabilities,len(probabilities)*.032)
    assert voices[0]['end']==pytest.approx(len(probabilities)*.032)


def test_zero_duration_context_word_does_not_discard_valid_new_words():
    m=module();calls=[]
    def speech(samples,**kwargs):
        calls.append(1)
        if len(calls)==1:return {'segments':[{'start':.4,'end':2.4,'text':'前半句'}]}
        return {'segments':[{'start':0.,'end':3.,'text':'前半句，後半句','words':[{'start':0.,'end':1.,'word':'前半句'},{'start':1.,'end':1.,'word':'，'},{'start':1.,'end':3.,'word':'後半句'}]}]}
    result=m.decode_speech(np.ones(10*16000),[{'start':1.,'end':5.}],speech)
    assert result['text'].count('後半句')==1 and result['uncovered_intervals']==[]


def test_only_zero_duration_recovered_words_do_not_cover_gap():
    m=module();calls=[]
    def speech(samples,**kwargs):
        calls.append(1)
        if len(calls)==1:return {'segments':[{'start':.4,'end':2.4,'text':'前半句'}]}
        return {'segments':[{'start':0.,'end':3.,'text':'，','words':[{'start':1.,'end':1.,'word':'，'}]}]}
    result=m.decode_speech(np.ones(10*16000),[{'start':1.,'end':5.}],speech)
    assert result['text']=='前半句' and result['uncovered_intervals']
