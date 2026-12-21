# Pronoia

**Climate risk monitor for public infrastructure.**

*Pronoia* (πρόνοια) is Greek for foresight. The first module answers a concrete question:
**which schools, hospitals and care homes in Greece sit inside official flood zones?**

Pronoia crosses the Environment Ministry's flood hazard maps (EU Floods Directive) with public
buildings from OpenStreetMap, and shows the result on a map dashboard: how many facilities are exposed,
which ones, how badly, and which municipalities are most affected.

Built for municipal and regional civil-protection teams, climate adaptation planners, journalists and parents.
Flooding is the first hazard; the same pipeline is designed to add wildfire, heat and drought layers.

<img width="1916" height="1086" alt="image" src="https://github.com/user-attachments/assets/8943da27-df83-44ee-a460-f4edd6843df4" />


## What you get

- A headline count of facilities inside mapped flood zones, with a breakdown by risk level
- A map with the 50-, 100- and 1000-year flood zones, past recorded floods, and every facility coloured by risk
- Filters by region, municipality and building type, covering all 14 river basin districts of Greece
- A ranking of municipalities by number of exposed facilities
- Search by name, and a card per building explaining its risk
- CSV export of the current selection (opens correctly in Excel, Greek included)

## Risk levels

| Level | Rule |
|---|---|
| High | inside the 50-year flood zone (about 2% chance of flooding in any year) |
| Medium | inside the 100-year zone (about 1%) |
| Low | inside the 1000-year zone (extreme events) |
| Within 100 m | outside the zones but within 100 m of one |
| Clear | more than 100 m from any mapped zone |

Recorded past floods within 500 m are counted as extra context. The zones model river flooding only;
urban flooding from overwhelmed drains isn't covered, so "clear" doesn't mean "safe".

## Architecture

```
 Ministry flood WFS ──┐                                   ┌──► API (Starlette): stats, search, CSV,
 (zones, past floods, │  ingest job (Python + ogr2ogr)    │      flood-zone vector tiles (ST_AsMVT)
  municipalities)     ├──────────────────────────────► PostGIS                      │
 OpenStreetMap ───────┘  → building_exposure table        │                         ▼
 (Overpass API)                                           └──────────────── Web (nginx + MapLibre)
```

| Service | Role |
|---|---|
| `db` | PostGIS 17. All geometry stored in EPSG:2100 (Greek Grid), so distances are in metres |
| `ingest` | One-off job: downloads one or more river basin districts, computes exposure |
| `api` | JSON API and vector tiles on port 8000 (internal) |
| `web` | Dashboard on http://localhost:8080, proxies `/api` and `/tiles` to the API |

## Run it

Needs Docker (Desktop with WSL integration works) and `make`. `jq` is used by the smoke test.

```bash
cp .env.example .env      # optional: change district, ports
make up                   # start db, api, web
make ingest               # download data for the whole country and compute exposure (can take an hour)
make smoke                # end-to-end check
```

Open http://localhost:8080.

By default the whole country is loaded (`RBDS=all`). For a quick test, set `RBDS=EL06` (Attica) in `.env`.
Ingest is idempotent: rerunning replaces the data. If one district fails to download, the others are still
loaded and the run ends with a warning; run `make ingest` again later to retry.

Other commands: `make logs`, `make psql`, `make down` (keeps data), `make reset` (deletes data), `make test`.

## API

| Endpoint | Description |
|---|---|
| `GET /api/health` | `{"ok": true, "data_loaded": bool}` |
| `GET /api/meta` | last ingest run, regions, municipalities, map bounds |
| `GET /api/summary` | totals by risk level and building type |
| `GET /api/municipalities` | municipalities ranked by facilities in flood zones |
| `GET /api/buildings` | GeoJSON points with risk |
| `GET /api/buildings/{id}` | one building, with nearby past floods |
| `GET /api/search?q=` | name search, accent-insensitive (`λυκειο` finds `Λύκειο`) |
| `GET /api/export.csv` | CSV of the selection |
| `GET /api/historical` | GeoJSON of recorded past floods |
| `GET /tiles/zones/{z}/{x}/{y}.pbf` | flood zones as Mapbox vector tiles (layer `zones`, property `scenario`) |

Filters (on summary, municipalities, buildings, export): `region_id`, `municipality_id`, `kind`
(comma list of `school, kindergarten, higher_education, hospital, clinic, care_home, fire_station`),
`risk` (comma list of `high, medium, low, nearby, none`), `min_risk`.

## Data sources and licences

- Flood hazard zones, historical floods and administrative boundaries: Ministry of Environment and Energy,
  `gis.floods.ypeka.gr` WFS, listed on [data.gov.gr](https://data.gov.gr). CC BY 4.0.
- Schools, hospitals, care homes and fire stations: © OpenStreetMap contributors, ODbL.
- Basemap: OpenFreeMap / OpenMapTiles.

## Project layout

```
ingest/   Python ingest job (pronoia_ingest/), SQL schema + exposure analysis (sql/), tests
api/      Starlette API (app/), tests
web/      static dashboard (public/) + nginx config
scripts/  smoke.sh
```

## Known limitations

- Building locations are points; a large campus partly inside a zone may be classed by its centre point.
- OpenStreetMap coverage of schools and care homes is good in cities, patchier in rural areas.
- Region and municipality name columns are detected automatically from the ministry's layers (the ingest log
  shows the choice). If one is wrong, set `REGION_NAME_COLUMN` or `MUNICIPALITY_NAME_COLUMN` in `.env`.
