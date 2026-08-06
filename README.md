# lng-carriers-map

Live-ish map of the world's FSRU / FSU fleet (floating storage & regasification
units), tracked via AIS. Internal research tool; positions update roughly every
20 minutes via a scheduled GitHub Action — no servers.

**Map:** https://bairdlangenbrunner.github.io/lng-carriers-map/

## How it works

```
aisstream.io ──ws──> .github/workflows/collect.yml (cron */20)
                        └─ collector/collect.py
                             listens ~4.5 min per 50-MMSI chunk,
                             merges into data/latest.geojson,
                             detects relocations -> data/events.json,
                             commits the data files
GitHub Pages serves index.html + data/  (frontend polls every 60 s)
```

- `data/fleet.json` — the fleet roster (58 active FSRUs/FSUs), curated
  public-knowledge fields exported from the lng-carriers-researcher backend.
- `data/imo_mmsi.csv` — IMO→MMSI map (AIS keys on MMSI; the backend keys on IMO).
- `data/latest.geojson` — newest known position per vessel + metadata
  (committed by the Action; its git history is the position archive).
- `data/state.json` — per-vessel anchor position + anchored/in-transit mode.
- `data/events.json` — relocation events: `departed` (>5 km from anchor) and
  `settled` (stopped somewhere new). FSRUs relocating is the interesting signal —
  it usually means a charter change or a terminal commissioning.

Frontend is a single static `index.html`: MapLibre GL JS + CARTO raster
basemaps, light/dark theme, fleet list + events feed, popup metadata cards.

## Setup

1. Create an API key at [aisstream.io](https://aisstream.io) (GitHub sign-in).
2. Add it as the repo Actions secret `AISSTREAM_API_KEY`.
3. The `collect positions` workflow runs every 20 min (or trigger it manually
   from the Actions tab). Without the secret it skips with a warning.

## Maintenance

- **Fleet changes** (new FSRU delivered, conversion, status change): pull a
  fresh backend in `../lng-carriers-researcher` (`python scripts/pull_backend.py`),
  then here: `python tools/export_fleet.py && python tools/fetch_mmsi.py --only-missing`,
  commit the updated `data/fleet.json` / `data/imo_mmsi.csv`.
- **A vessel goes permanently stale**: it may have reflagged (new MMSI) — re-run
  `python tools/fetch_mmsi.py` for a fresh scrape, or moved outside terrestrial
  AIS coverage.
- **Local test run**: `AISSTREAM_API_KEY=... python collector/collect.py --listen-secs 60`
  then open `index.html` via `python -m http.server`.

## Data notes

- AIS positions are publicly broadcast; feed is aisstream.io's free terrestrial
  network (coastal coverage — fine for moored FSRUs, gaps mid-ocean during
  redeployment transits).
- Fleet metadata is limited to publicly-known fields (name, IMO, type, owner,
  operator, builder, capacity, propulsion, delivery year). Research refs, notes,
  and commercial fields stay in the private backend.
