"""
03_glide_ifrc.py
Build the GLIDE-based reference set used to evaluate linkage rules (D08).

1. Downloads all IFRC GO events (public API, no key needed) and caches the raw JSON.
2. Maps each IFRC appeal code to its event GLIDE number(s).
3. Links ROUGE flood appeals to EM-DAT events sharing a GLIDE number AND a country.

Inputs:   data/processed/events_rouge.csv, data/processed/events_emdat.csv
          (run 02_harmonise.py first)
Outputs:  data/raw/ifrc_go_events.json          (cache; delete it to re-download)
          data/processed/appeal_glide.csv       (appealCode -> GLIDE)
          data/processed/glide_reference_pairs.csv  (appealCode <-> DisNo. reference pairs)
"""

import json
import re
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
CACHE = RAW / "ifrc_go_events.json"

GO_URL = "https://goadmin.ifrc.org/api/v2/event/"
PAGE_SIZE = 500


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------
def download_go_events():
    """Download all IFRC GO events, following pagination. Cached after first run."""
    if CACHE.exists():
        print(f"Using cached file {CACHE.name}")
        return json.loads(CACHE.read_text(encoding="utf-8"))

    results, url, params = [], GO_URL, {"limit": PAGE_SIZE, "offset": 0}
    while url:
        for attempt in range(3):
            try:
                resp = requests.get(url, params=params, timeout=60)
                resp.raise_for_status()
                break
            except requests.RequestException as err:
                print(f"  attempt {attempt + 1} failed: {err}")
                time.sleep(5)
        else:
            raise RuntimeError(f"Could not download {url}")
        page = resp.json()
        results.extend(page["results"])
        print(f"  downloaded {len(results)} / {page.get('count', '?')} events")
        url, params = page.get("next"), None      # 'next' already contains the query
    CACHE.write_text(json.dumps(results), encoding="utf-8")
    return results


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
def normalise_glide(g):
    """
    Keep the core GLIDE id 'XX-YYYY-NNNNNN'.
    IFRC GO sometimes appends a country code (e.g. 'FL-2020-000123-AFG').
    """
    if not isinstance(g, str):
        return []
    return re.findall(r"[A-Z]{2}-\d{4}-\d{6}", g.upper())


def parse_events(results):
    """One row per (appeal code, GLIDE) from the IFRC GO event list."""
    rows = []
    for ev in results:
        glides = normalise_glide(ev.get("glide"))
        dtype = ev.get("dtype")
        dtype_name = dtype.get("name") if isinstance(dtype, dict) else dtype
        countries = [c.get("iso3") for c in ev.get("countries") or [] if isinstance(c, dict)]
        for app in ev.get("appeals") or []:
            code = app.get("code") if isinstance(app, dict) else app
            if not code:
                continue
            for g in glides or [None]:
                rows.append({
                    "appealCode": code,
                    "glide": g,
                    "go_event_id": ev.get("id"),
                    "go_event_name": ev.get("name"),
                    "go_dtype": dtype_name,
                    "go_iso3": "|".join(sorted({c for c in countries if c})),
                    "go_start_date": ev.get("disaster_start_date"),
                })
    cols = ["appealCode", "glide", "go_event_id", "go_event_name",
            "go_dtype", "go_iso3", "go_start_date"]
    return pd.DataFrame(rows, columns=cols).drop_duplicates()


def split(s):
    return set(s.split("|")) if isinstance(s, str) and s else set()


def build_reference_pairs(appeal_glide, rouge, emdat):
    """
    Reference pairs = ROUGE flood appeal and EM-DAT event that share a GLIDE number
    and at least one country (a GLIDE can cover several countries, and EM-DAT has
    one row per country).
    """
    rf = rouge[rouge["is_flood"] & rouge["in_study_period"]][["event_id", "iso3"]]
    rf = rf.rename(columns={"event_id": "appealCode", "iso3": "rouge_iso3"})
    a = rf.merge(appeal_glide.dropna(subset=["glide"]), on="appealCode", how="inner")

    e = emdat[["event_id", "iso3", "glide", "dominant_hazard"]].copy()
    e = e.rename(columns={"event_id": "DisNo.", "iso3": "emdat_iso3",
                          "glide": "emdat_glide", "dominant_hazard": "emdat_type"})
    e["glide"] = e["emdat_glide"].apply(lambda s: sorted(split(s)))
    e = e.explode("glide").dropna(subset=["glide"])

    pairs = a.merge(e, on="glide", how="inner")
    same_country = [bool(split(r) & {c}) for r, c in zip(pairs["rouge_iso3"], pairs["emdat_iso3"])]
    pairs = pairs[same_country]
    return pairs[["appealCode", "DisNo.", "glide", "rouge_iso3", "emdat_iso3",
                  "emdat_type", "go_dtype"]].drop_duplicates(["appealCode", "DisNo."])


# ---------------------------------------------------------------------------
# Run and report
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    rouge = pd.read_csv(PROCESSED / "events_rouge.csv", keep_default_na=False,
                        na_values=[""], parse_dates=["start_date"])
    emdat = pd.read_csv(PROCESSED / "events_emdat.csv", keep_default_na=False,
                        na_values=[""])

    results = download_go_events()
    appeal_glide = parse_events(results)
    appeal_glide.to_csv(PROCESSED / "appeal_glide.csv", index=False)

    pairs = build_reference_pairs(appeal_glide, rouge, emdat)
    pairs.to_csv(PROCESSED / "glide_reference_pairs.csv", index=False)

    rf = rouge[rouge["is_flood"] & rouge["in_study_period"]]
    with_glide = set(appeal_glide.dropna(subset=["glide"])["appealCode"])
    in_go = set(appeal_glide["appealCode"])
    n_pairs_per_appeal = pairs.groupby("appealCode").size()

    print("\n=== IFRC GO ===")
    print(f"Events downloaded: {len(results)} | appeal codes: {appeal_glide['appealCode'].nunique()}")
    print(f"Appeal codes with a GLIDE: {len(with_glide)}")

    print("\n=== ROUGE flood appeals 2016-2023 ===")
    print(f"Total: {len(rf)}")
    print(f"  found in IFRC GO: {rf['event_id'].isin(in_go).sum()}")
    print(f"  with a GLIDE:     {rf['event_id'].isin(with_glide).sum()}")
    print(f"  with a GLIDE that is also in EM-DAT (same country): "
          f"{pairs['appealCode'].nunique()}  <- reference set")
    print(f"  of which linked to >1 EM-DAT event: {(n_pairs_per_appeal > 1).sum()}")
    print("\nEM-DAT type of reference pairs:", pairs["emdat_type"].value_counts().to_dict())
    print(f"\nSaved to {PROCESSED}")