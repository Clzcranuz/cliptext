from cliptext.download import select_sources


def test_separate_tracks_keep_video_and_audio_for_modern_sites():
    formats = [
        {'format_id':'audio','vcodec':'none','acodec':'mp4a.40.2','protocol':'https','ext':'m4a'},
        {'format_id':'video','vcodec':'avc1','acodec':'none','protocol':'https','ext':'mp4','height':720},
    ]
    assert [f['format_id'] for f in select_sources(formats)] == ['video','audio']


def test_combined_file_is_preferred_and_external_protocols_excluded():
    formats = [
        {'format_id':'combined','vcodec':'avc1','acodec':'aac','protocol':'https','ext':'mp4','height':360},
        {'format_id':'unsafe','vcodec':'avc1','acodec':'aac','protocol':'rtsp','ext':'mp4','height':1080},
    ]
    assert [f['format_id'] for f in select_sources(formats)] == ['combined']
