import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trade_engine"))

from strategy_validation import compounded_account_metrics, select_training_threshold


def test_rr_threshold_selection_uses_train_only_eligibility_gates():
    stats = {
        "1.0": {"trades": 45, "profit_factor": 1.20, "expectancy_r": 0.08},
        "1.25": {"trades": 36, "profit_factor": 1.35, "expectancy_r": 0.14},
        "1.5": {"trades": 32, "profit_factor": 1.25, "expectancy_r": 0.11},
        "2.0": {"trades": 18, "profit_factor": 1.80, "expectancy_r": 0.30},
    }
    selected, reason = select_training_threshold(stats)
    assert selected == 1.25
    assert reason == "TRAIN_EDGE_GATE_PASSED"


def test_rr_threshold_selection_keeps_baseline_without_train_edge():
    stats = {
        "1.0": {"trades": 45, "profit_factor": 0.90, "expectancy_r": -0.10},
        "1.25": {"trades": 24, "profit_factor": 1.20, "expectancy_r": 0.10},
        "1.5": {"trades": 18, "profit_factor": None, "expectancy_r": 0.0},
        "2.0": {"trades": 4, "profit_factor": None, "expectancy_r": 0.0},
    }
    selected, reason = select_training_threshold(stats)
    assert selected == 1.5
    assert reason == "NO_TRAIN_EDGE_OR_INSUFFICIENT_SAMPLE_KEEP_1_5R_BASELINE"


def test_compounded_account_illustration_uses_sequential_net_returns():
    trades = [{"net_return_pct": 10.0}, {"net_return_pct": -5.0}]
    stats = compounded_account_metrics(trades, starting_equity=1000.0)
    assert stats["starting_equity_inr"] == 1000.0
    assert stats["ending_equity_inr"] == 1045.0
    assert stats["net_pnl_inr"] == 45.0
    assert stats["max_drawdown_pct"] == 5.0
