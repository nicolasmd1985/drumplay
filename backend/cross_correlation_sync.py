#!/usr/bin/env python3
"""
DrumPlay - Cross-Correlation & Non-Linear Warped Sync Facade
=============================================================
Delegates to the 3-tier `warped_multiband_sync` engine (Songsterr video-points +
HPSS multi-band spectral flux + Viterbi piecewise measure warping) while preserving
backward-compatible `fast_cross_correlation_sync` return signatures for existing callers.
"""

from warped_sync import warped_multiband_sync


def fast_cross_correlation_sync(
    midi_notes,
    audio_path,
    midi_bpm=120.0,
    measures=None,
    video_points=None,
    video_points_match_type=None,
):
    """
    Backward-compatible wrapper returning (synced_notes, match_score_pct, applied_lag_ms, bpm).
    For full warped metadata (measures, drift_compensated_ms, sync_method), call `warped_multiband_sync`.
    """
    result = warped_multiband_sync(
        notes=midi_notes,
        audio_path=audio_path,
        bpm=midi_bpm,
        measures=measures,
        video_points=video_points,
        video_points_match_type=video_points_match_type,
    )
    return (
        result["notes"],
        result["match_score_pct"],
        result["applied_lag_ms"],
        result["bpm"],
    )
