import pandas as pd
import pytest

from analytics.config import load_config
from analytics.evidence import Eligibility
from analytics.gates import cell_gate, percentile_ranks, safe_total
from analytics.blue_ocean import weight_sets

CFG = load_config()


def _row(**kw):
    base = dict(buyers=12, sellers=12, invoices=40, value=1000.0, top_n_share_pct=30.0)
    base.update(kw)
    return base


def test_eligible_cell():
    assert cell_gate(_row(), CFG, "current").eligibility == Eligibility.ELIGIBLE


@pytest.mark.parametrize("kw,expected,flag", [
    ({"buyers": 9}, Eligibility.SUPPRESSED, "SMALL_CELL"),
    ({"sellers": 9}, Eligibility.SUPPRESSED, "SMALL_CELL"),
    ({"top_n_share_pct": 90.0}, Eligibility.SUPPRESSED, "DOMINANCE"),
    ({"invoices": 29}, Eligibility.INSUFFICIENT_EVIDENCE, "LOW_VOLUME"),
    ({"value": 0.0}, Eligibility.INSUFFICIENT_EVIDENCE, "NON_POSITIVE_VALUE"),
])
def test_gate_failures(kw, expected, flag):
    g = cell_gate(_row(**kw), CFG, "current")
    assert g.eligibility == expected and flag in g.flags


def test_missing_cell_is_unavailable_not_zero():
    g = cell_gate(None, CFG, "reference")
    assert g.eligibility == Eligibility.INSUFFICIENT_EVIDENCE and "NO_DATA" in g.flags


def test_suppression_reason_does_not_leak_counts():
    g = cell_gate(_row(buyers=3), CFG, "current")
    assert not any(ch.isdigit() for ch in " ".join(g.reasons))


def test_complementary_suppression_withholds_total():
    assert safe_total([10, 20, 30], [False, False, False]) == 60
    assert safe_total([10, None, 30], [False, True, False]) is None


def test_percentile_ranks_average_ties():
    p = percentile_ranks(pd.Series([1.0, 2.0, 2.0, 5.0]))
    assert list(p) == pytest.approx([0.0, 0.5, 0.5, 1.0])


def test_weight_sets_are_normalised():
    for w in weight_sets(CFG["blue_ocean"]["weights"], 0.10).values():
        assert sum(w) == pytest.approx(1.0)
