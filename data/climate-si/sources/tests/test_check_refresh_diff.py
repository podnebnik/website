"""The refresh classifier decides whether a daily refresh is committed to main with no
human in the loop, so each rule gets a test that goes red if the rule is weakened.

Mirrors test_validate_raw.py: build structurally valid raw frames in code, keyed to
the real si.yaml station list, apply a routine refresh, then mutate one thing per
negative case. Frames hold text (as check_refresh_diff reads them), with dummy but
plausible values — the classifier compares before/after, it does not judge whether
the numbers are correct weather.
"""

from datetime import date, timedelta

import pandas as pd
import pytest

import check_refresh_diff as c
import validate as v

RUN_DATE = date(2024, 3, 10)
YESTERDAY = (RUN_DATE - timedelta(days=1)).isoformat()
# Three years of history, so the new row's time of year has earlier years to be
# compared with.
_START = date(2021, 1, 1)
_PRELIM_DAYS = 7  # mk_collect.ERA5_PRELIM_DAYS: rows this recent are era5t


def _day(days_before_run: int) -> str:
    return (RUN_DATE - timedelta(days=days_before_run)).isoformat()


def _frame(station: dict, last: date) -> pd.DataFrame:
    dates = pd.date_range(_START, last).strftime("%Y-%m-%d")
    n = len(dates)
    prelim_from = (RUN_DATE - timedelta(days=_PRELIM_DAYS)).isoformat()
    return pd.DataFrame({
        "location": station["name"],
        "latitude": str(station["lat"]),
        "longitude": str(station["lon"]),
        "elevation_station_m": str(station["elevation"]),
        "elevation_era5_m": str(float(station["elevation_era5_m"])),
        "elevation_diff_m": str(float(station["elevation_era5_m"] - station["elevation"])),
        "date": dates,
        "temperature_max": ["10.0"] * n,
        "temperature_min": ["0.0"] * n,
        "temperature_mean": ["5.0"] * n,
        "precipitation_sum": ["1.0"] * n,
        "et0_evapotranspiration": ["1.0"] * n,
        "source": ["era5t" if d >= prelim_from else "era5" for d in dates],
    })[c.RAW_COLUMNS]


def _frames(config: dict, last_days_before_run: int) -> dict[str, pd.DataFrame]:
    last = RUN_DATE - timedelta(days=last_days_before_run)
    return {s["name"]: _frame(s, last) for s in config["stations"]}


@pytest.fixture(scope="module")
def config() -> dict:
    return v._load_config()


@pytest.fixture()
def old(config) -> dict[str, pd.DataFrame]:
    """Before the refresh: every station ends two days before the run. Rows that will
    age out of the preliminary window during the refresh are still era5t."""
    frames = _frames(config, last_days_before_run=2)
    for df in frames.values():
        df.loc[df["date"] == _day(_PRELIM_DAYS + 1), "source"] = "era5t"
    return frames


@pytest.fixture()
def new(config) -> dict[str, pd.DataFrame]:
    """After a routine refresh: yesterday appended, the aged-out row now era5."""
    return _frames(config, last_days_before_run=1)


def _one(frames: dict[str, pd.DataFrame]) -> str:
    return next(iter(frames))


def _set(frames: dict[str, pd.DataFrame], day: str, column: str, value: str) -> str:
    """Overwrite one cell of one station; returns that station's name."""
    name = _one(frames)
    df = frames[name]
    assert (df["date"] == day).sum() == 1, day
    df.loc[df["date"] == day, column] = value
    return name


def _classify(old, new, config, run_date=RUN_DATE) -> c.RefreshReport:
    return c.classify_refresh(old, new, run_date, config)


def _expect_unusual(old, new, config, snippet, run_date=RUN_DATE):
    report = _classify(old, new, config, run_date)
    assert not report.routine
    assert report.verdict == "unusual"
    assert any(snippet in r for r in report.reasons), report.reasons


# ── Routine ─────────────────────────────────────────────────────────────────────

def test_routine_refresh(old, new, config):
    report = _classify(old, new, config)
    assert report.routine, report.reasons
    assert report.verdict == "routine"
    assert report.new_dates == [YESTERDAY]
    # One era5t → era5 upgrade per station, and nothing else moved.
    assert f"{len(config['stations'])} row(s) upgraded era5t → era5" in report.notes
    assert "no values revised" in report.notes


