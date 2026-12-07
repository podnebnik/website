# Ops runbook — "Ali je vroče" (ERA5 climate page)

This is the on-call guide for the interactive climate page at
`code/ali-je-vroce-era5/`. It is written for whoever is responding when a number
on that page looks wrong, not for the people who built it. Everything you need is
here or in the repository; you do not need any other document to act.

## 1. What this page is — and what its numbers are NOT

The page shows temperatures and heat statistics derived from **ERA5-Land
reanalysis** — a modelled, grid-based reconstruction of the weather, not direct
thermometer readings. A value on this page is the reanalysis estimate for a grid
cell, elevation-corrected to a station's real height; it will not match an ARSO
measured observation exactly, and it is not meant to. Before you treat a
discrepancy as a bug, remember that "does not equal the ARSO number" is expected
by design — the bug bar is "does not equal what our own pipeline produced."

## 2. "A number looks wrong" — how to find where it comes from

Every displayed number follows the same chain:

```
Solid component  →  api.ts fetch  →  datasette table  →  precompute step  →  raw CSV / constant
```

The frontend never computes climate numbers. It fetches them from a **datasette**
HTTP API and renders them. The datasette base URL is baked into the bundle at
build time and defaults to `https://stage-data.podnebnik.org`
(`code/ali-je-vroce-era5/api.ts:19`); the tables live under
`https://stage-data.podnebnik.org/climate-si/`. That URL is your primary
diagnostic tool: you can request any table directly in a browser and compare it
with the page.

The datasette tables themselves are **not committed** to the repo. They are built
from the raw per-station CSVs in `data/climate-si/data/raw/<Station>.csv` by
`data/climate-si/sources/precompute_datasette.py` when the datasette Docker image
is built. So a number's true origin is always a raw CSV plus a transformation in
that Python file.

Two worked examples follow. Trace any other number the same way.

### Example A — the today-card headline temperature

The big "today" temperature (e.g. the gauge and heading).

1. **Component.** `code/ali-je-vroce-era5/charts/TodayGauge.tsx:120` renders
   `props.data.today_temp`; the same value also appears in the section heading
   (`AliJeVroceERA5.tsx:123`).
2. **Fetch.** `fetchTodayStatus` in `code/ali-je-vroce-era5/api.ts:361`. For a
   single station it requests (`api.ts:407`):

   ```
   https://stage-data.podnebnik.org/climate-si/daily.json?_shape=array&era5_name__exact=Ljubljana&date__exact=2026-07-28&_col=temperature_max_2m&_size=1
   ```

   For the national view it averages one row per station
   (`api.ts:370`). If the datasette has **no row for that date** (the reanalysis
   lags real time by roughly two weeks), the code falls back to a live Open-Meteo
   **forecast** and flags the value as preliminary (`api.ts:416`). A preliminary
   value is labelled "napoved" on the page and is not reanalysis at all — check
   this first if only the most recent day looks off.
3. **Table.** datasette table `daily`, column `temperature_max_2m`.
4. **Precompute.** `build_daily` in
   `data/climate-si/sources/precompute_datasette.py:249`; the column is set at
   `:258` from `temperature_max_corr`, rounded to 3 decimals.
5. **Constant / raw.** `temperature_max_corr` is computed in `load_all`
   (`precompute_datasette.py:185`) as the raw `temperature_max` plus an elevation
   correction `elevation_diff_m * LAPSE_RATE`, where `LAPSE_RATE = 0.0065`
   (°C per metre, `precompute_datasette.py:68`). Both `temperature_max` and
   `elevation_diff_m` come straight from the station's raw CSV.

### Example B — the tropical-day count

The per-year "tropical / hot day" counts in the tropical chart.

1. **Component.** `code/ali-je-vroce-era5/charts/Era5TropicalChart.tsx:49`,
   mounted in `AliJeVroceERA5.tsx:306`. The default is **days above 30 °C, run
   length 1** (`daysThr` starts at 30, `AliJeVroceERA5.tsx:235`; `streak` at 1,
   `:237`). The sliders let a reader change the threshold (25–35 °C) and run
   length.
