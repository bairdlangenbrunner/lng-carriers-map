#!/usr/bin/env python3
"""Collect FSRU/FSU positions from aisstream.io and update the data files.

Designed to run as a short-lived scheduled job (GitHub Actions), not a
daemon: it opens one WebSocket, subscribes to the fleet's MMSIs in chunks of
<=50 (aisstream's per-subscription filter cap), listens long enough to catch
two Class-A moored transmit cycles (~3 min each), then merges what it heard
into data/latest.geojson, updates per-vessel anchor state in data/state.json,
and appends relocation events to data/events.json.

Vessels not heard this run keep their previous position; the frontend shows
staleness from last_seen.

Env: AISSTREAM_API_KEY (required)
Usage: python collector/collect.py [--listen-secs 270]
"""

import argparse
import asyncio
import csv
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import websockets

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA = REPO_ROOT / "data"
STREAM_URL = "wss://stream.aisstream.io/v0/stream"

MMSI_CHUNK = 50          # aisstream FiltersShipMMSI cap per subscription
DEPART_KM = 5.0          # distance from anchor that counts as a relocation
SETTLE_KM = 1.0          # run-over-run drift below this + low SOG = settled
SETTLE_SOG = 0.5         # knots
UNDERWAY_SOG = 3.0       # first-seen above this = in transit, not anchored


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def load_json(path: Path, default):
    if path.exists():
        return json.loads(path.read_text())
    return default


def load_fleet():
    fleet = json.loads((DATA / "fleet.json").read_text())
    by_imo = {v["imo"]: v for v in fleet}
    mmsi_to_imo = {}
    with open(DATA / "imo_mmsi.csv", newline="") as f:
        for row in csv.DictReader(f):
            if row["mmsi"] and int(row["imo"]) in by_imo:
                mmsi_to_imo[int(row["mmsi"])] = int(row["imo"])
    return by_imo, mmsi_to_imo


async def listen_chunk(ws, api_key, mmsis, seconds, heard):
    """(Re)subscribe this connection to one MMSI chunk and collect reports."""
    sub = {
        "APIKey": api_key,
        "BoundingBoxes": [[[-90, -180], [90, 180]]],
        "FiltersShipMMSI": [str(m) for m in mmsis],
        "FilterMessageTypes": ["PositionReport"],
    }
    await ws.send(json.dumps(sub))
    loop = asyncio.get_event_loop()
    deadline = loop.time() + seconds
    while (remaining := deadline - loop.time()) > 0:
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
        except asyncio.TimeoutError:
            break
        msg = json.loads(raw)
        if msg.get("MessageType") != "PositionReport":
            continue
        body = msg["Message"]["PositionReport"]
        mmsi = body["UserID"]
        heard[mmsi] = {
            "lat": body["Latitude"],
            "lon": body["Longitude"],
            "sog": body.get("Sog"),
            "cog": body.get("Cog"),
            "heading": body.get("TrueHeading"),
            "nav_status": body.get("NavigationalStatus"),
            "last_seen": now_iso(),
        }


async def collect(api_key, mmsis, listen_secs):
    heard = {}
    chunks = [mmsis[i:i + MMSI_CHUNK] for i in range(0, len(mmsis), MMSI_CHUNK)]
    for chunk in chunks:
        # fresh connection per chunk: simpler than in-place resubscribe and
        # immune to aisstream dropping idle/re-subscribed sockets
        for attempt in range(3):
            try:
                async with websockets.connect(STREAM_URL) as ws:
                    await listen_chunk(ws, api_key, chunk, listen_secs, heard)
                break
            except Exception as e:  # noqa: BLE001
                print(f"chunk connection failed (attempt {attempt + 1}): {e}", file=sys.stderr)
                await asyncio.sleep(5)
    return heard


