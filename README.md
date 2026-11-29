# Weather Headlines (`headlines.aimsir.org`)

Live site: **<https://headlines.aimsir.org>**

An interactive 3D global weather explorer paired with a 6-hourly **World Weather Headlines** broadcast tour that presents the planet's top seven weather stories like an international television news bulletin.

Inspired by Neil Gordon's [Weather Explorer](https://github.com/tehoro/weather-explorer-web), redesigned around a clean, single-screen 3D globe and statistically grounded ERA5 climate context.

## Features

- **Immediate Live 3D Globe:** Opens straight onto a smooth WebGL / Three.js Earth showing live global **ECMWF Open Data** fields at 0.5° resolution with crisp Natural Earth coastlines, country borders, and top-left report timestamps showing when the current bulletin was created and when the next 6-hourly report is due.
- **Five Instant Weather Layers:** Switch seamlessly down the right-hand side between:
  1. **Temperature** (2 m air temperature)
  2. **Temp Anomaly** (departure from the 1991-2020 Copernicus ERA5 seasonal mean for the exact date and UTC hour)
  3. **Winds** (10 m wind speed plus animated 3D flowing streamlines)
  4. **Rainfall** (24-hour accumulated precipitation with radar-wave animation)
  5. **Pressure** (mean sea-level pressure with smooth isobars and labelled `H` / `L` centres)
- **Country & City Search:** Top-left search bar covers every country on Earth plus major cities and regions (with live Open-Meteo geocoding fallback for smaller towns), flying smoothly across the globe and displaying a live multi-variable weather readout.
- **Broadcast World Tour (`Play Headlines`):** Clicking **Play Headlines** at the bottom centre launches a guided tour of **7 global weather highlights** (set by `STORIES_PER_BULLETIN` in `pipeline/config.py`):
  - **Sentence-Synchronised Globe Choreography:** Each story glides continuously along a smooth 3D Catmull-Rom spline across key locations while automatically switching weather variables (`Rainfall`, `Winds`, `Pressure`, `Temperature`, `Temp Anomaly`) and surface callouts in lockstep with each sentence.
  - **Independent `Text On/Off` & `Voice On/Off` Controls:** Defaults to **`📝 Text On`** (on-map presenter script cascading cleanly in the upper-left) and **`🔇 Voice Off`**, paired with pre-generated British female newsreader MP3 narration (`en-GB-SoniaNeural` via `edge-tts`) and a soft transition beat when **`🔊 Voice On`** is enabled.
  - **Dual-Speed Broadcast Banner:** Full-width frosted-glass lower-third banner featuring the main headline, a calm highlighted `STORY` ticker covering duration, **1940-present ERA5 historical rank**, and **climate change warming shift**, plus a slower CNN-style `IN THE NEWS` ticker linking directly to international news articles about that specific event.

## How the 6-Hourly Pipeline Works

Every 6 hours (`01:25`, `07:25`, `13:25`, `19:25` UTC via `.github/workflows/refresh.yml`), Python scripts in `pipeline/` run on GitHub Actions and redeploy `site/` to **<https://headlines.aimsir.org>**:

