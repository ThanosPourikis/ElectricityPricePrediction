"""Every feature by hand, on a normal day, both clock changes and the first 15 minute day."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest
from fake_store import FakeSeries, fake_read, fold, local_hour
from helpers import NO_CONNECTION

from epp import features
from epp.features import GROUPS, PRICE, build_features, feature_columns, training_targets
from epp.ingest import admie, henex, openmeteo
from epp.slots import SLOTS_PER_DAY, intervals
from epp.store.observations import Snapshot
from epp.timegrid import MARKET_TZ, issue_time

CONN = Snapshot(NO_CONNECTION, datetime(2100, 1, 1, tzinfo=UTC))
MTU = date(2025, 10, 1)
NORMAL, SPRING, AUTUMN = date(2025, 6, 11), date(2025, 3, 30), date(2025, 10, 26)
AFTER_SPRING, AFTER_AUTUMN = date(2025, 3, 31), date(2025, 10, 27)
DAYS = [NORMAL, SPRING, AUTUMN, MTU, AFTER_SPRING, AFTER_AUTUMN]
LOAD, RES = admie.LOAD_FORECAST_SERIES, admie.RES_FORECAST_SERIES
ALL_GROUPS = tuple(GROUPS)


def _at(day: date, delta: timedelta) -> datetime:
    """Return the issue time of ``day`` plus ``delta``."""
    return issue_time(day) + delta


def _price_like(base: float) -> FakeSeries:
    """A series of reference days: hourly before 2025-10-01 and 15 minutes after.

    The value is ``base`` + 10 per day after the anchor day + the Brussels hour + 100 on the
    second occurrence of the repeated hour. The file of day R is out at 14:20 Athens on R-1.
    """
    return FakeSeries(
        resolution=lambda r: 15 if r >= MTU else 60,
        value=lambda r, ts, _i: base + 10 * (r - NORMAL).days + local_hour(ts) + 100 * fold(ts),
        published=lambda r: _at(r, timedelta(hours=4, minutes=20)),
    )


def _own(base: float, minutes: Callable[[date], int], lead: timedelta) -> FakeSeries:
    """A series for the day itself: ``base`` + the number of the point in the day."""
    return FakeSeries(
        resolution=minutes,
        value=lambda _r, _ts, i: base + i,
        published=lambda r: _at(r, lead),
    )


def _hourly(_day: date) -> int:
    return 60


def _by_mtu(before: int) -> Callable[[date], int]:
    return lambda day: 15 if day >= MTU else before


def _daily(day: date) -> int:
    start, end = (
        pd.Timestamp(day).tz_localize(MARKET_TZ),
        pd.Timestamp(day + timedelta(days=1)).tz_localize(MARKET_TZ),
    )
    return int((end - start) / pd.Timedelta(minutes=1))


def _sources() -> dict[str, FakeSeries]:
    """Every input series of every group, each with its own base value and publication time."""
    sources = {
        PRICE: _price_like(0.0),
        LOAD: _own(1000.0, _by_mtu(60), timedelta(minutes=-40)),
        RES: _own(300.0, _by_mtu(60), timedelta(minutes=-30)),
    }
    for j, series in enumerate(GROUPS["henex"].series):
        sources[series] = _price_like(1000.0 * (j + 1))
    for j, series in enumerate(GROUPS["requirements"].series):
        sources[series] = _own(5000.0 + 100 * j, _by_mtu(30), timedelta(minutes=-5))
    for j, series in enumerate(GROUPS["availability"].series):
        sources[series] = _own(9000.0 + 100 * j, _daily, timedelta(hours=-2))
    for j, series in enumerate(GROUPS["weather"].series):
        sources[series] = _own(20.0 * j, _hourly, timedelta(hours=-3))
    return sources


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> dict[str, FakeSeries]:
    sources = _sources()
    monkeypatch.setattr(features, "read_known_at_issue", fake_read(sources))
    return sources


def _lag(reference: date, base: float = 0.0) -> np.ndarray:
    """The 96 slots of a price-like reference day, worked out by hand.

    The value of slot s is base + 10 * days from ``NORMAL`` + the hour of the slot. On the spring
    day the slots 8 to 11 (02:00 to 02:45) lie on a line from slot 7 (hour 1) to slot 12 (hour 3),
    and on the autumn day they are the mean of the hour 2 and of its repeat (2 and 102).
    """
    slots = base + 10.0 * (reference - NORMAL).days + np.arange(SLOTS_PER_DAY) // 4
    if reference == SPRING:
        slots[8:12] = base + 10.0 * (reference - NORMAL).days + 1 + 2 * np.arange(1, 5) / 5
    if reference == AUTUMN:
        slots[8:12] = base + 10.0 * (reference - NORMAL).days + 52
    return slots


def _point(day: date, minutes: int) -> np.ndarray:
    """The number of the point of each real quarter-hour of ``day`` in a series of ``minutes``."""
    return np.arange(len(intervals(day))) // (minutes // 15)


def _row(frame: pd.DataFrame, day: date) -> pd.DataFrame:
    return frame[frame["day"] == day].reset_index(drop=True)


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_the_rows_are_the_real_quarter_hours_of_each_day(
    store: dict[str, FakeSeries], day: date
) -> None:
    frame = build_features(CONN, [day], ["base"])
    count = {SPRING: 92, AUTUMN: 100}.get(day, 96)
    assert len(frame) == count
    assert list(frame.columns[:4]) == ["day", "ts_utc", "slot", "available_at"]
    expected = pd.date_range(
        pd.Timestamp(day).tz_localize(MARKET_TZ), periods=count, freq="15min"
    ).tz_convert("UTC")
    assert frame["ts_utc"].tolist() == expected.tolist()
    # The slot is the Brussels wall-clock quarter-hour, so the autumn hour repeats its slots.
    local = frame["ts_utc"].dt.tz_convert(MARKET_TZ)
    assert frame["slot"].tolist() == (local.dt.hour * 4 + local.dt.minute // 15).tolist()


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_the_price_features_by_hand(store: dict[str, FakeSeries], day: date) -> None:
    frame = build_features(CONN, [day], ["base"])
    slot = frame["slot"].to_numpy()
    d1 = _lag(day - timedelta(days=1))
    week = [_lag(day - timedelta(days=back)) for back in range(1, 8)]
    np.testing.assert_allclose(frame["price_d1"], d1[slot])
    np.testing.assert_allclose(frame["price_d2"], week[1][slot])
    np.testing.assert_allclose(frame["price_d7"], week[6][slot])
    np.testing.assert_allclose(frame["price_mean_d1"], d1.mean())
    np.testing.assert_allclose(frame["price_min_d1"], d1.min())
    np.testing.assert_allclose(frame["price_max_d1"], d1.max())
    np.testing.assert_allclose(frame["price_mean_7d"], np.mean(week))


def test_the_price_lags_of_a_normal_day_in_plain_numbers(store: dict[str, FakeSeries]) -> None:
    frame = build_features(CONN, [NORMAL], ["base"])
    noon = frame[frame["slot"] == 48].iloc[0]
    # Hour 12 of D-1, D-2 and D-7, then the statistics of D-1 (hours 0 to 23) and of D-1..D-7.
    assert noon["price_d1"] == -10 + 12
    assert noon["price_d2"] == -20 + 12
    assert noon["price_d7"] == -70 + 12
    assert noon["price_mean_d1"] == -10 + 11.5
    assert (noon["price_min_d1"], noon["price_max_d1"]) == (-10, 13)
    assert noon["price_mean_7d"] == -40 + 11.5


def test_the_day_after_the_spring_change_interpolates_the_missing_hour(
    store: dict[str, FakeSeries],
) -> None:
    frame = build_features(CONN, [AFTER_SPRING], ["base"])
    # D-1 is the 92 quarter-hour day with hours 0, 1, 3, 4...: slots 8 to 11 are 1.4 to 2.6.
    np.testing.assert_allclose(
        frame.loc[frame["slot"].between(8, 11), "price_d1"],
        [-730 + 1.4, -730 + 1.8, -730 + 2.2, -730 + 2.6],
    )


def test_the_day_after_the_autumn_change_averages_the_repeated_hour(
    store: dict[str, FakeSeries],
) -> None:
    frame = build_features(CONN, [AFTER_AUTUMN], ["base"])
    # D-1 is 137 days after the anchor day and has hour 2 twice, with the values 2 and 102.
    assert (frame.loc[frame["slot"].between(8, 11), "price_d1"] == 1370 + 52).all()


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_the_forecasts_of_the_day_are_joined_on_time(
    store: dict[str, FakeSeries], day: date
) -> None:
    frame = build_features(CONN, [day], ["base"])
    point = _point(day, 15 if day >= MTU else 60)
    np.testing.assert_allclose(frame["load_forecast"], 1000.0 + point)
    np.testing.assert_allclose(frame["res_forecast"], 300.0 + point)
    np.testing.assert_allclose(frame["net_load"], 700.0)


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_the_calendar_by_hand(store: dict[str, FakeSeries], day: date) -> None:
    frame = build_features(CONN, [day], ["base"])
    for n in range(7):
        assert (frame[f"weekday_{n}"] == float(day.weekday() == n)).all()
    angle = 2 * np.pi * day.timetuple().tm_yday / 365.25
    np.testing.assert_allclose(frame["doy_sin"], np.sin(angle))
    np.testing.assert_allclose(frame["doy_cos"], np.cos(angle))


def test_the_sine_and_cosine_start_the_year_at_day_one(store: dict[str, FakeSeries]) -> None:
    frame = build_features(CONN, [date(2025, 1, 1)], ["base"])
    assert frame["doy_sin"].iloc[0] == pytest.approx(np.sin(2 * np.pi / 365.25))
    assert frame["doy_cos"].iloc[0] == pytest.approx(np.cos(2 * np.pi / 365.25))


@pytest.mark.parametrize(
    ("day", "flag"),
    [
        (date(2025, 4, 21), 1.0),  # Orthodox Easter Monday
        (date(2025, 8, 15), 1.0),
        (date(2025, 6, 11), 0.0),
        (date(2025, 6, 14), 0.0),  # an ordinary Saturday
    ],
    ids=["easter-monday", "15-august", "normal-day", "saturday"],
)
def test_the_greek_public_holiday_flag(
    store: dict[str, FakeSeries], day: date, flag: float
) -> None:
    assert (build_features(CONN, [day], ["base"])["holiday"] == flag).all()


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_the_weather_is_the_mean_over_the_cities_of_each_variable(
    store: dict[str, FakeSeries], day: date
) -> None:
    frame = build_features(CONN, [day], ["weather"])
    assert list(frame.columns[4:]) == list(openmeteo.VARIABLES)
    point = _point(day, 15) // 4  # hourly points
    ids = GROUPS["weather"].series
    for variable in openmeteo.VARIABLES:
        cities = [ids.index(openmeteo.series_id(city.name, variable)) for city in openmeteo.CITIES]
        np.testing.assert_allclose(frame[variable], np.mean([20.0 * j for j in cities]) + point)


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_the_henex_volumes_are_the_slots_of_the_day_before(
    store: dict[str, FakeSeries], day: date
) -> None:
    frame = build_features(CONN, [day], ["henex"])
    slot = frame["slot"].to_numpy()
    assert list(frame.columns[4:]) == list(GROUPS["henex"].series)
    assert henex.OTHER_SERIES not in frame.columns
    assert henex.STORAGE_SERIES not in frame.columns
    for j, series in enumerate(GROUPS["henex"].series):
        expected = _lag(day - timedelta(days=1), 1000.0 * (j + 1))
        np.testing.assert_allclose(frame[series], expected[slot])


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_the_requirements_are_joined_on_time(store: dict[str, FakeSeries], day: date) -> None:
    frame = build_features(CONN, [day], ["requirements"])
    point = _point(day, 15 if day >= MTU else 30)
    for j, series in enumerate(GROUPS["requirements"].series):
        np.testing.assert_allclose(frame[series], 5000.0 + 100 * j + point)


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_the_availability_is_constant_over_the_day(store: dict[str, FakeSeries], day: date) -> None:
    frame = build_features(CONN, [day], ["availability"])
    for j, series in enumerate(GROUPS["availability"].series):
        assert (frame[series] == 9000.0 + 100 * j).all()


def test_only_the_groups_asked_for_are_built(store: dict[str, FakeSeries]) -> None:
    frame = build_features(CONN, [NORMAL], ["requirements", "base"])
    assert list(frame.columns[4:]) == feature_columns(["base", "requirements"])
    assert set(feature_columns(ALL_GROUPS)) == {c for g in GROUPS.values() for c in g.columns}


def test_several_days_built_together_equal_each_built_alone_across_a_price_revision(
    store: dict[str, FakeSeries],
) -> None:
    days = [NORMAL, NORMAL + timedelta(days=1), NORMAL + timedelta(days=2)]
    # Every price file is revised 2 hours after the issue time of the second day, so the third day
    # reads the revision and the first two read the original.
    revision = replace(
        store[PRICE],
        value=lambda _r, ts, _i: 777.0 + local_hour(ts),
        published=lambda _r: _at(days[1], timedelta(hours=2)),
    )
    store[PRICE] = replace(store[PRICE], revision=revision)
    together = build_features(CONN, days, ["base"])
    alone = pd.concat([build_features(CONN, [day], ["base"]) for day in days], ignore_index=True)
    pd.testing.assert_frame_equal(together, alone)
    second, third = _row(together, days[1]), _row(together, days[2])
    np.testing.assert_allclose(second["price_d1"], _lag(days[0])[second["slot"]])
    np.testing.assert_allclose(third["price_d1"], 777.0 + third["slot"] // 4)


def test_the_available_at_of_a_row_is_the_latest_input_it_used(
    store: dict[str, FakeSeries],
) -> None:
    day = NORMAL
    # The prices of D-1 are out 19 hours 40 minutes before the issue time, the load 40 minutes,
    # the RES forecast 30 minutes, the weather 3 hours, the requirements 5 minutes and the
    # availability 2 hours before it.
    expected = {
        "base": issue_time(day) - timedelta(minutes=30),
        "weather": issue_time(day) - timedelta(hours=3),
        "henex": issue_time(day) - timedelta(hours=19, minutes=40),
        "requirements": issue_time(day) - timedelta(minutes=5),
        "availability": issue_time(day) - timedelta(hours=2),
    }
    for group, moment in expected.items():
        frame = build_features(CONN, [day], [group])
        assert (frame["available_at"] == pd.Timestamp(moment)).all(), group
    everything = build_features(CONN, [day], ALL_GROUPS)
    assert (
        everything["available_at"] == pd.Timestamp(issue_time(day) - timedelta(minutes=5))
    ).all()
    assert (everything["available_at"] <= pd.Timestamp(issue_time(day))).all()


def test_a_missing_input_is_nan_and_nothing_else_changes(store: dict[str, FakeSeries]) -> None:
    complete = build_features(CONN, [NORMAL], ALL_GROUPS)
    price = store[PRICE]
    store[PRICE] = FakeSeries(
        price.resolution,
        lambda r, ts, i: None if r == NORMAL - timedelta(days=3) else price.value(r, ts, i),
        price.published,
    )
    load = store[LOAD]
    store[LOAD] = FakeSeries(
        load.resolution, lambda r, ts, i: None if i == 5 else load.value(r, ts, i), load.published
    )
    missing = build_features(CONN, [NORMAL], ALL_GROUPS)
    assert missing["price_mean_7d"].isna().all()
    assert missing["load_forecast"].isna().sum() == 4  # point 5 is an hour: four quarter-hours
    assert missing["net_load"].isna().sum() == 4
    changed = {"price_mean_7d", "load_forecast", "net_load"}
    same = [c for c in feature_columns(ALL_GROUPS) if c not in changed]
    pd.testing.assert_frame_equal(missing[same], complete[same])


def test_one_missing_city_makes_the_weather_nan(store: dict[str, FakeSeries]) -> None:
    gone = openmeteo.series_id(openmeteo.CITIES[0].name, "cloud_cover")
    del store[gone]
    frame = build_features(CONN, [NORMAL], ["weather"])
    assert frame["cloud_cover"].isna().all()
    assert frame["temperature_2m"].notna().all()


def test_no_data_at_all_gives_nan_and_no_available_at(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(features, "read_known_at_issue", fake_read({}))
    frame = build_features(CONN, [NORMAL], ALL_GROUPS)
    assert len(frame) == 96
    assert frame["available_at"].isna().all()
    other = [
        c for c in feature_columns(ALL_GROUPS) if not c.startswith(("weekday", "doy", "holiday"))
    ]
    assert frame[other].isna().all().all()
    assert frame["doy_sin"].notna().all()


def test_the_target_is_the_price_known_at_the_issue_time_of_the_next_day(
    monkeypatch: pytest.MonkeyPatch, store: dict[str, FakeSeries]
) -> None:
    # The fake publishes prices of R at 14:20 Athens on R-1, so for T the next day's issue time
    # (10:00 on T) sees T and all before, and not T+1.
    days = [NORMAL, AFTER_AUTUMN]
    target = training_targets(CONN, days)
    expected = []
    for day in days:
        stamps = pd.date_range(
            pd.Timestamp(day).tz_localize(MARKET_TZ), periods=96, freq="15min"
        ).tz_convert("UTC")
        expected.append(
            pd.Series(
                [10.0 * (day - NORMAL).days + local_hour(ts) + 100.0 * fold(ts) for ts in stamps],
                index=stamps,
            )
        )
    pd.testing.assert_series_equal(
        target, pd.concat(expected), check_names=False, check_freq=False, check_index_type=False
    )


def test_the_target_keeps_only_the_rows_of_the_day_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    # Everything is published long ago, so the read of T+1 with one day back returns T+1 as well.
    early = FakeSeries(
        _hourly,
        lambda r, _ts, _i: float(r.toordinal()),
        lambda _r: datetime(2000, 1, 1, tzinfo=MARKET_TZ),
    )
    monkeypatch.setattr(features, "read_known_at_issue", fake_read({PRICE: early}))
    target = training_targets(CONN, [NORMAL])
    assert len(target) == 96
    assert (target == float(NORMAL.toordinal())).all()


def _isp_store(file: bool, isp: bool) -> dict[str, FakeSeries]:
    """The load and RES forecast file and the ISP copy (values 5000 + point), as asked."""
    sources: dict[str, FakeSeries] = {}
    if file:
        sources[LOAD] = _own(1000.0, _hourly, timedelta(minutes=-40))
        sources[RES] = _own(300.0, _hourly, timedelta(minutes=-30))
    if isp:
        sources[admie.LOAD_ISP_SERIES] = _own(5000.0, _hourly, timedelta(minutes=-20))
        sources[admie.RES_ISP_SERIES] = _own(4000.0, _hourly, timedelta(minutes=-10))
    return sources


@pytest.mark.parametrize(
    ("file", "isp", "load", "res"),
    [(False, True, 5000.0, 4000.0), (True, True, 1000.0, 300.0), (True, False, 1000.0, 300.0)],
    ids=["isp-only", "both", "file-only"],
)
def test_the_isp_forecast_is_used_only_where_the_forecast_file_is_missing(
    monkeypatch: pytest.MonkeyPatch, file: bool, isp: bool, load: float, res: float
) -> None:
    monkeypatch.setattr(features, "read_known_at_issue", fake_read(_isp_store(file, isp)))
    frame = build_features(CONN, [NORMAL], ["base"])
    np.testing.assert_allclose(frame["load_forecast"], load + _point(NORMAL, 60))
    np.testing.assert_allclose(frame["res_forecast"], res + _point(NORMAL, 60))
    # The latest input used: the ISP rows of a day that has the file do not count.
    expected = timedelta(minutes=-30) if file else timedelta(minutes=-10)
    assert (frame["available_at"] == pd.Timestamp(issue_time(NORMAL) + expected)).all()


def test_a_partial_forecast_file_is_never_mixed_with_the_isp_copy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sources = _isp_store(True, True)
    # The file has the load only up to 11:45, the ISP copy has all of it.
    sources[LOAD] = replace(sources[LOAD], value=lambda _r, _ts, i: 1000.0 + i if i < 12 else None)
    monkeypatch.setattr(features, "read_known_at_issue", fake_read(sources))
    frame = build_features(CONN, [NORMAL], ["base"])
    morning = frame["slot"] < 48
    np.testing.assert_allclose(
        frame.loc[morning, "load_forecast"], 1000.0 + _point(NORMAL, 60)[:48]
    )
    assert frame.loc[~morning, "load_forecast"].isna().all()
    assert frame.loc[~morning, "net_load"].isna().all()
    # The RES forecast file is whole, so it is used whole.
    np.testing.assert_allclose(frame["res_forecast"], 300.0 + _point(NORMAL, 60))


def test_with_neither_forecast_the_features_are_nan_and_a_model_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from epp.backtest.walk_forward import walk_forward  # noqa: PLC0415
    from epp.models.ridge import RidgeSpec  # noqa: PLC0415

    monkeypatch.setattr(features, "read_known_at_issue", fake_read(_isp_store(False, False)))
    frame = build_features(CONN, [NORMAL], ["base"])
    assert frame["load_forecast"].isna().all()
    assert frame["res_forecast"].isna().all()
    assert frame["net_load"].isna().all()
    # A model that needs the day: its forecast is the fallback, and the day is counted.
    history = _walk_frame()
    day = history["day"].max()
    history.loc[history["day"] == day, "load_forecast"] = np.nan
    first = day
    result = walk_forward(
        "ridge", RidgeSpec(("base",), 365), history, first, first + timedelta(days=1)
    )
    assert result.fallback_days == [day]
    assert (result.forecasts["ridge"] == 42.0).all()


def _walk_frame() -> pd.DataFrame:
    """100 generated days of 96 rows with every base feature, a target and a fallback of 42."""
    rng = np.random.default_rng(0)
    first = date(2025, 1, 1)
    rows = [
        (
            first + timedelta(days=n),
            pd.Timestamp(first + timedelta(days=n), tz="UTC") + pd.Timedelta(minutes=15 * s),
            s,
        )
        for n in range(100)
        for s in range(96)
    ]
    frame = pd.DataFrame(rows, columns=["day", "ts_utc", "slot"])
    for column in feature_columns(["base"]):
        frame[column] = rng.normal(0.0, 1.0, len(frame))
    frame["target"] = rng.normal(0.0, 1.0, len(frame))
    frame["fallback"] = 42.0
    return frame


def test_no_feature_group_reads_the_per_unit_availability() -> None:
    read = {series for group in GROUPS.values() for series in group.series}
    assert not read & set(admie.UNIT_SERIES)
    assert feature_columns(["availability"]) == [
        "admie.available_lignite",
        "admie.available_gas",
        "admie.available_hydro",
    ]
    assert not [c for c in feature_columns(list(GROUPS)) if c.startswith("admie.available_unit.")]
