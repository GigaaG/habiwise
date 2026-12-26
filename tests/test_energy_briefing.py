from datetime import UTC, datetime, timedelta

import pytest
from _energy_support import AMS, MORNING, SELECTION, TODAY, quarters, state

from habiwise.energy_briefing import household_block
from habiwise.zonneplan_cache import State


def advice(block: dict[str, object]) -> dict[str, dict[str, object]]:
    items = block["advice"]
    assert isinstance(items, list)
    return {str(item["id"]): item for item in items}


@pytest.mark.parametrize(
    ("cache", "now", "reason"),
    [
        (None, MORNING, "no-cache"),
        (state(*quarters(TODAY), selected=False), MORNING, "not-selected"),
        (State(SELECTION), MORNING, "no-cache"),
        (state(*quarters(TODAY)), MORNING + timedelta(days=1), "no-current-prices"),
        (state(*quarters(TODAY)), MORNING - timedelta(hours=1), "clock-before-cache"),
    ],
)
def test_missing_prices_are_unavailable_with_a_reason(
    cache: State | None, now: datetime, reason: str
) -> None:
    block = household_block(cache, now, AMS)
    assert block["provenance"] == "unavailable"
    assert block["reason"] == reason
    assert "advice" not in block


def test_published_prices_time_the_appliances_without_guessing_tomorrow() -> None:
    block = household_block(state(*quarters(TODAY)), MORNING, AMS)

    assert block["provenance"] == "real"
    assert block["validUntil"] == "2026-12-17T00:00:00+01:00"
    tariffs = block["tariffs"]
    assert isinstance(tariffs, dict)
    assert len(tariffs["today"]["intervals"]) == 96
    assert tariffs["tomorrow"] == {
        "date": "2026-12-17",
        "status": "not-published",
        "expectedFrom": "2026-12-16T13:00:00+01:00",
        "intervals": [],
    }
    items = advice(block)
    dish = items["dishwasher"]
    assert dish["kind"] == "dishwasher-delay"
    assert dish["params"]["startAt"] == "2026-12-16T12:00:00+01:00"  # type: ignore[index]
    assert dish["params"]["beforeDinner"] is True  # type: ignore[index]
    washer = items["washer"]
    assert washer["kind"] == "washer-today"
    assert washer["params"] == {
        "tomorrowStatus": "not-published",
        # The cheap midday window goes to the dishwasher; the washer follows it.
        "startAt": "2026-12-16T14:45:00+01:00",
        "finishAt": "2026-12-16T16:45:00+01:00",
    }


def test_the_dishwasher_still_runs_today_after_the_dinner_deadline() -> None:
    evening = datetime(2026, 12, 16, 17, 0, tzinfo=UTC)
    block = household_block(state(*quarters(TODAY), fetched_at=evening), evening, AMS)
    dish = advice(block)["dishwasher"]
    assert dish["params"]["beforeDinner"] is False  # type: ignore[index]
    assert dish["params"]["startAt"] == "2026-12-16T20:00:00+01:00"  # type: ignore[index]


def test_published_cheaper_prices_tomorrow_can_postpone_the_washing() -> None:
    afternoon = datetime(2026, 12, 16, 13, 30, tzinfo=UTC)
    cheap = quarters(TODAY + timedelta(days=1), lambda _: 0.10)
    block = household_block(
        state(*quarters(TODAY), *cheap, fetched_at=afternoon), afternoon, AMS
    )
    assert block["tariffs"]["tomorrow"]["status"] == "published"  # type: ignore[index]
    washer = advice(block)["washer"]
    assert washer["kind"] == "washer-postpone"
    assert washer["certainty"] == "known"
    # Tomorrow's cheap quarters begin at midnight, but a wash is not started while
    # people sleep: the earliest start is 07:00.
    assert washer["params"]["tomorrowStartAt"] == "2026-12-17T07:00:00+01:00"  # type: ignore[index]
    assert washer["params"]["benefitEur"] >= 0.2  # type: ignore[index]


def test_a_stale_cache_does_not_claim_tomorrow_is_unpublished() -> None:
    afternoon = datetime(2026, 12, 16, 15, 0, tzinfo=UTC)
    block = household_block(state(*quarters(TODAY)), afternoon, AMS)
    assert block["provenance"] == "stale"
    assert block["tariffs"]["tomorrow"]["status"] == "unknown"  # type: ignore[index]
    assert advice(block)["washer"]["params"]["tomorrowStatus"] == "unknown"  # type: ignore[index]


@pytest.mark.parametrize("today_price", [0.0, -0.05])
def test_a_free_or_paid_run_today_is_never_postponed(today_price: float) -> None:
    afternoon = datetime(2026, 12, 16, 13, 30, tzinfo=UTC)
    today = quarters(TODAY, lambda _: today_price)
    paid = quarters(TODAY + timedelta(days=1), lambda _: -0.50)
    block = household_block(state(*today, *paid, fetched_at=afternoon), afternoon, AMS)
    washer = advice(block)["washer"]
    assert washer["kind"] == "washer-today"
    assert washer["params"]["benefitEur"] > 0.2  # type: ignore[index]
    assert advice(block)["dishwasher"]["kind"] == "dishwasher-anytime"
