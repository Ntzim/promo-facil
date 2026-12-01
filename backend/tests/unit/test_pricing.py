from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from app.services.pricing import Observation, assess, is_duplicate_reading, is_fresh

NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)


def obs(price, hours_ago, availability="in_stock"):
    return Observation(D(price) if price is not None else None, availability,
                       NOW - timedelta(hours=hours_ago))


def run(price, previous, list_price=None, availability="in_stock", review_pct=50):
    return assess(price=D(price) if price is not None else None,
                  list_price=D(list_price) if list_price else None,
                  availability=availability, now=NOW, previous=previous, review_pct=review_pct)


def test_first_reading_is_unverified_and_has_no_discount_even_with_list_price():
    a = run("80", [], list_price="100")
    assert a.price_status == "unverified"
    assert a.discount_pct is None


def test_small_change_confirms_price():
    a = run("95", [obs("100", 2)])
    assert a.price_status == "confirmed"
    assert a.change_pct == D("-5.00")


def test_large_change_needs_review_and_blocks_discount():
    a = run("30", [obs("100", 2), obs("100", 30)])
    assert a.price_status == "needs_review"
    assert a.discount_pct is None


def test_needs_review_is_confirmed_by_next_consistent_reading():
    a = run("30", [obs("30", 1), obs("100", 30)])
    assert a.price_status == "confirmed"


def test_observed_median_reference_requires_two_readings_24h_apart():
    # duas leituras com só 2h de diferença: sem referência observada
    a = run("80", [obs("100", 1), obs("100", 3)])
    assert a.reference_source is None and a.discount_pct is None
    # 26h de diferença: mediana observada vale
    b = run("80", [obs("100", 1), obs("100", 27)])
    assert b.reference_source == "observed_median_30d"
    assert b.reference_price == D("100.00")
    assert b.discount_pct == D("20.00")


def test_observed_reference_preferred_over_api_list_price():
    a = run("80", [obs("90", 1), obs("90", 30)], list_price="200")
    assert a.reference_source == "observed_median_30d"
    assert a.discount_pct == D("11.11")


def test_api_list_price_used_when_no_history_reference():
    a = run("80", [obs("82", 1)], list_price="100")
    assert a.reference_source == "api_list_price"
    assert a.discount_pct == D("20.00")


def test_no_discount_when_out_of_stock_or_reference_not_higher_or_below_1pct():
    assert run("80", [obs("82", 1)], list_price="100",
               availability="out_of_stock").discount_pct is None
    assert run("100", [obs("100", 1), obs("90", 30)]).discount_pct is None
    assert run("99.50", [obs("100", 1), obs("100", 30)]).discount_pct is None


def test_old_observations_outside_30_days_are_ignored():
    a = run("80", [obs("100", 24 * 31), obs("100", 24 * 40)])
    assert a.price_status == "unverified"
    assert a.reference_source is None


def test_lowest_price_30d_includes_current():
    assert run("70", [obs("100", 1), obs("75", 50)]).lowest_price_30d == D("70")


def test_missing_price_is_unverified_without_discount():
    a = run(None, [obs("100", 1)], availability="unknown")
    assert a.price_status == "unverified" and a.discount_pct is None


def test_freshness():
    assert is_fresh(NOW - timedelta(minutes=30), NOW, 60)
    assert not is_fresh(NOW - timedelta(minutes=61), NOW, 60)
    assert not is_fresh(None, NOW, 60)


def test_duplicate_reading_detection():
    last = obs("100", 0.05)
    assert is_duplicate_reading(last, D("100"), "in_stock", NOW)
    assert not is_duplicate_reading(last, D("99"), "in_stock", NOW)
    assert not is_duplicate_reading(obs("100", 1), D("100"), "in_stock", NOW)
