"""Engine formulas checked against hand-computed fixtures."""
import pytest

from analytics.blue_ocean import rank_blue_ocean
from analytics.emerging import detect_emerging
from analytics.evidence import Eligibility, ToolStatus
from analytics.seasonal import detect_seasonal
from analytics.untapped import detect_untapped
from tests.conftest import MONTHS_2023, MONTHS_2024, MONTHS_2025, make_store, monthly_rows, rows


def _one(result, region, category):
    return next(e for e in result.evidence if e.region == region and e.category == category)


# ---------- emerging ----------
def test_emerging_exact_metrics():
    recs = monthly_rows("A", "H", MONTHS_2024, 3, 100) + monthly_rows("A", "H", MONTHS_2025, 4, 150)
    ev = _one(detect_emerging(make_store(recs), ["A"], ["H"]), "A", "H")
    assert ev.eligibility == Eligibility.ELIGIBLE
    assert ev.value("value_growth") == pytest.approx(100.0)        # 7200 / 3600 - 1
    assert ev.value("invoice_growth") == pytest.approx(100 * (48 / 36 - 1))
    assert ev.value("persistence") == 12
    assert ev.candidate and ev.rank == 1


def test_emerging_spike_is_flagged_not_candidate():
    recs = monthly_rows("A", "H", MONTHS_2024, 3, 100) + monthly_rows("A", "H", MONTHS_2025[:-1], 3, 100)
    recs += rows("A", "H", "2025-12", 30, 100, start=500)
    ev = _one(detect_emerging(make_store(recs), ["A"], ["H"]), "A", "H")
    assert ev.value("value_growth") == pytest.approx(75.0)
    assert "ONE_MONTH_SPIKE" in ev.quality_flags and not ev.candidate


def test_emerging_price_only_is_flagged():
    recs = monthly_rows("A", "H", MONTHS_2024, 3, 100) + monthly_rows("A", "H", MONTHS_2025, 3, 160)
    ev = _one(detect_emerging(make_store(recs), ["A"], ["H"]), "A", "H")
    assert ev.value("value_growth") == pytest.approx(60.0)
    assert "PRICE_OR_VALUE_ONLY" in ev.quality_flags and not ev.candidate


def test_emerging_newly_observed_is_not_infinite_growth():
    recs = monthly_rows("A", "H", MONTHS_2025, 4, 100)
    res = detect_emerging(make_store(recs), ["A"], ["H"])
    ev = _one(res, "A", "H")
    assert ev.eligibility == Eligibility.INSUFFICIENT_EVIDENCE and "NEWLY_OBSERVED" in ev.quality_flags
    assert ev.metrics == [] and res.status == ToolStatus.INSUFFICIENT_EVIDENCE


def test_small_cell_suppressed_and_no_metrics_disclosed():
    recs = monthly_rows("A", "H", MONTHS_2024, 3, 100, n_buyers=5) + \
        monthly_rows("A", "H", MONTHS_2025, 4, 100, n_buyers=5)
    ev = _one(detect_emerging(make_store(recs), ["A"], ["H"]), "A", "H")
    assert ev.eligibility == Eligibility.SUPPRESSED and ev.metrics == [] and ev.series == {}


def test_dominance_rule_suppresses():
    recs = []
    for m in MONTHS_2024 + MONTHS_2025:
        recs += rows("A", "H", m, 3, 100, start=int(m[-2:]) * 3 + (0 if m < "2025" else 100), n_sellers=11,
                     seller_prefix="S-A-H1", tag="x")
        recs += rows("A", "H", m, 1, 5000, seller_prefix="S-A-DOM", n_sellers=1, tag="d")
    ev = _one(detect_emerging(make_store(recs), ["A"], ["H"]), "A", "H")
    assert ev.eligibility == Eligibility.SUPPRESSED and "DOMINANCE" in ev.quality_flags


