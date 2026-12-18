#!/usr/bin/env python3
"""Merges map/curated.csv (address,name,system,note,confidence: functions read and named by
hand) into map/names.csv with source "read". Rerun scripts/map-inventory.py afterwards."""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import csv
import os

ROOT = _FFX_ROOT + r""
NAMES = f"{ROOT}/map/names.csv"
FIELDS = ["address", "name", "system", "note", "source", "confidence"]
rows = {}
if os.path.exists(NAMES):
    for r in csv.DictReader(open(NAMES, newline="", encoding="utf-8")):
        rows[int(r["address"], 16)] = r
n = 0
for r in csv.DictReader(open(f"{ROOT}/map/curated.csv", newline="", encoding="utf-8")):
    a = int(r["address"], 16)
    rows[a] = {"name": r["name"], "system": r["system"], "note": r["note"], "source": "read", "confidence": r["confidence"]}
    n += 1
with open(NAMES, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=FIELDS)
    w.writeheader()
    for a in sorted(rows):
        r = dict(rows[a]); r["address"] = f"0x{a:08x}"
        w.writerow({k: r.get(k, "") for k in FIELDS})
print(f"{n} curated names merged; names.csv has {len(rows)} rows")
