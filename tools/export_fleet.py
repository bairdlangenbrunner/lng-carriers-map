#!/usr/bin/env python3
"""Export the FSRU/FSU fleet from the lng-carriers-researcher backend CSV.

Reads ../lng-carriers-researcher/work/backend.csv (pull a fresh copy there
first: `python scripts/pull_backend.py`) and writes data/fleet.json with only
publicly-known fields. Run this manually whenever the fleet changes; the
GitHub Action never touches the backend.

Usage: python tools/export_fleet.py [--backend PATH]
"""

import argparse
import csv
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BACKEND = REPO_ROOT.parent / "lng-carriers-researcher" / "work" / "backend.csv"

# Only fields that are public knowledge (AIS registries, GIIGNL, trade press).
# Deliberately excluded: Notes, Researcher, all [ref] columns, Price, Contract date.
FIELDS = {
    "IMO number": "imo",
    "Name": "name",
    "Vessel type": "vessel_type",
    "Status": "status",
    "Shipowner": "owner",
    "Shipowner country/area": "owner_country",
    "Operator/charterer": "operator",
    "Shipbuilder": "builder",
    "Capacity": "capacity",
    "Capacity units": "capacity_units",
    "Cargo type": "cargo_type",
    "Propulsion type": "propulsion",
    "Delivery year": "delivery_year",
}

VESSEL_TYPES = {"FSRU", "FSU"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", type=Path, default=DEFAULT_BACKEND)
    args = ap.parse_args()

    with open(args.backend, newline="", encoding="utf-8") as f:
        first = f.readline()
        # the sheet export prepends a numeric column-index row before the header
        if not first.strip().startswith("original order"):
            pass  # consumed the index row; DictReader starts at the real header
        else:
            f.seek(0)
        rows = list(csv.DictReader(f))

    fleet = []
    for r in rows:
        if r.get("Vessel type", "").strip() not in VESSEL_TYPES:
            continue
        if r.get("Status", "").strip() != "active":
            continue
        imo = r.get("IMO number", "").strip()
        if not imo.isdigit():
            continue
        vessel = {out: r.get(src, "").strip() for src, out in FIELDS.items()}
        vessel["imo"] = int(imo)
        fleet.append(vessel)

    fleet.sort(key=lambda v: v["name"].lower())
    out = REPO_ROOT / "data" / "fleet.json"
    out.write_text(json.dumps(fleet, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out} ({len(fleet)} vessels)")


if __name__ == "__main__":
    main()