2. **Fetch.** `fetchEra5Tropical` in `code/ali-je-vroce-era5/api.ts:592`
   requests (`api.ts:603`):

   ```
   https://stage-data.podnebnik.org/climate-si/tropical.json?_shape=array&era5_name__exact=Ljubljana&kind__exact=days&threshold__exact=30&streak__exact=1&_size=1
   ```

   and reads the per-year array from column `counts_json` (`api.ts:610`).
3. **Table.** datasette table `tropical`, column `counts_json`.
4. **Precompute.** `build_tropical` in `precompute_datasette.py:638`. For each
   year the count is the number of days whose corrected temperature is strictly
   **greater than** the threshold (`vals > threshold`,
   `precompute_datasette.py:660`), summed per year (`:663`). The grid of
   thresholds and the source column live in `TROPICAL_GRID`
   (`precompute_datasette.py:567`); "days" uses the same `temperature_max_corr`
   as Example A.
5. **Constant.** The comparison is deliberately strict `>` (a day exactly at the
   threshold does **not** count; the page labels say "nad"/"preseže", i.e.
   above/exceeds). If someone changes it to `>=`, every boundary-day count moves.
   The input feeding it is the same lapse-corrected raw temperature as Example A.

## 3. Data problem or display problem?

Once you have the trace, decide which half is wrong by querying the datasette
directly (paste the fetch URL from step 2 into a browser):

- **The datasette value is already wrong** → it is a **data / pipeline** problem.
  The bad number is in a raw CSV or in a precompute transformation. Fixing it
  means changing data or Python and rebuilding the datasette image (section 4,
  "bad number").
- **The datasette value is correct but the page shows something else** → it is a
  **display / frontend** problem. The bug is in the Solid component or in
  `api.ts` (wrong query params, wrong averaging, unit/rounding, the preliminary
  fallback firing when it should not). Fixing it means changing TypeScript and
  rebuilding the website image (section 4, "bad code").

This split matters because the two halves ship as **two different Docker images**
that rebuild and deploy independently.

## 4. Rollback

### Rolling back a bad number (data / pipeline)

The datasette tables are generated at image-build time from the raw CSVs, so you
do **not** edit a table. You revert whatever changed the input and let the image
rebuild.

1. Find the commit that introduced the bad data — almost always an append to
   `data/climate-si/data/raw/*.csv`, or a change under
   `data/climate-si/sources/`:

   ```bash
   git log --oneline -- data/climate-si/data/raw/ data/climate-si/sources/
   ```

2. Revert it on a branch and open a PR to `main`:

   ```bash
   git switch -c revert-bad-data
   git revert <bad-commit-sha>
   git push -u origin revert-bad-data
   ```

3. Merging to `main` triggers `.github/workflows/docker-data.yaml` (it watches
   `data/**` and the Python sources). That workflow rebuilds the datasette image:
   a single amd64 job generates the SQLite and **validates every table in memory
   before writing** — a broken pipeline fails the build instead of publishing bad
   tables (`deployment/Dockerfile.datasette:66`; the validation runs before the
   first write in `precompute_datasette.py`). Then a multi-arch image is pushed.
   Budget **roughly 15 minutes** for the datasette image build.

The datasette that serves `stage-data.podnebnik.org` runs from that image. This
repository builds and pushes the image but does **not** contain the manifests
that deploy it — those live in the infrastructure repo / cluster. If the rebuilt
image does not appear to be serving after it has been pushed, that is a
cluster-side rollout, and you need someone with cluster access to roll the
datasette deployment. *(Inference: `deploy/chart/` here references only the
website image; no datasette deployment manifest exists in this repo.)*

### Rolling back a bad code change (display / frontend)

The website is a static image built by `.github/workflows/docker-web.yaml` and
`.github/workflows/build.yaml`.

- **Fastest, if a known-good image tag exists.** Deployment is driven by the
  Helm chart in `deploy/chart/`. **Stage** is bumped automatically to the newest
  build by argocd-image-updater, which writes the tag into
  `deploy/chart/values-stage.yaml`. **Prod is pinned by hand**: promote or roll
  back by editing the tag in `deploy/chart/values-prod.yaml:5` to a tag that
  already proved itself on stage, and open a PR. Reverting prod to the previous
  good build is exactly this one-line edit.

  ```bash
  # deploy/chart/values-prod.yaml
  image:
    tag: main-<good-sha>-<timestamp>   # set to a known-good build
  ```

