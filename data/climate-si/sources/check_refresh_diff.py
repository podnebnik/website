"""
Classify a daily raw refresh as ROUTINE or UNUSUAL by comparing it with the
previous commit.

``validate_raw.py`` and ``precompute_datasette.py`` only look at the final state of
the raw station CSVs: they answer "is this data well-formed?". They cannot answer
"did this refresh change what a refresh is supposed to change?", because they never
see the previous version. This module does. ``data-refresh.yaml`` uses the verdict to
decide between committing the refresh straight to ``main`` (routine) and opening a
pull request for a human to look at (unusual).

What a routine refresh looks like, measured over the first 126 daily refreshes:

* every station gains the same one new day (occasionally two or three after a
  skipped run), tagged ``era5t``;
* the row that just aged past ``mk_collect.ERA5_PRELIM_DAYS`` flips ``era5t`` →
  ``era5`` with identical values;
* a handful of rows that just left the refresh window are rewritten with different
  trailing float digits (``mk_collect.py`` rewrites the whole file through pandas,
  and its CSV float parser is not round-trip exact) — a change below 1e-9;
* on roughly one day in twelve, Open-Meteo revises values inside the refresh window.
  That is what the window is for, so a revision within ``MAX_REVISION`` is routine.

Nothing has ever deleted a row, touched a row older than the refresh window, or
changed a metadata column. Any of those — or a revision or a new value outside the
limits below — makes the refresh unusual.

Run it (the workflow does, after validation and before committing):

    uv run --project data/climate-si/sources python \
        data/climate-si/sources/check_refresh_diff.py

By default it compares the working-tree CSVs in ``data/climate-si/data/raw/``
(override with RAW_DIR) against ``HEAD``. To replay a historical refresh:

    ... check_refresh_diff.py --base-ref <sha>^ --new-ref <sha> --run-date 2026-12-07

Exit code is 0 for BOTH verdicts — "unusual" is a classification, not a failure. The
verdict is printed, written to ``$GITHUB_OUTPUT`` as ``verdict=routine|unusual``, and
explained in ``--report-file``. An internal error is reported as ``unusual``: a bug
here must degrade to a pull request, never to an unreviewed commit.
"""

from __future__ import annotations

import argparse
import io
import os
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from validate import _load_config
from validate_raw import RAW_COLUMNS

# ── Limits ──────────────────────────────────────────────────────────────────────
# Calibrated against the refresh history (see the module docstring); the replay
# command above re-checks them against any past refresh.

# mk_collect.py re-fetches this many trailing days on every run. It cannot be imported
# (it parses argv and opens a network session at import time), so the value is
# mirrored here. If the two drift apart the failure is safe: rows mk_collect still
# revises would fall outside FROZEN_AFTER_DAYS and every refresh would open a PR.
REFRESH_WINDOW_DAYS = 15

# Rows older than this many days before the run must be byte-identical. The slack
# over REFRESH_WINDOW_DAYS covers the float-digit rewrite of rows that have just left
# the fetch window, and a refresh that follows one or two skipped runs. It covers
# nothing else: mk_collect does not re-fetch a row older than REFRESH_WINDOW_DAYS, so
# between the two limits a row may change in its float digits only.
FROZEN_AFTER_DAYS = REFRESH_WINDOW_DAYS + 3

# A routine refresh appends between 1 and this many days per station.
MAX_NEW_DAYS = 3

# Below this, a changed value is a float-formatting artefact, not a revision.
FLOAT_NOISE = 1e-6

# Largest revision of an existing row (inside the refresh window) that still counts
# as routine, per column, in the column's own unit (°C / mm).
MAX_REVISION = {
    "temperature_max": 1.5,
    "temperature_min": 1.5,
    "temperature_mean": 1.5,
    "precipitation_sum": 15.0,
    "et0_evapotranspiration": 0.5,
}

