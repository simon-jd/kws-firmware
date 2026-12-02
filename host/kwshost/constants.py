"""Shared audio, window and score constants for the host tools and the tests.

A name that mirrors a C define says so. host/tests/test_constants.py checks those
against the headers, and checks the copies kept in ml/kws.
"""

from __future__ import annotations

# 16 kHz mono PCM. No C define; KWS_FRAME_SAMPLES is 10 ms at this rate (kws/ring.h).
SAMPLE_RATE = 16000
# KWS_FRAME_SAMPLES in lib/kwscore/include/kws/ring.h.
FRAME_SAMPLES = 160
# KWS_STRIDE_FRAMES in app/src/kws_app.h.
STRIDE_FRAMES = 10
# KWS_WINDOW_FRAMES in app/src/kws_app.h.
WINDOW_FRAMES = 100
# KWS_DEADLINE_US in app/src/kws_app.h: a result later than this after its window's last
# frame is a miss. One stride of frames.
DEADLINE_US = 100_000
# Frames in one second of PCM. No C define.
FRAMES_PER_S = SAMPLE_RATE // FRAME_SAMPLES  # 100
# KWS_FE_COLUMNS in lib/kwscore/include/kws/features.h.
FE_COLUMNS = 49
# KWS_FE_COEFFS in lib/kwscore/include/kws/features.h.
FE_COEFFS = 10
# The 12 s clip loops every 120 windows. No C define.
CLIP_WINDOWS = 120
# INT8 score tolerance against expected_results.csv. No C define.
SCORE_TOL = 3
