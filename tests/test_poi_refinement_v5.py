import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trade_engine"))

from poi_refinement_v5 import choose_fvg, actual_rr, _fvg_touched


def bar(o, h, l, c):
    return {"o": o, "h": h, "l": l, "c": c}


def fvg(side, idx, low, high):
    return {"side": side, "created_index": idx, "low": low, "high": high, "mid": (low + high) / 2}


def test_post_mss_mode_selects_first_new_displacement_fvg():
    candles = [bar(100, 101, 99, 100) for _ in range(20)]
    candidates = [fvg("LONG", 8, 101, 102), fvg("LONG", 12, 103, 104)]
    selected = choose_fvg(candles, candidates, "LONG", 3, 10, "POST_MSS_24", 24)
    assert selected["created_index"] == 12


def test_hybrid_falls_back_to_first_post_mss_if_pre_mss_gap_was_mitigated():
    candles = [bar(100, 101, 99, 100) for _ in range(20)]
    candles[9] = bar(100, 103, 100, 102)  # touch/mitigate the pre-MSS gap
    candidates = [fvg("LONG", 8, 101, 102), fvg("LONG", 12, 103, 104)]
    selected = choose_fvg(candles, candidates, "LONG", 3, 10, "HYBRID_24", 24)
    assert selected["created_index"] == 12


def test_pre_mss_mode_rejects_already_touched_fvg():
    candles = [bar(100, 100.5, 99.5, 100) for _ in range(20)]
    candles[9] = bar(100, 103, 100, 102)
    candidates = [fvg("LONG", 8, 101, 102)]
    assert choose_fvg(candles, candidates, "LONG", 3, 10, "PRE_MSS_LAST_FRESH", 24) is None


def test_short_fvg_touched_geometry():
    assert _fvg_touched(bar(104, 105, 102, 103), fvg("SHORT", 2, 103, 104))


def test_actual_rr_uses_entry_fill_not_signal_close():
    # At a close of 100 the planned RR is 3; if next-open fill is 100.5 it is lower.
    assert actual_rr("LONG", 100.5, 99.5, 103.0) == 2.5
    assert actual_rr("LONG", 100.0, 99.5, 103.0) == 6.0