- **If you must revert the source.** Revert the offending commit on a branch,
  PR to `main`; the merge rebuilds and pushes a new website image (multi-arch;
  budget **roughly 10–15 minutes**), and stage picks it up automatically. Then
  promote that tag to prod as above.

Do not force-push, and never push directly to `main`. The one thing that does
push to `main` is the daily refresh workflow (section 5), and only with a
validated, routine raw-data commit as a plain fast-forward.

## 5. The daily data refresh

A workflow, `.github/workflows/data-refresh.yaml`, runs once a day (scheduled for
01:17 UTC; GitHub usually starts it some hours later). It fetches the newest days
of raw data from Open-Meteo, validates them, and then does one of three things:

- **Routine refresh → commits straight to `main`.** No pull request and no human
  step. The commit is authored by `github-actions[bot]` and titled
  `data: daily raw ERA5-Land refresh (<date>)`. The workflow then starts the
  datasette image build (`docker-data.yaml`) itself, because a commit pushed by
  a workflow does not trigger other workflows on its own.
- **Unusual refresh → opens a pull request** titled
  `Daily raw data refresh (<date>) — needs review`, labelled `data-refresh`.
  Nothing reaches `main` until a person merges it.
- **Invalid data or a broken run → fails**, commits nothing, and raises the alert
  described below.

One exception to the first two: while an earlier refresh PR is still open, a run
does neither and waits for that PR (see "A refresh PR is waiting").

"Routine" is decided by `data/climate-si/sources/check_refresh_diff.py`, which
compares the refreshed files with the previous commit. The full rules and their
limits are at the top of that file. The main things that make a refresh unusual:

- a station did not get exactly the same 1–3 new consecutive days as the others,
  ending yesterday;
- any existing row was deleted, a row older than 18 days changed at all, or a
  row older than 15 days changed by more than its trailing float digits;
- a station's coordinates or elevations changed;
- an existing value inside the 15-day refresh window was revised by more than
  1.5 °C, 15 mm of precipitation, or 0.5 mm of ET0;
- a new value is outside what that station has seen at that time of year (more
  than 3 °C beyond its historical range, or a new all-time daily precipitation
  record).

### A refresh PR is waiting

**While a refresh PR is open, the data stops updating.** Each later daily run
still fetches and validates, but commits nothing and opens no second PR; it
leaves a comment on the open PR and succeeds. This is deliberate. A later run
no longer re-fetches the oldest rows the open PR changes, so letting it commit
would leave those changes stranded in a PR that can no longer be merged. The PR
has to be decided, one way or the other:

- **The data is right → merge it.** The PR body starts with **why** it was not
  committed automatically; the same explanation is on the run's summary page.
  Check those points against the diff. An extreme but real weather day (a new
  rainfall record, for instance) is the most likely cause, and is fine to merge.
  Merging triggers the datasette image build in the usual way.
- **The data is wrong → close it.** The next run fetches the recent days again.
  If the source has been corrected the refresh is committed as routine;
  otherwise you get a fresh PR.

After either, the next daily run resumes on its own. To refresh sooner, run the
"Daily data refresh" workflow by hand from the Actions UI. If the PR waited more
than three days, the catch-up refresh adds more days than a routine one may, so
it arrives as one more PR; merge it and the daily commits continue.

### A bad refresh was committed automatically

Treat it like any other bad data commit: revert it with the procedure in
section 4, "Rolling back a bad number". The next daily run will fetch the same
days again, so if the source data is still wrong, also stop the refresh from
re-committing it until the cause is understood: disable the workflow in the
Actions UI ("Daily data refresh" → "Disable workflow"), and re-enable it
afterwards.

### The refresh-failure alert fired

A GitHub issue titled **"Daily data refresh failed"** (label `refresh-failure`)
comes from the workflow's failure alert. Repeat failures add a comment to the
open issue; close it once the cause is fixed.