# New rows are compared with the station's own history for the same time of year:
# every earlier year's values within this many calendar days of the new date.
ENVELOPE_WINDOW_DAYS = 15
# "Earlier year" means at least this much older than the new row. That leaves out the
# new row's own season — the weeks just before it, on either side of New Year — so a
# run of values this classifier admitted cannot widen the range the next one is
# judged by.
ENVELOPE_MIN_AGE_DAYS = 183
# A new temperature may sit this far outside that historical min/max.
TEMP_ENVELOPE_PAD_C = 3.0
# A new ET0 may exceed that historical max by this much.
ET0_ENVELOPE_PAD_MM = 1.0
# Precipitation has no seasonal envelope (it is zero-inflated and bursty): a new
# value is unusual only if it beats the station's all-time daily maximum.

META_COLUMNS = [
    "location", "latitude", "longitude",
    "elevation_station_m", "elevation_era5_m", "elevation_diff_m",
]
TEMP_COLUMNS = ["temperature_max", "temperature_min", "temperature_mean"]
VALUE_COLUMNS = TEMP_COLUMNS + ["precipitation_sum", "et0_evapotranspiration"]

assert set(META_COLUMNS + VALUE_COLUMNS + ["date", "source"]) == set(RAW_COLUMNS)
assert set(MAX_REVISION) == set(VALUE_COLUMNS)


# ── Result ──────────────────────────────────────────────────────────────────────

@dataclass
class RefreshReport:
    """``reasons`` lists everything that makes the refresh unusual (empty = routine).
    ``notes`` describes what a routine refresh changed, for the run summary."""
    reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    new_dates: list[str] = field(default_factory=list)

    @property
    def routine(self) -> bool:
        return not self.reasons

    @property
    def verdict(self) -> str:
        return "routine" if self.routine else "unusual"

    def to_markdown(self) -> str:
        if self.routine:
            head = "**Verdict: routine** — this refresh looks like the recent ones."
            lines = self.notes
        else:
            head = (f"**Verdict: unusual** — {len(self.reasons)} thing(s) differ "
                    "from a routine refresh:")
            lines = self.reasons
        return "\n".join([head, ""] + [f"- {line}" for line in lines]) + "\n"


# ── Per-station comparison ──────────────────────────────────────────────────────

def _to_float(text: str) -> float:
    try:
        return float(text)
    except (TypeError, ValueError):
        return float("nan")


def _season_day(dates: pd.Series) -> pd.Series:
    """Position of each YYYY-MM-DD date in the year, on one common (leap) calendar,
    so a given month and day gets the same number whatever its year. Plain
    day-of-year does not: after February it differs by one between leap and
    non-leap years, which skews distances — worst across New Year."""
    return pd.to_datetime("2000" + dates.str[4:], format="%Y-%m-%d").dt.dayofyear


def _season_distance(season_day: pd.Series, target: int) -> pd.Series:
    """Circular distance in days between each ``_season_day`` and ``target``."""
    d = (season_day - target).abs()
    return np.minimum(d, 366 - d)