def update_state(by_imo, mmsi_to_imo, heard, state, events):
    for mmsi, pos in heard.items():
        imo = mmsi_to_imo[mmsi]
        name = by_imo[imo]["name"]
        key = str(imo)
        st = state.get(key)
        sog = pos["sog"] or 0.0
        if st is None:
            mode = "in_transit" if sog > UNDERWAY_SOG else "anchored"
            state[key] = {
                "anchor": [pos["lat"], pos["lon"]] if mode == "anchored" else None,
                "anchor_since": now_iso() if mode == "anchored" else None,
                "mode": mode,
                "last": [pos["lat"], pos["lon"]],
            }
            continue
        if st["mode"] == "anchored":
            dist = haversine_km(pos["lat"], pos["lon"], *st["anchor"])
            if dist > DEPART_KM:
                events.append({
                    "ts": now_iso(), "type": "departed", "imo": imo, "name": name,
                    "lat": pos["lat"], "lon": pos["lon"],
                    "km_from_anchor": round(dist, 1),
                    "anchor": st["anchor"], "anchor_since": st["anchor_since"],
                })
                st["mode"] = "in_transit"
                st["anchor"] = None
                st["anchor_since"] = None
        else:  # in_transit
            drift = haversine_km(pos["lat"], pos["lon"], *st["last"])
            if sog < SETTLE_SOG and drift < SETTLE_KM:
                events.append({
                    "ts": now_iso(), "type": "settled", "imo": imo, "name": name,
                    "lat": pos["lat"], "lon": pos["lon"],
                })
                st["mode"] = "anchored"
                st["anchor"] = [pos["lat"], pos["lon"]]
                st["anchor_since"] = now_iso()
        st["last"] = [pos["lat"], pos["lon"]]


def build_geojson(by_imo, mmsi_to_imo, heard, state, prev):
    prev_by_imo = {}
    for feat in prev.get("features", []):
        prev_by_imo[feat["properties"]["imo"]] = feat

    imo_to_mmsi = {imo: mmsi for mmsi, imo in mmsi_to_imo.items()}
    features = []
    for imo, v in sorted(by_imo.items()):
        mmsi = imo_to_mmsi.get(imo)
        pos = heard.get(mmsi) if mmsi else None
        if pos:
            geometry = {"type": "Point", "coordinates": [pos["lon"], pos["lat"]]}
            live = {k: pos[k] for k in ("sog", "cog", "heading", "nav_status", "last_seen")}
        elif imo in prev_by_imo:
            geometry = prev_by_imo[imo]["geometry"]
            p = prev_by_imo[imo]["properties"]
            live = {k: p.get(k) for k in ("sog", "cog", "heading", "nav_status", "last_seen")}
        else:
            continue  # never seen yet
        props = dict(v)
        props["mmsi"] = mmsi
        props["mode"] = state.get(str(imo), {}).get("mode")
        props.update(live)
        features.append({"type": "Feature", "geometry": geometry, "properties": props})
    return {
        "type": "FeatureCollection",
        "generated": now_iso(),
        "fleet_size": len(by_imo),
        "features": features,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--listen-secs", type=int, default=270,
                    help="seconds to listen per MMSI chunk (default 270 ~= two moored transmit cycles)")
    args = ap.parse_args()

    api_key = os.environ.get("AISSTREAM_API_KEY")
    if not api_key:
        sys.exit("AISSTREAM_API_KEY is not set")

    by_imo, mmsi_to_imo = load_fleet()
    print(f"fleet: {len(by_imo)} vessels, {len(mmsi_to_imo)} with MMSI")

    heard = asyncio.run(collect(api_key, sorted(mmsi_to_imo), args.listen_secs))
    print(f"heard {len(heard)} vessels this run")

    state = load_json(DATA / "state.json", {})
    events = load_json(DATA / "events.json", [])
    n_events = len(events)
    update_state(by_imo, mmsi_to_imo, heard, state, events)

    prev = load_json(DATA / "latest.geojson", {})
    geo = build_geojson(by_imo, mmsi_to_imo, heard, state, prev)

    (DATA / "state.json").write_text(json.dumps(state, indent=1) + "\n")
    (DATA / "events.json").write_text(json.dumps(events, indent=1) + "\n")
    (DATA / "latest.geojson").write_text(json.dumps(geo) + "\n")
    print(f"wrote latest.geojson ({len(geo['features'])} positioned), "
          f"{len(events) - n_events} new event(s)")


if __name__ == "__main__":
    main()
