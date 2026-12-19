# Podnebnik

[![Build website](https://github.com/podnebnik/website/actions/workflows/build.yaml/badge.svg)](https://github.com/podnebnik/website/actions/workflows/build.yaml)
[![Docker: website](https://github.com/podnebnik/website/actions/workflows/docker-web.yaml/badge.svg)](https://github.com/podnebnik/website/actions/workflows/docker-web.yaml)
[![Docker: datasette](https://github.com/podnebnik/website/actions/workflows/docker-data.yaml/badge.svg)](https://github.com/podnebnik/website/actions/workflows/docker-data.yaml)
[![Validate data](https://github.com/podnebnik/website/actions/workflows/validate-data.yaml/badge.svg)](https://repository.frictionlessdata.io/pages/dashboard.html?user=podnebnik&repo=website&flow=validate+data)

This repository is the source code for the [podnebnik.org](https://podnebnik.org) website.

The project is structured as a multi page, statically generated web site that allows authors to create rich narratives by combining data, text and visualizations. By combining data, content and code in one repository it is possible to keep all three components in sync, have a single source of truth, and a complete history of changes.

The project resources are organized in following top level folders:

- `data` folder contains the data in the form of Frictionless Data packages
- `code` folder contains the code for the visualizations
- `pages` folder contains the text content of the website
- `styles` folder contains the CSS stylesheets
- `assets` folder contains the static assets, such as images and fonts
- `deployment` folder contains the deployment definitions such as Dockerfiles

The project is build on top of the following fantastic tools:

- [11ty](https://www.11ty.dev/) static site generator
- [Highcharts](https://www.highcharts.com/) charting library
- [Frictionless Data](https://frictionlessdata.io/) data packaging and validation
- [Datasette](https://datasette.io/) SQLite database viewer
- [Fable](https://fable.io/) F# to JavaScript compiler
- [TypeScript](https://www.typescriptlang.org/) typed JavaScript for enhanced developer experience
- [Tailwind CSS](https://tailwindcss.com/) utility-first CSS framework
- [Solid JS](https://www.solidjs.com/) a reactive JavaScript library

## Development setup

For editing content or data packages, the simplest way to develop is using docker. For this you will only need to have docker and docker-compose installed. Then run:

    docker-compose -f compose.yaml build base
    docker-compose -f compose.yaml build
    docker-compose -f compose.yaml up

The `base` image must be built on its own first. The `website` service is defined as
`FROM podnebnik/base:1.0`, and BuildKit resolves that base image's metadata before it
runs any build in the same invocation — so a single `build` on a clean checkout fails
with `pull access denied ... podnebnik/base:1.0` (it is a local-only image and is not
published to a registry). `depends_on` does not help here: it orders service startup,
not image builds. Once `base` exists locally you only need to rebuild it when
`deployment/Dockerfile.dev.base` changes.

This will build website and datasette in a similar way as in production. The website will appear on http://127.0.0.1:8003/ and datasette will appear on http://127.0.0.1:8001/ If these ports clash with other things you might have running on your system, you can change the ports in compose.yaml to something else.

If you are editing content on website you can just edit the files and the webpage will autorefresh on save.

If you are developing data packages and want to re-import data into datasette, you need to build the datasette image again:

    docker-compose -f compose.yaml build datasette

## Manual development setup

Depending on whether you want to author data, text or visualizations, you will need to install different tools. However, the basic setup is the same for all three.

> NOTE If you are using the [VS Code](https://code.visualstudio.com/) editor, you can use the [Remote Containers](https://code.visualstudio.com/docs/remote/containers) extension and the provided development container to develop in a Docker container. This will ensure that you have all the necessary tools installed and configured automatically. You can find the configuration for the container in the `.devcontainer` folder. In this case you can skip the rest of this section (up to the NOTES) and start developing right away.

To start developing you need to have the following requirements on:

- `node` https://nodejs.org/en/ with `corepack` enabled
- `yarn` https://yarnpkg.com
- `.NET 10.0` https://dotnet.microsoft.com/en-us/download
- `python 3.12` https://www.python.org/
- `uv` https://docs.astral.sh/uv/

Use uv to install and manage the python version(s) on your system. Once you have uv installed, it will automatically use it to install the correct python version packages.

Next, install the JavaScript dependencies:

    yarn install

You can now start the development server:

    yarn run start

and point your browser to:

    http://127.0.0.1:8080/

> NOTE: The projects requirements may change over time. To keep your development environment up to date, run `yarn install` from time to time.
Also, in case of major changes to the JavaScript dependencies, you may need to run `yarn install --force` to force the installation of the new dependencies.

> NOTE: The development server is configured to watch for changes in the `code`, `pages` and `styles` folders. If you make changes to any of these folders, the server will automatically rebuild the site and reload the browser. However, there may be cases where the server does not detect the changes. In that case, you can force the server to rebuild the site by pressing `Ctrl + C` and then run `yarn start` again. In some cases it may help to run `yarn clean` before running `yarn start` again. If you want to emulate production setup locally, export `ELEVENTY_EMULATE_PRODUCTION=1`.

## Agent skills

Reusable instructions for AI coding agents (code review, debugging, docs, etc.) live in `.agents/skills/`. This is the canonical, tool-neutral location: GitHub Copilot and Codex read it directly. Claude Code only discovers skills from `.claude/skills/`, so that path is a committed symlink to `.agents/skills/`.

- Edit skills **only** in `.agents/skills/`.
- No sync step is needed. All three tools see the same files.
- Skills and instructions are prompts. The only real test is using them on a real task. If one misleads an agent, fix its Markdown in the same PR.

### Windows

Git for Windows checks out symlinks as plain text files unless `core.symlinks` is `true`. That setting needs Windows Developer Mode (Settings → Privacy & security → For developers) or an elevated shell. Without it, `.claude/skills` is a small text file and Claude Code finds no project skills. Copilot and Codex are unaffected.

To fix an existing clone:

```sh
git config core.symlinks true
git checkout -- .claude/skills
```

Or clone with `git clone -c core.symlinks=true <url>`.

## Developing data

### Importing data into datasette and running it

To import datapackages into datasette, run:

    uv run invoke create-databases

To then start datasette, run:

    uv run invoke datasette

### Creating new datapackages

A datapackage is a combination of data resources (`.csv` data files) and a datapackage descriptor file (`.yaml`) containing the metadata. Check the existing data packages for an example how to write a descriptor file.

Data files should be in CSV format, as this is what our current system knows how to import into datasette.

After creating CSV files and writing a package description, validate it, to check the metadata matches the data:

    uv run frictionless validate data/package/description.yaml

You can also check [old data repository](https://github.com/podnebnik/data) for more hints.

## Developing content

The content is a collection of HTML and Markdown files in the `pages` folder. The URLs on the web page are derived from the file paths. For example, the file `pages/objave/energetika.md` will be available at `https://podnebnik.org/objave/energetika/`.

Probably the easiest way to start authoring content is to look at the existing pages in the `pages` folder to see how things are organized and copy an existing page as your starting point. This should in most cases be enough to get you started. However, for more details on how to organize and manipulate the content please look at the [11ty documentation](https://https://www.11ty.dev/docs/).

> NOTE: 11ty supports a number of templating languages. However, to keep markup consistent, the recommended templating language in this project is [Liquid JS](https://liquidjs.com/).

## Developing visualizations

### TypeScript Support

This project now includes comprehensive TypeScript support alongside JavaScript. You can:

- **Use TypeScript** for new components and utilities (`.ts`, `.tsx` files)
- **Keep JavaScript** for existing code (`.js`, `.jsx` files continue working)
- **Mix both** - TypeScript and JavaScript files work together seamlessly

**Key Benefits:**

- Enhanced IDE support with autocomplete and error detection
- Type safety for API responses and component props
- Better refactoring support and code documentation
- Gradual adoption - no need to convert everything at once

**Getting Started:**

- **New components**: Use `.tsx` extension for SolidJS components with TypeScript
- **Utilities**: Use `.ts` extension for helper functions and data processing
- **Examples**: Check `code/examples/types-example/` for comprehensive patterns
- **Types**: Import shared types from `code/types/` directory

**Resources:**

- Examples: `code/examples/types-example/`
- Project types: `code/types/`
- Performance analysis: `docs/typescript-performance-analysis.md`

### Creating Visualizations

Technically and for the purpose of this project, a visualization is a JavaScript function that renders the content of the visualization in the provided DOM element. You can in principle use any JavaScript library or language that compiles to JavaScript. However, we recommend using [Fable](https://fable.io/) and/or JavaScript together with [Solid JS](https://www.solidjs.com/) as we have found these to be the most productive and performant for most cases. See `code/examples` for examples of visualizations.

This is an example how to include the visualization in the page (the visualization uses Solid JS):

```HTML
<div class="chart" id="my-chart">
    <script type="module">
        import { render } from 'solid-js/web'
        import Chart from '/code/examples/javascript.highcharts/chart.jsx'
        render(() => Chart({kind: 'line'})), document.getElementById('my-chart')
    </script>
</div>
```

If you want to render your visualization lazily (recommended), you can use the provided `lazy` wrapper which will render the visualization only when the user scrolls the document to that visualization:

```HTML
<div class="chart" id="my-chart">
    <script type="module">
        import Lazy from '/code/lazy.jsx'
        import { render } from 'solid-js/web'
        import Chart from '/code/examples/javascript.highcharts/chart.jsx'
        render(() => Lazy(() => Chart({kind: 'line'})), document.getElementById('my-chart'))
    </script>
</div>
```

Visualizations will usually need to load some data. The two main cases will be:

1. Data is small enough to be loaded at once and embedded directly into the visualization.
2. Data is large and needs to be loaded asynchronously (based on some query) via an API.

For the first case we suggest to load the data directly from the `data` folder. This will also ensure that the data is always available and that the visualization will not break even if the API is down.

> TODO: provide the infrastructure and examples of how to load data from the `data` folder.

For the second case we provide a [Datasette](https://datasette.io/) API that serves all the data in this repository.

> TODO: provide the infrastructure and examples of how to load data from the Datasette API.

## ERA5 Climate Data (Ali je vroče? — ERA5)

The `/ali-je-vroce-era5/` page shows ERA5-Land climate trends for 18 Slovenian stations. It is a browser-side SolidJS island with **no server component of its own**: all history and statistics come from the `climate-si` Datasette described above, and the current-day figure is fetched directly from [Open-Meteo](https://open-meteo.com/) by the browser.

There used to be a Flask sidecar (`scripts/era5/mk_api.py`) serving the same data at `/api/live/*` behind an nginx proxy, with its own SQLite database, PVC and nightly CronJob. It was superseded by the `climate-si` Datasette and received no traffic from the page; it has been removed, and with it the whole `scripts/era5/` tree — its `mk_collect.py` and `si.yaml` were byte-identical copies of the canonical ones in `data/climate-si/sources/`. Recoverable from git history if ever needed.

### Where the ERA5 data comes from

| File | Purpose |
|------|---------|
| `data/climate-si/sources/mk_collect.py` | Fetches ERA5-Land daily CSVs from the Open-Meteo archive API (18 Slovenian stations) |
| `data/climate-si/sources/si.yaml` | Station list (name, coordinates, elevation) |
| `data/climate-si/sources/precompute_datasette.py` | Builds the derived tables (trends, percentiles, tropical days, SPEI, season heatmap) from the collected CSVs |
| `data/climate-si/data/raw/*.csv` | The committed collection, one file per station. Refreshed daily by `.github/workflows/data-refresh.yaml`, which commits a routine update straight to `main` and opens a PR for an unusual one (`check_refresh_diff.py` decides). The derived tables are not committed; they are built into the Datasette image |
| `deployment/Dockerfile.datasette` | Turns those CSVs into the `climate-si` Datasette image (`invoke create-databases`) |

### Running the page locally

```bash
yarn install
yarn start
```

Open http://localhost:8080/ali-je-vroce-era5/.

The page reads `https://stage-data.podnebnik.org` by default. Point it elsewhere — a
locally built Datasette, for instance — with `VITE_DATASETTE_URL`. **If neither is
reachable the page renders empty**, which looks like a build failure but is not.

### Charts

- **Today status** — national temperature percentile vs ERA5 history (1950–present), with last-7-days strip
- **Regression chart** — per-station Theil-Sen trend + Mann-Kendall significance, with projection to 2050
- **Season heatmap** — seasonal anomaly calendar across all stations
- **SPEI heatmap + drought trend** — standardised precipitation-evapotranspiration index, per station and season
- **Tropical days / nights** — annual event counts above a user-chosen threshold, fitted with Negative Binomial GLM
- **Sea level — Koper** — IPCC AR6 rise projections (SSP2-4.5 / SSP5-8.5) with interactive flood-zone overlay for the northern Adriatic

### Static flood data

The sea-level widget requires pre-rendered flood-zone images served from `public/data/flood/` (25 PNGs at 10 cm increments, 10–250 cm) and `public/data/flood-stats.json` (affected area and building counts per level). These files are checked into the repository and are bundled into the website image at build time.