def _check_new_rows(name: str, old: pd.DataFrame, added: pd.DataFrame) -> list[str]:
    """New rows must be preliminary, carry the station's metadata, and hold values
    that are plausible for the station and the time of year."""
    reasons: list[str] = []

    not_prelim = added.loc[added["source"] != "era5t", "date"].tolist()
    if not_prelim:
        reasons.append(f"{name}: new row(s) not tagged era5t: {not_prelim}")

    last_meta = old.iloc[-1][META_COLUMNS]
    meta_drift = [c for c in META_COLUMNS if (added[c] != last_meta[c]).any()]
    if meta_drift:
        reasons.append(f"{name}: new row(s) change station metadata {meta_drift}")

    hist = old[VALUE_COLUMNS].apply(pd.to_numeric, errors="coerce")
    hist_season_day = _season_day(old["date"])
    for _, row in added.iterrows():
        day = row["date"]
        target = int(_season_day(pd.Series([day])).iloc[0])
        # ISO dates order as text, so no date arithmetic on the column is needed.
        earlier_years = old["date"] < (
            date.fromisoformat(day) - timedelta(days=ENVELOPE_MIN_AGE_DAYS)).isoformat()
        season = hist[earlier_years & (
            _season_distance(hist_season_day, target) <= ENVELOPE_WINDOW_DAYS)]
        if season.empty:
            reasons.append(f"{name}: no history near {day} to compare the new row with")
            continue

        for col in TEMP_COLUMNS:
            value = _to_float(row[col])
            lo = season[col].min() - TEMP_ENVELOPE_PAD_C
            hi = season[col].max() + TEMP_ENVELOPE_PAD_C
            if not lo <= value <= hi:
                reasons.append(
                    f"{name}: new {col} {value:.1f} °C on {day} is outside the "
                    f"station's range for this time of year "
                    f"[{lo:.1f}, {hi:.1f}] (history ±{TEMP_ENVELOPE_PAD_C:g} °C)")

        precip = _to_float(row["precipitation_sum"])
        precip_max = hist["precipitation_sum"].max()
        if not precip <= precip_max:
            reasons.append(
                f"{name}: new precipitation_sum {precip:.1f} mm on {day} exceeds the "
                f"station's all-time daily maximum ({precip_max:.1f} mm)")

        et0 = _to_float(row["et0_evapotranspiration"])
        et0_max = season["et0_evapotranspiration"].max() + ET0_ENVELOPE_PAD_MM
        if not et0 <= et0_max:
            reasons.append(
                f"{name}: new et0_evapotranspiration {et0:.2f} mm on {day} exceeds "
                f"the station's maximum for this time of year + "
                f"{ET0_ENVELOPE_PAD_MM:g} mm ({et0_max:.2f} mm)")
    return reasons


def _check_existing_rows(name: str, old: pd.DataFrame, new: pd.DataFrame,
                         run_date: date, stats: dict) -> list[str]:
    """Rows present before and after, by age: past FROZEN_AFTER_DAYS nothing may
    change; past the refresh window only float digits may; inside the window a source
    upgrade and a bounded revision are routine too."""
    reasons: list[str] = []
    o = old.set_index("date")
    n = new.set_index("date").loc[o.index.intersection(new["date"])]
    o = o.loc[n.index]

    changed = (o.to_numpy() != n.to_numpy()).any(axis=1)
    if not changed.any():
        return reasons
    changed_dates = o.index[changed]

    cutoff = (run_date - timedelta(days=FROZEN_AFTER_DAYS)).isoformat()
    frozen = [d for d in changed_dates if d < cutoff]
    if frozen:
        reasons.append(
            f"{name}: {len(frozen)} row(s) older than {FROZEN_AFTER_DAYS} days "
            f"changed (oldest {min(frozen)}, newest {max(frozen)})")

    # mk_collect re-fetches from this date on; an older row is only re-serialised.
    window_start = (run_date - timedelta(days=REFRESH_WINDOW_DAYS)).isoformat()
    not_refetched: list[str] = []
    over_limit: list[tuple[float, str, str]] = []
    for day in changed_dates:
        if day < cutoff:
            continue
        refetched = day >= window_start
        before, after = o.loc[day], n.loc[day]

        meta_drift = [c for c in META_COLUMNS if before[c] != after[c]]
        if meta_drift:
            reasons.append(f"{name}: station metadata {meta_drift} changed on {day}")

        substantive = False  # more than float digits moved on this row
        if before["source"] != after["source"]:
            substantive = True
            if not refetched:
                pass  # reported below, with the other not-re-fetched rows
            elif (before["source"], after["source"]) == ("era5t", "era5"):
                stats["relabels"] += 1
            else:
                reasons.append(
                    f"{name}: source went {before['source']!r} → "
                    f"{after['source']!r} on {day}")

        revised = False
        for col in VALUE_COLUMNS:
            if before[col] == after[col]:
                continue
            delta = abs(_to_float(after[col]) - _to_float(before[col]))
            if delta <= FLOAT_NOISE:
                stats["float_rewrites"] += 1
                continue
            substantive = True
            if not refetched:
                continue
            revised = True
            stats["max_revision"][col] = max(stats["max_revision"].get(col, 0.0), delta)
            if not delta <= MAX_REVISION[col]:  # `not <=` also catches NaN
                over_limit.append((delta, col, day))
        stats["revised_rows"] += revised
        if substantive and not refetched:
            not_refetched.append(day)

    if not_refetched:
        reasons.append(
            f"{name}: {len(not_refetched)} row(s) older than the "
            f"{REFRESH_WINDOW_DAYS}-day refresh window changed by more than float "
            f"digits (oldest {min(not_refetched)}, newest {max(not_refetched)})")
    if over_limit:
        delta, col, day = max(over_limit)
        reasons.append(
            f"{name}: {len(over_limit)} revision(s) above the routine limit; "
            f"largest is {col} by {delta:.2f} on {day} "
            f"(limit {MAX_REVISION[col]:g})")
    return reasons


