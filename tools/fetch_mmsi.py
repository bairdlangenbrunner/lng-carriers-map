#!/usr/bin/env python3
"""Bootstrap the IMO->MMSI map by scraping vesselfinder.com detail pages.

One-time-ish: MMSIs change on reflag, so re-run for vessels whose positions
go silent. Reads data/fleet.json, writes data/imo_mmsi.csv (imo, mmsi,
vf_name for an eyeball sanity check). Polite: one request every 2 s.

Usage: python tools/fetch_mmsi.py [--only-missing]
"""

import argparse
import csv
import json
import re
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT = REPO_ROOT / "data" / "imo_mmsi.csv"

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
MMSI_RE = re.compile(r"MMSI[^0-9]{0,20}(\d{9})")
TITLE_RE = re.compile(r"<title>([^<]+)</title>")


def fetch(imo: int) -> tuple[str, str]:
    url = f"https://www.vesselfinder.com/vessels/details/{imo}"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        html = resp.read().decode("utf-8", errors="replace")
    m = MMSI_RE.search(html)
    t = TITLE_RE.search(html)
    title = t.group(1).strip() if t else ""
    return (m.group(1) if m else "", title)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only-missing", action="store_true",
                    help="skip IMOs already present with an MMSI in the output CSV")
    args = ap.parse_args()

    fleet = json.loads((REPO_ROOT / "data" / "fleet.json").read_text())
    existing: dict[int, dict] = {}
    if OUT.exists():
        with open(OUT, newline="") as f:
            for row in csv.DictReader(f):
                existing[int(row["imo"])] = row

    rows = []
    for v in fleet:
        imo = v["imo"]
        prev = existing.get(imo)
        if args.only_missing and prev and prev.get("mmsi"):
            rows.append(prev)
            continue
        try:
            mmsi, title = fetch(imo)
        except Exception as e:  # noqa: BLE001 - record and move on
            mmsi, title = "", f"ERROR: {e}"
        rows.append({"imo": imo, "mmsi": mmsi, "vf_name": title})
        print(f"{imo}  {mmsi or '-':>9}  {title[:60]}")
        time.sleep(2)

    with open(OUT, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["imo", "mmsi", "vf_name"])
        w.writeheader()
        w.writerows(rows)
    missing = [r["imo"] for r in rows if not r["mmsi"]]
    print(f"\nwrote {OUT} ({len(rows)} rows, {len(missing)} missing)")
    if missing:
        print("missing:", missing)


if __name__ == "__main__":
    main()
