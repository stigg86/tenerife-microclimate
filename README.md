# Tenerife microclimates, live

A map of Tenerife's real weather-station readings, so you can see what the weather is doing in another part of the island right now. Pick where you are and the site shows the warmest, sunniest and calmest places compared with you.

## How it works

- `scripts/fetch_stations.py` downloads the latest readings from the Cabildo de Tenerife's **AgroCabildo** network (`https://datos.tenerife.es/api/meteo/latest`, public, no key, about 68 stations, 10-minute data): temperature, humidity, wind speed and direction, rain and solar radiation.
- `.github/workflows/update.yml` runs that script every 15 minutes on GitHub Actions and publishes `index.html` plus a fresh `data/latest.json` to GitHub Pages. No commits are made for each update.
- `index.html` is the whole website: a Leaflet map, map modes (temperature, sunshine, wind, humidity, rain today) and a "where's better than here" ranking. It only reads `data/latest.json`, so visitors never call the Cabildo API directly.

## Setup

1. Repo **Settings → Pages → Build and deployment → Source: GitHub Actions**.
2. **Actions** tab → *Update live weather* → **Run workflow** for the first deploy.
3. Optional, to add AEMET's official stations (Izaña, Los Rodeos, Tenerife Sur and others): get a free key at https://opendata.aemet.es/centrodedescargas/altaUsuario, then add it under **Settings → Secrets and variables → Actions** as `AEMET_API_KEY`.

GitHub turns scheduled workflows off in a public repo after 60 days with no commits. If updates stop, re-enable the workflow in the Actions tab.

## Run locally

```bash
python scripts/fetch_stations.py data/latest.json
python -m http.server 8000   # open http://localhost:8000
```

`data/` is in `.gitignore`. The live data file is generated, not committed.

## Data

Airport reports (Tenerife Norte GCXO, Tenerife Sur GCTS) come from aviationweather.gov and need no key. The AEMET key is stored as the `AEMET_API_KEY` repository secret.


Station data © Cabildo de Tenerife (datos.tenerife.es, CC BY 4.0). AEMET data © AEMET. Map tiles © OpenStreetMap contributors, © CARTO.