- **What the issue means.** A failed run commits nothing and opens no PR, so
  without this alert it would look identical to a quiet day with no new data.
  The issue names the failed step and links the run log. Read the log first.

- **Was anything written to the repository?** The issue body tells you which of
  these applies:
  - **Nothing.** Every failure up to and including validation leaves changes
    only in the throwaway CI runner, which is discarded.
  - **Committed to `main`, image build not started.** The data is in the
    repository but not yet served. Start the build by hand:

    ```bash
    gh workflow run docker-data.yaml --ref main
    ```

  - **A branch was pushed but no PR opened.** A branch named
    `data-refresh/<date>-<runid>` exists on origin with the raw commit. Inspect
    it, and delete it if you do not want it:

    ```bash
    git push origin --delete data-refresh/<date>-<runid>
    ```

- **Was quota spent?** The fetch step calls Open-Meteo and consumes free-tier
  quota. If the run got past the fetch step (i.e. the failure was in validation
  or later), assume the fetch quota for that run was spent. A run that aborted at
  the confirmation guard fetched nothing.

- **How to retry.** Fix the cause, then either wait for the next daily run or
  re-dispatch the workflow from the Actions UI, typing the confirmation string
  it asks for. A fresh differential run is safe — it re-fetches only the missing
  recent days. Do **not** try to force a full re-fetch.

## 6. The number is wrong and nobody knows why

You will sometimes have a clearly wrong number and no quick explanation. Do not
keep a wrong number on a public page while you investigate, and do not invent a
correction you cannot justify.

**Removing a section, or replacing it with an honest caveat, is an acceptable
outcome — not a failure.** There is direct precedent in this project: a sea-level
projection widget was cut from the first public version rather than shipped with a
disclaimer, because its underlying numbers could not be defended. The same
judgement applies here. A page that is silent about something is better than a
page that is confidently wrong about it.

Concretely, each section of the page is a mounted component in
`code/ali-je-vroce-era5/AliJeVroceERA5.tsx`. To pull a suspect section while you
investigate, remove its mount there (or gate it) and ship a website-image rebuild
(section 4, "bad code") — this needs **no data change and no datasette rebuild**.
Removing a section is a frontend-only, fast, and fully reversible action.

## 7. Known limitations to know before you debug

Two things are true of the current state and will save you from chasing
non-bugs:

- **The historical aggregation is still in UTC.** Daily values are aggregated on
  UTC day boundaries, not Europe/Ljubljana local days. A conversion to local
  time is planned but has not been applied to the historical record yet. Small
  day-boundary discrepancies against a locally-aggregated source are expected and
  are **not** the bug you are looking for.

- **The raw data changes every day without a human commit.** The daily refresh
  (section 5) commits routine updates to `main` on its own, and each run also
  revises the last 15 days in place as Open-Meteo replaces preliminary values
  with final ones. A recent number that differs slightly from yesterday's is
  expected. If the newest days are missing, check for an open
  `Daily raw data refresh … — needs review` PR (it pauses the daily commits
  until it is merged or closed) or a `refresh-failure` issue before assuming the
  refresh is broken.

## Appendix — dependency-vulnerability (Dependabot) alerts

As of 2026-07-28 the repository has **0 open** Dependabot alerts (verified with
the command below). A batch of vulnerabilities — including one critical — was
patched earlier and shows as `fixed`.

**Standing procedure for future alerts:**

1. Check the current open count (needs a token with `repo` scope):

   ```bash
   gh api --paginate "/repos/podnebnik/website/dependabot/alerts?state=open&per_page=100" \
     --jq '.[] | {sev: .security_advisory.severity, pkg: .dependency.package.name, ghsa: .security_advisory.ghsa_id}'
   ```

   (The GitHub Security tab shows the same list.)

2. **Do not launch or leave a release out with an unaddressed critical or high.**
   Patch it by bumping the affected dependency, or, for a transitive dependency
   whose version range you do not own, pin it via a `resolutions` entry in
   `package.json` — bumping a direct dependency will not always move a transitive
   one.

3. After merging a fix, **re-run the count above** and confirm it dropped. A fix
   is not done until the alert closes; the alert count going to zero is the proof,
   not the merge.