1. **`pipeline/opendata.py`** fetches only the required byte ranges of the latest 0.25° ECMWF IFS Open Data GRIB2 files (`00z`, `06z`, `12z`, `18z`).
2. **`pipeline/climatology.py`** uses the precomputed ERA5 climatology in `pipeline/data/` for the anomaly layer. For each hotspot it fetches daily ERA5 history from the Open-Meteo archive, but only the 14 days around today's date in each year 1940-2025. That costs one API call per location per year, about 86 instead of about 2,200 for the full record, so every hotspot can be ranked within the free limits; results are cached in `pipeline_cache/era5_points/`. From these it computes the seasonal rank, the previous high and its year, recent persistence, and the long-term warming shift. A forecast only counts as "the highest since 1940" when it beats the previous ERA5 high by a clear margin (0.5 °C, 10% of rainfall, or 7% of gust speed), because forecasts run more extreme than the reanalysis. Rain is ranked on an ~80 km area average to match ERA5's resolution.
3. **`pipeline/scanner.py` & `pipeline/pack_globe.py`** detect global hotspots, trace smooth global isobars and `H`/`L` centres, and pack all 5 global layers into ~200 KB total of lossless WebP textures (`site/data/layers/`).
4. **`pipeline/places.py`** names every hotspot offline from Natural Earth boundaries and towns (`pipeline/data/admin_lookup.npz`, `pipeline/data/places.json.gz`, rebuilt with `python -m pipeline.make_admin_lookup`). Large countries get their state or province, so headlines read "Oklahoma, USA: ..." or "Krasnoyarsk Krai, Russia: ...", while other countries just get "Vietnam: ...".
5. **`pipeline/news_leads.py`** gathers recent news for each hotspot for free: Bing News (article summaries) and Google News, from reputable international outlets and national news sites. It then picks the seven stories, favouring significant weather over land, places in the news, and variety.
6. **`pipeline/news_agent.py`, `pipeline/validator.py` & `pipeline/tts.py`** have Claude write the seven stories from the data and the news, and check every figure. Temperature comparisons must use the forecast high vs the typical high, or the forecast low vs the typical low. Each story must cite its news. Failing stories are sent back to Claude to fix, and the audio is synthesised with `en-GB-SoniaNeural`. Each run logs its token use and estimated cost: typically about $0.12-0.14 for seven stories, plus about $0.03 per web search, which is only used when a story has fewer than 3 articles (at most 4 per run).
   - **No template text in production:** if Claude cannot produce a bulletin that passes the checks, the build fails. GitHub then emails you, nothing is deployed, and the site keeps the last good bulletin.
   - **Settings,** as environment variables or GitHub repository variables:
     - `ANTHROPIC_MODEL`: default `claude-sonnet-5-5`.
     - `WEATHER_WEB_SEARCHES`: the most top-up searches per run (default 4; 0 turns searching off).
     - `WEATHER_WRITER_EFFORT`: `low` (default), `medium` or `high`.
   - For local testing without an API key, `python -m pipeline.build --template` writes template text. Never use it in production.

## Deployment (`headlines.aimsir.org`)

1. **DNS (`aimsir.org` on GoDaddy):**
   Add a `CNAME` record with Host/Name `headlines` pointing to `andrewcparnell.github.io` (TTL: 1 Hour). `site/CNAME` is already included in the repository.
2. **GitHub Pages:**
   In **Settings -> Pages**, set **Build and deployment -> Source** to **GitHub Actions**, enter `headlines.aimsir.org` under **Custom domain**, and tick **Enforce HTTPS** once the DNS check turns green.
3. **Anthropic Secret for 6-Hourly Headlines:**
   In **Settings -> Secrets and variables -> Actions**, add `ANTHROPIC_API_KEY`.

## Running Locally

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/):

```bash
uv sync

# Refresh live ECMWF weather layers + ERA5 rankings + headlines + MP3 audio:
ANTHROPIC_API_KEY=sk-ant-... uv run python -m pipeline.build

# Serve the static 3D globe locally:
python3 -m http.server 8080 --directory site
```

Then open <http://localhost:8080> in your browser.

Run the test suite with:

```bash
uv run pytest -v
```

## Data Sources & Acknowledgements

- **Forecast Data:** © ECMWF, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) from [ECMWF Open Data](https://www.ecmwf.int/en/forecasts/datasets/open-data) (regridded and unit-converted).
- **Climatology & Historical Rankings:** Contains modified Copernicus Climate Change Service information (ERA5, 1940-present, Hersbach et al. 2020) via Google ARCO-ERA5 and [Open-Meteo](https://open-meteo.com/).
- **Official Alerts:** Global Disaster Alert and Coordination System ([GDACS](https://www.gdacs.org/)).
- **Map Outlines & Places:** [Natural Earth](https://www.naturalearthdata.com/) 1:50m (public domain) and [GeoNames](https://www.geonames.org/) (CC BY 4.0).
- **3D Rendering:** [Three.js](https://threejs.org/) (MIT Licence).

> **Disclaimer:** Weather Headlines presents automated model guidance and AI-curated summaries for educational and exploratory use. Always consult your National Meteorological Service for official forecasts and weather warnings.

## Licence

MIT Licence, © 2026 Andrew Parnell.