def test_catch_up_after_a_skipped_run_is_routine(config, new):
    old = _frames(config, last_days_before_run=3)
    report = _classify(old, new, config)
    assert report.routine, report.reasons
    assert report.new_dates == [_day(2), _day(1)]


def test_float_digit_rewrite_is_routine(old, new, config):
    # A row that just left the fetch window, re-serialised with a different last digit.
    _set(new, _day(c.REFRESH_WINDOW_DAYS + 1), "temperature_max", "10.000000000000002")
    report = _classify(old, new, config)
    assert report.routine, report.reasons
    assert any(n.startswith("1 value(s) rewritten") for n in report.notes), report.notes


def test_revision_within_limit_is_routine(old, new, config):
    _set(new, _day(3), "temperature_min", "0.9")
    _set(new, _day(3), "precipitation_sum", "9.0")
    report = _classify(old, new, config)
    assert report.routine, report.reasons
    assert any("revised within the routine limits" in n for n in report.notes)


# ── Unusual: shape of the refresh ───────────────────────────────────────────────

def test_no_new_day(old, config):
    _expect_unusual(old, {k: df.copy() for k, df in old.items()}, config,
                    "no new day appended")


def test_too_many_new_days(config, new):
    old = _frames(config, last_days_before_run=c.MAX_NEW_DAYS + 2)
    _expect_unusual(old, new, config, "new days appended")


def test_newest_row_is_not_yesterday(old, new, config):
    # The same refresh, classified as if it had run a day later: the data is stale.
    _expect_unusual(old, new, config, "expected", run_date=RUN_DATE + timedelta(days=1))


def test_one_station_not_refreshed(old, new, config):
    name = _one(new)
    new[name] = old[name].copy()
    _expect_unusual(old, new, config, "stations disagree")
    _expect_unusual(old, new, config, f"{name}: no new day appended")


def test_new_rows_not_consecutive(old, new, config):
    name = _one(new)
    df = new[name]
    new[name] = df[df["date"] != YESTERDAY].assign(
        date=lambda d: d["date"].where(d["date"] != _day(2), "2030-01-01"))
    _expect_unusual(old, new, config, "not the consecutive day(s)")


def test_deleted_row(old, new, config):
    name = _one(new)
    new[name] = new[name][new[name]["date"] != "2022-06-01"].reset_index(drop=True)
    _expect_unusual(old, new, config, "existing row(s) deleted")


def test_station_file_missing(old, new, config):
    del new[_one(new)]
    _expect_unusual(old, new, config, "station file missing after")


def test_header_changed(old, new, config):
    name = _one(new)
    new[name] = new[name].rename(columns={"source": "provenance"})
    _expect_unusual(old, new, config, "header changed")


# ── Unusual: existing rows ──────────────────────────────────────────────────────

def test_history_outside_window_changed(old, new, config):
    # Even a float-digit rewrite is unusual once the row is past the refresh window.
    _set(new, _day(c.FROZEN_AFTER_DAYS + 1), "temperature_max", "10.000000000000002")
    _expect_unusual(old, new, config, f"older than {c.FROZEN_AFTER_DAYS} days changed")


def test_revision_outside_refresh_window(old, new, config):
    # Within FROZEN_AFTER_DAYS, but mk_collect no longer re-fetches this row: its
    # float digits may move (test_float_digit_rewrite_is_routine), its value may not —
    # even by an amount that would be a routine revision inside the window.
    _set(new, _day(c.REFRESH_WINDOW_DAYS + 1), "temperature_max", "10.5")
    _expect_unusual(old, new, config,
                    f"older than the {c.REFRESH_WINDOW_DAYS}-day refresh window changed")


def test_source_upgrade_outside_refresh_window(old, new, config):
    _set(old, _day(c.REFRESH_WINDOW_DAYS + 1), "source", "era5t")
    _expect_unusual(old, new, config,
                    f"older than the {c.REFRESH_WINDOW_DAYS}-day refresh window changed")


def test_metadata_changed(old, new, config):
    _set(new, _day(3), "elevation_era5_m", "9999.0")
    _expect_unusual(old, new, config, "station metadata ['elevation_era5_m'] changed")


def test_source_downgraded(old, new, config):
    _set(new, _day(10), "source", "era5t")
    _expect_unusual(old, new, config, "source went 'era5' → 'era5t'")