def _classify_station(name: str, old: pd.DataFrame, new: pd.DataFrame,
                      run_date: date, stats: dict) -> tuple[list[str], list[str]]:
    """Returns (reasons, new dates) for one station."""
    if list(old.columns) != list(new.columns):
        return [f"{name}: header changed from {list(old.columns)} "
                f"to {list(new.columns)}"], []
    if old.empty:
        return [f"{name}: no rows before the refresh to compare with"], []
    if old["date"].duplicated().any() or new["date"].duplicated().any():
        return [f"{name}: duplicate date(s) — cannot compare row by row"], []

    reasons: list[str] = []
    old_dates, new_dates = set(old["date"]), set(new["date"])
    old_last = max(old_dates)

    deleted = sorted(old_dates - new_dates)
    if deleted:
        reasons.append(f"{name}: {len(deleted)} existing row(s) deleted "
                       f"(first {deleted[0]}, last {deleted[-1]})")

    added_dates = sorted(new_dates - old_dates)
    try:
        expected = [(date.fromisoformat(old_last) + timedelta(days=i + 1)).isoformat()
                    for i in range(len(added_dates))]
    except ValueError:
        return reasons + [f"{name}: last existing date {old_last!r} is not a date"], []

    if not added_dates:
        reasons.append(f"{name}: no new day appended (last date still {old_last})")
    elif added_dates != expected:
        reasons.append(
            f"{name}: new row(s) {added_dates[0]}..{added_dates[-1]} are not the "
            f"consecutive day(s) after the previous last date {old_last}")
    else:
        if len(added_dates) > MAX_NEW_DAYS:
            reasons.append(
                f"{name}: {len(added_dates)} new days appended "
                f"({added_dates[0]}..{added_dates[-1]}); routine is at most "
                f"{MAX_NEW_DAYS}")
        yesterday = (run_date - timedelta(days=1)).isoformat()
        if added_dates[-1] != yesterday:
            reasons.append(
                f"{name}: newest row is {added_dates[-1]}, expected {yesterday} "
                f"(the day before the run)")
        added = new[new["date"].isin(added_dates)]
        reasons += _check_new_rows(name, old.sort_values("date"), added)

    reasons += _check_existing_rows(name, old, new, run_date, stats)
    return reasons, added_dates


# ── Orchestration ───────────────────────────────────────────────────────────────

