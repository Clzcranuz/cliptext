import importlib
import pytest


def assess(result,vision='complete'):
    module=importlib.import_module('cliptext.complete_audio')
    assert hasattr(module,'assess_machine_result'),'Missing owner-approved machine completion policy'
    return module.assess_machine_result(result,vision)


def base():
    return {'processed_seconds':20.,'segments':[{'start':1.,'end':9.,'text':'口述'}], 'speech_intervals':[{'start':1.,'end':9.4}], 'uncovered_intervals':[{'start':9.,'end':9.4}], 'recovery_failures':[]}


def test_short_alignment_uncertainties_are_explicit_warnings_not_silently_dropped():
    r=base();a=assess(r)
    assert a['eligible'] is True
    assert a['alignment_warnings']==r['uncovered_intervals']
    assert a['blocking_intervals']==[]


def test_wholly_missing_short_detected_utterance_blocks_completion():
    r=base();r['speech_intervals'].append({'start':12.,'end':12.3});r['uncovered_intervals'].append({'start':12.,'end':12.3})
    a=assess(r);assert a['eligible'] is False
    assert {'start':12.,'end':12.3} in a['blocking_intervals']


def test_eight_second_omission_is_not_reclassified_as_alignment():
    r=base();r['speech_intervals']=[{'start':1.,'end':20.}];r['uncovered_intervals']=[{'start':9.,'end':20.}]
    assert assess(r)['eligible'] is False


def test_decoder_failure_and_failed_vision_cannot_be_promoted():
    r=base();r['recovery_failures']=[{'start':2,'end':3,'error':'RuntimeError'}]
    assert assess(r)['eligible'] is False
    assert assess(base(),'failed')['eligible'] is False


def test_no_detected_voice_is_machine_completed_empty_text_with_scope_warning():
    r=base();r.update(segments=[],speech_intervals=[],uncovered_intervals=[])
    a=assess(r);assert a['eligible'] and a['no_voice_detected']


def test_invalid_timing_fails_closed():
    r=base();r['speech_intervals']=[{'start':1,'end':float('nan')}]
    with pytest.raises(ValueError):assess(r)


def test_nonlexical_confirmation_cannot_hide_other_missing_voice_or_known_words():
    from cliptext.complete_audio import assess_machine_result
    r=base();confirmed={'start':12.,'end':12.3};other={'start':15.,'end':15.4}
    r['speech_intervals'] += [confirmed,other]
    a=assess_machine_result(r,'complete',[confirmed]);assert not a['eligible'] and other in a['blocking_intervals']
    assert a['owner_confirmed_nonlexical']==[confirmed]
    with pytest.raises(ValueError):assess_machine_result(r,'complete',[{'start':1.,'end':9.4}])
    with pytest.raises(ValueError):assess_machine_result(r,'complete',[{'start':12.,'end':12.2}])



def test_owner_confirmed_two_second_breath_does_not_release_another_utterance():
    from cliptext.complete_audio import assess_machine_result
    r=base();confirmed={'start':12.,'end':14.604};other={'start':17.,'end':19.5}
    r['speech_intervals'] += [confirmed,other]
    a=assess_machine_result(r,'complete',[confirmed]);assert not a['eligible'] and other in a['blocking_intervals']
    r['speech_intervals'].remove(other)
    assert assess_machine_result(r,'complete',[confirmed])['eligible']
    assert not assess_machine_result(r,'complete')['eligible']