@pytest.mark.parametrize("column", c.VALUE_COLUMNS)
def test_revision_above_limit(old, new, config, column):
    revised = float(new[_one(new)][column].iloc[0]) + c.MAX_REVISION[column] + 0.1
    _set(new, _day(3), column, str(revised))
    _expect_unusual(old, new, config, "revision(s) above the routine limit")


def test_revision_to_a_non_number(old, new, config):
    _set(new, _day(3), "temperature_mean", "")
    _expect_unusual(old, new, config, "revision(s) above the routine limit")


# ── Unusual: the new rows themselves ────────────────────────────────────────────

def test_new_row_not_preliminary(old, new, config):
    _set(new, YESTERDAY, "source", "era5")
    _expect_unusual(old, new, config, "not tagged era5t")


def test_new_row_changes_metadata(old, new, config):
    _set(new, YESTERDAY, "latitude", "46.9999")
    _expect_unusual(old, new, config, "new row(s) change station metadata")


@pytest.mark.parametrize("column,value", [
    ("temperature_max", 10.0 + c.TEMP_ENVELOPE_PAD_C + 0.5),
    ("temperature_min", 0.0 - c.TEMP_ENVELOPE_PAD_C - 0.5),
])
def test_new_temperature_outside_seasonal_range(old, new, config, column, value):
    _set(new, YESTERDAY, column, str(value))
    _expect_unusual(old, new, config, "outside the station's range for this time of year")


def test_recent_days_do_not_widen_the_seasonal_range(old, new, config):
    # The last days already on file ran 4 °C above anything earlier years saw. They
    # are this season, not history: the new row is still judged against 10 + pad.
    for days_ago in range(2, 11):
        _set(old, _day(days_ago), "temperature_max", "14.0")
        _set(new, _day(days_ago), "temperature_max", "14.0")
    _set(new, YESTERDAY, "temperature_max", str(14.0 + c.TEMP_ENVELOPE_PAD_C - 1))
    _expect_unusual(old, new, config, "outside the station's range for this time of year")


def test_season_distance_uses_one_calendar_across_new_year():
    # 17 December is 15 days before 1 January in every year; plain day-of-year puts
    # it 16 away in a non-leap year and would drop it from a ±15-day window.
    target = int(c._season_day(pd.Series(["2025-01-01"])).iloc[0])
    history = pd.Series(["2023-12-17", "2024-12-17", "2023-12-16", "2024-01-16",
                         "2023-01-17", "2024-01-01"])
    distance = c._season_distance(c._season_day(history), target)
    assert distance.tolist() == [15, 15, 16, 15, 16, 0]


def test_new_precipitation_record(old, new, config):
    _set(new, YESTERDAY, "precipitation_sum", "1.5")
    _expect_unusual(old, new, config, "exceeds the station's all-time daily maximum")


def test_new_et0_outside_seasonal_range(old, new, config):
    _set(new, YESTERDAY, "et0_evapotranspiration", str(1.0 + c.ET0_ENVELOPE_PAD_MM + 0.5))
    _expect_unusual(old, new, config, "exceeds the station's maximum for this time of year")


def test_new_value_missing(old, new, config):
    _set(new, YESTERDAY, "temperature_max", "")
    _expect_unusual(old, new, config, "outside the station's range")


# ── CLI: a verdict is always written, and failure never means "routine" ─────────

def _run_main(tmp_path, monkeypatch) -> str:
    output = tmp_path / "github_output"
    report = tmp_path / "report.md"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("RAW_DIR", str(tmp_path))
    assert c.main(["--run-date", RUN_DATE.isoformat(),
                   "--report-file", str(report)]) == 0
    assert "Verdict: " in report.read_text(encoding="utf-8")
    return output.read_text(encoding="utf-8")


def test_cli_writes_routine_verdict(tmp_path, monkeypatch, old, new):
    monkeypatch.setattr(c, "_load_from_git", lambda *a: old)
    monkeypatch.setattr(c, "_load_from_disk", lambda *a: new)
    assert _run_main(tmp_path, monkeypatch) == "verdict=routine\n"


def test_cli_without_a_baseline_is_unusual(tmp_path, monkeypatch):
    # RAW_DIR is not a git checkout and holds no CSVs: nothing can be compared.
    assert _run_main(tmp_path, monkeypatch) == "verdict=unusual\n"


def test_cli_classifier_crash_is_unusual(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(c, "classify_refresh", boom)
    assert _run_main(tmp_path, monkeypatch) == "verdict=unusual\n"