def classify_refresh(old: dict[str, pd.DataFrame], new: dict[str, pd.DataFrame],
                     run_date: date, config: dict | None = None) -> RefreshReport:
    """Compare the raw station frames before (``old``) and after (``new``) a refresh
    that ran on ``run_date``. Both map si.yaml station name -> frame with every
    column read as text (``dtype=str``), so unchanged rows compare byte for byte."""
    if config is None:
        config = _load_config()
    stations = [s["name"] for s in config["stations"]]
    report = RefreshReport()
    stats = {"relabels": 0, "float_rewrites": 0, "revised_rows": 0, "max_revision": {}}

    new_dates_by_station: dict[str, list[str]] = {}
    for name in stations:
        if name not in old or name not in new:
            where = "before" if name not in old else "after"
            report.reasons.append(f"{name}: station file missing {where} the refresh")
            continue
        reasons, added = _classify_station(name, old[name], new[name], run_date, stats)
        report.reasons += reasons
        new_dates_by_station[name] = added

    distinct = {tuple(d) for d in new_dates_by_station.values()}
    if len(distinct) > 1:
        report.reasons.append(
            "stations disagree on which day(s) were appended: "
            + "; ".join(f"{list(d) or 'none'} × "
                        f"{sum(tuple(v) == d for v in new_dates_by_station.values())}"
                        for d in sorted(distinct)))
    elif distinct:
        report.new_dates = list(next(iter(distinct)))

    report.notes.append(
        f"{len(new_dates_by_station)} station(s), new day(s): "
        f"{', '.join(report.new_dates) or 'none'}")
    report.notes.append(f"{stats['relabels']} row(s) upgraded era5t → era5")
    report.notes.append(
        f"{stats['float_rewrites']} value(s) rewritten with different float digits "
        f"(change ≤ {FLOAT_NOISE:g})")
    if stats["revised_rows"]:
        largest = ", ".join(f"{col} {delta:.2f}"
                            for col, delta in sorted(stats["max_revision"].items()))
        report.notes.append(
            f"{stats['revised_rows']} row(s) inside the {REFRESH_WINDOW_DAYS}-day "
            f"refresh window revised within the routine limits (largest: {largest})")
    else:
        report.notes.append("no values revised")
    return report


# ── Loading ─────────────────────────────────────────────────────────────────────

def _read_frame(source) -> pd.DataFrame:
    # Text, not numbers: an unchanged row must compare equal byte for byte, and an
    # empty cell must stay an empty string rather than become NaN.
    return pd.read_csv(source, dtype=str, keep_default_na=False)


def _load_from_git(raw_dir: Path, ref: str, stations: list[str]) -> dict[str, pd.DataFrame]:
    """Read each station CSV as committed at ``ref``. A station absent at that ref is
    left out, which classify_refresh reports as a missing file."""
    frames: dict[str, pd.DataFrame] = {}
    for name in stations:
        shown = subprocess.run(
            ["git", "-C", str(raw_dir), "show", f"{ref}:./{name}.csv"],
            capture_output=True, text=True)
        if shown.returncode == 0:
            frames[name] = _read_frame(io.StringIO(shown.stdout))
    return frames


def _load_from_disk(raw_dir: Path, stations: list[str]) -> dict[str, pd.DataFrame]:
    return {name: _read_frame(raw_dir / f"{name}.csv")
            for name in stations if (raw_dir / f"{name}.csv").exists()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-ref", default="HEAD",
                        help="git ref holding the data before the refresh (default HEAD)")
    parser.add_argument("--new-ref", default=None,
                        help="git ref holding the refreshed data (default: the "
                             "working-tree files)")
    parser.add_argument("--run-date", type=date.fromisoformat, default=None,
                        help="date the refresh ran, YYYY-MM-DD (default: today, UTC)")
    parser.add_argument("--report-file", type=Path, default=None,
                        help="write the markdown explanation of the verdict here")
    args = parser.parse_args(argv)

    raw_dir = Path(os.environ.get(
        "RAW_DIR", str(Path(__file__).parent.parent / "data" / "raw")))
    run_date = args.run_date or datetime.now(timezone.utc).date()

    try:
        config = _load_config()
        stations = [s["name"] for s in config["stations"]]
        old = _load_from_git(raw_dir, args.base_ref, stations)
        new = (_load_from_git(raw_dir, args.new_ref, stations) if args.new_ref
               else _load_from_disk(raw_dir, stations))
        report = classify_refresh(old, new, run_date, config)
    except Exception as e:  # noqa: BLE001 — any failure here must mean "ask a human"
        report = RefreshReport(reasons=[
            f"the refresh classifier itself failed ({type(e).__name__}: {e}), so "
            "this refresh could not be confirmed as routine"])

    markdown = report.to_markdown()
    print(f"Refresh of {run_date} vs {args.base_ref}:\n\n{markdown}")
    if args.report_file:
        args.report_file.write_text(markdown, encoding="utf-8")
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"verdict={report.verdict}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
