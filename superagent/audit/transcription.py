"""Transcription audit events contain only fixed labels, never recordings, names or text."""

STAGES = frozenset({
    'reading', 'decoding', 'model', 'speech', 'upload', 'preparing', 'done', 'cancelled', 'error',
})
CODES = frozenset({
    'invalid_audio', 'too_long', 'too_large', 'no_speech', 'model_load', 'decode', 'failed',
    'network', 'timeout', 'unsupported', 'unavailable', 'busy', 'cancelled',
    'capacity', 'incomplete', 'quality',
})


def record(audit, *, server, stage, code=None, duration_ms=0):
    if stage not in STAGES or (code is not None and code not in CODES):
        raise ValueError('Unknown transcription event')
    output = {'stage': stage}
    if code:
        output['code'] = code
    audit.record(agent='transcription', kind='transcription', skill='audio_server' if server else 'audio_local',
                 status=stage if stage in ('error', 'cancelled') else 'ok',
                 duration_ms=duration_ms, output=output)