# ---------- untapped ----------
def _untapped_fixture(a_local_sellers=3):
    recs = []
    spec = {"A": (1, 4), "B": (3, 2), "C": (2, 2), "D": (3, 3)}  # (local, external) invoices per month
    for region, (n_loc, n_ext) in spec.items():
        n_loc_sellers = a_local_sellers if region == "A" else 6
        for idx, m in enumerate(MONTHS_2025):
            recs += rows(region, "H", m, n_loc, 100, start=idx * n_loc, n_sellers=n_loc_sellers, tag="L")
            recs += rows(region, "H", m, n_ext, 100, start=idx * n_ext, seller_region="E", tag="X")
    return make_store(recs)


def test_untapped_exact_metrics_and_peer_filter():
    res = detect_untapped(_untapped_fixture(), categories=["H"])
    a = _one(res, "A", "H")
    assert a.value("external_share") == pytest.approx(80.0)
    assert a.value("local_seller_density") == pytest.approx(25.0)
    assert a.value("peer_median_value") == pytest.approx(6000.0)
    assert a.value("peer_median_density") == pytest.approx(50.0)
    assert a.candidate and res.candidates == [a.evidence_id]
    assert not _one(res, "B", "H").candidate
    assert _one(res, "E", "H").eligibility != Eligibility.ELIGIBLE  # no data: unavailable


def test_untapped_component_suppression():
    res = detect_untapped(_untapped_fixture(a_local_sellers=2), categories=["H"])
    a = _one(res, "A", "H")
    assert a.eligibility == Eligibility.SUPPRESSED and "COMPONENT_SUPPRESSED" in a.quality_flags
    # only three peers remain -> peer comparison not allowed
    assert "TOO_FEW_PEERS" in _one(res, "B", "H").quality_flags


# ---------- seasonal ----------
def _seasonal_fixture(holdout_peak=True):
    recs = []
    for months in (MONTHS_2023, MONTHS_2024, MONTHS_2025):
        for idx, m in enumerate(months):
            peak = m.endswith("-06") and (holdout_peak or not m.startswith("2025"))
            recs += rows("A", "H", m, 24 if peak else 12, 100, start=idx * 24)
    return make_store(recs)


def test_seasonal_index_and_holdout_recurrence():
    ev = _one(detect_seasonal(_seasonal_fixture(), ["A"], ["H"]), "A", "H")
    assert ev.value("seasonal_index_Jun") == pytest.approx(2400 / 1300)
    assert ev.extra["peak_months"] == ["Jun"] and ev.candidate
    assert ev.value("holdout_mae_seasonal") < ev.value("holdout_mae_flat")


def test_seasonal_not_recurred_is_not_candidate():
    ev = _one(detect_seasonal(_seasonal_fixture(holdout_peak=False), ["A"], ["H"]), "A", "H")
    assert "NOT_RECURRED_IN_HOLDOUT" in ev.quality_flags and not ev.candidate


# ---------- blue ocean ----------
def test_blue_ocean_score_and_ranking():
    recs = []
    recs += monthly_rows("A", "H", MONTHS_2024, 3, 100, n_buyers=24, n_sellers=10)
    recs += monthly_rows("A", "H", MONTHS_2025, 6, 100, n_buyers=24, n_sellers=10)
    for region, (n_ref, n_cur) in {"B": (4, 4), "C": (3, 4), "D": (3, 3)}.items():
        recs += monthly_rows(region, "H", MONTHS_2024, n_ref, 100)
        recs += monthly_rows(region, "H", MONTHS_2025, n_cur, 100)
    res = rank_blue_ocean(make_store(recs), categories=["H"])
    a, c = _one(res, "A", "H"), _one(res, "C", "H")
    assert a.value("supplier_density") == pytest.approx(100 * 10 / 24)
    assert (a.value("pV"), a.value("pG"), a.value("pD")) == (1.0, 1.0, 0.0)
    assert a.value("score") == pytest.approx(100.0) and a.candidate and a.extra["rank_stable"]
    assert c.value("score") == pytest.approx(100 * (0.35 * 0.5 + 0.40 * 2 / 3 + 0.25 * (1 - 2 / 3)))
    assert not c.candidate
