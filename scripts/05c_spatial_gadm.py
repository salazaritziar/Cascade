"""
05c_spatial_gadm.py
Spatial harmonisation of ROUGE and EM-DAT in a common framework (GADM 4.1, level 1),
and re-evaluation of the linkage with a code-based spatial criterion.

Why: the name-based Jaccard of 05 compared ROUGE municipalities (ADMIN2) with EM-DAT
provinces (ADMIN1). Here both sources are expressed as sets of GADM level-1 units:
  - EM-DAT: 'GADM Admin Units' gives GADM codes directly (gid_1, or gid_2 whose
    parent province is read from the code itself: IDN.11.3_1 -> IDN.11).
  - ROUGE:  impact polygons (GAUL boundaries, ADMIN1/ADMIN2 records) are assigned to
    the GADM provinces they overlap (spatial join, overlap >= MIN_OVERLAP of the
    ROUGE polygon's area, computed in an equal-area projection; thresholds of
    10%, 30% and 50% are compared, 30% is the main one).
Country-level (ADM_0) records carry no sub-national information and are not used.

Inputs:   data/raw/rouge_parquet/*.parquet  (ROUGE GeoParquet files, one per continent)
          data/raw/emdat_floods.xlsx, outputs of 02, 03b, 04, 05
Downloads (first run, cached): data/raw/gadm/gadm41_<ISO>_1.json  (GADM 4.1, level 1;
          free for academic use, not redistributed)
Outputs:  data/processed/rouge_appeal_gadm1.csv, data/processed/emdat_event_gadm1.csv
          output/tables/variants_spatial_gadm.csv
"""

import importlib.util
import io
import json
import re
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
TABLES = ROOT / "output" / "tables"
PARQUET_DIR = RAW / "rouge_parquet"
GADM_DIR = RAW / "gadm"
GADM_DIR.mkdir(parents=True, exist_ok=True)

GADM_URL = "https://geodata.ucdavis.edu/gadm/gadm4.1/json/gadm41_{iso}_1.json.zip"
ISO_TO_GADM = {"XKX": "XKO"}         # Kosovo: IFRC/EM-DAT code -> GADM code
EQUAL_AREA = "EPSG:6933"             # World Cylindrical Equal Area, for overlap shares
OVERLAP_THS = [0.10, 0.30, 0.50]     # min share of a ROUGE polygon inside a GADM province
MAIN_TH = 0.30                       # threshold used for the full variant table
SIMPLIFY_M = 500                     # geometry simplification (metres) before overlaying;
                                     # far below the size of a province, much faster
HITS_CACHE = PROCESSED / "rouge_gadm1_overlaps.csv"   # delete to recompute the overlay

spec = importlib.util.spec_from_file_location("v", ROOT / "scripts" / "05_variants.py")
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)


# ---------------------------------------------------------------------------
# GADM codes
# ---------------------------------------------------------------------------
def gid1_core(gid):
    """'IDN.11_1' -> 'IDN.11' ; 'IDN.11.3_1' (level 2) -> 'IDN.11'. Drops the version suffix."""
    parts = re.sub(r"_\d+$", "", str(gid)).split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 else None


def emdat_gadm1(x):
    """EM-DAT 'GADM Admin Units' JSON -> set of GADM level-1 cores."""
    if not isinstance(x, str):
        return set()
    try:
        units = json.loads(x)
    except json.JSONDecodeError:
        return set()
    out = set()
    for u in units:
        for key in ("gid_1", "gid_2"):
            if key in u:
                core = gid1_core(u[key])
                if core:
                    out.add(core)
    return out


# ---------------------------------------------------------------------------
# GADM polygons
# ---------------------------------------------------------------------------
def load_gadm1(iso):
    """GADM 4.1 level-1 polygons of one country (downloaded once, then cached)."""
    code = ISO_TO_GADM.get(iso, iso)
    path = GADM_DIR / f"gadm41_{code}_1.json"
    if not path.exists():
        print(f"  downloading GADM {code}...", flush=True)
        try:
            resp = requests.get(GADM_URL.format(iso=code), timeout=120)
            resp.raise_for_status()
        except requests.RequestException as err:
            print(f"  {iso}: GADM download failed ({type(err).__name__})")
            return None
        with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
            name = [n for n in z.namelist() if n.endswith(".json")][0]
            path.write_bytes(z.read(name))
    g = gpd.read_file(path)[["GID_1", "NAME_1", "geometry"]]
    g["gid1"] = g["GID_1"].map(gid1_core)
    g = g.dropna(subset=["gid1"])                    # a few units have no valid level-1 code
    return g.set_crs("EPSG:4326", allow_override=True)


# ---------------------------------------------------------------------------
# ROUGE footprints in GADM level 1
# ---------------------------------------------------------------------------
def rouge_footprints(appeals):
    if HITS_CACHE.exists():
        print(f"Using cached spatial overlay {HITS_CACHE.name} (delete it to recompute)")
        hits = pd.read_csv(HITS_CACHE)
        report_thresholds(hits, hits["poly_id"].nunique())
        return hits
    files = sorted(PARQUET_DIR.glob("*.parquet"))
    if not files:
        raise FileNotFoundError(f"No .parquet files in {PARQUET_DIR}")
    print(f"Reading {len(files)} ROUGE GeoParquet files")
    r = pd.concat([gpd.read_parquet(f) for f in files], ignore_index=True)
    r = gpd.GeoDataFrame(r, geometry="geometry", crs="EPSG:4326")
    r = r[r["appealCode"].isin(appeals)]
    n_records = len(r)
    sub = r[r["locationLowestAdmin"].isin(["ADM_1", "ADM_2"])].copy()
    sub["iso3"] = sub["country_iso3"].apply(lambda x: list(x)[0] if len(x) == 1 else None)
    sub = sub.dropna(subset=["iso3"])
    # One row per distinct polygon per appeal (many impacts share a location)
    sub["wkb"] = sub.geometry.to_wkb()
    poly = sub.drop_duplicates(["appealCode", "wkb"])[["appealCode", "iso3", "locationLowestAdmin", "geometry"]]
    print(f"  flood-appeal records: {n_records} | sub-national: {len(sub)} "
          f"| distinct sub-national polygons: {len(poly)}")

    rows, failed = [], []
    groups = list(poly.groupby("iso3"))
    for k, (iso, p) in enumerate(groups, start=1):
        print(f"  [{k}/{len(groups)}] {iso}: {len(p)} polygons", flush=True)
        g = load_gadm1(iso)
        if g is None:
            failed.append(iso)
            continue
        pe = p.to_crs(EQUAL_AREA).reset_index(drop=True)
        pe["geometry"] = pe.geometry.simplify(SIMPLIFY_M)
        ge = g.to_crs(EQUAL_AREA)
        ge["geometry"] = ge.geometry.simplify(SIMPLIFY_M)
        for gdf in (pe, ge):                     # repair only the invalid geometries
            bad = ~gdf.geometry.is_valid
            if bad.any():
                gdf.loc[bad, "geometry"] = gdf.loc[bad, "geometry"].make_valid()
        pe["poly_id"] = iso + "_" + pe.index.astype(str)
        pe["area"] = pe.geometry.area
        j = gpd.sjoin(pe, ge[["gid1", "geometry"]], how="inner", predicate="intersects")
        if j.empty:
            continue
        right = gpd.GeoSeries(ge.geometry.loc[j["index_right"]].values, index=j.index, crs=EQUAL_AREA)
        inter = j.geometry.intersection(right, align=False)
        j["share"] = inter.area.values / j["area"].values
        rows.append(j[j["share"] >= min(OVERLAP_THS)][["appealCode", "poly_id", "locationLowestAdmin",
                                                    "gid1", "share"]].assign(iso3=iso))
    hits = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(
        columns=["appealCode", "poly_id", "locationLowestAdmin", "gid1", "share", "iso3"])
    hits = hits.dropna(subset=["gid1"])
    hits.to_csv(HITS_CACHE, index=False)
    if failed:
        print(f"  countries without GADM: {failed}")
    report_thresholds(hits, len(poly))
    return hits


def report_thresholds(hits, n_poly):
    print(f"  distinct sub-national polygons to assign: {n_poly}")
    for th in OVERLAP_THS:
        h = hits[hits["share"] >= th]
        n_assigned = h["poly_id"].nunique()
        by_level = h.groupby(["locationLowestAdmin", "poly_id"]).size().groupby(level=0).mean()
        print(f"  overlap >= {th:.0%}: polygons assigned {n_assigned} | mean GADM provinces per polygon "
              f"{by_level.round(2).to_dict()}")


def footprints(hits, th):
    h = hits[hits["share"] >= th]
    return h.groupby("appealCode")["gid1"].apply(lambda s: "|".join(sorted(set(s))))


def jaccard_codes(a, c):
    a = set(a.split("|")) if isinstance(a, str) and a else set()
    c = set(c.split("|")) if isinstance(c, str) and c else set()
    return len(a & c) / len(a | c) if a and c else np.nan


# ---------------------------------------------------------------------------
# Tie-break with spatial veto: among candidates, drop those sharing no province
# (when both sides have spatial information and at least one candidate overlaps),
# then pick the closest start date.
# ---------------------------------------------------------------------------
def choose_date_veto(c):
    per = c.groupby("DisNo.").agg(d=("d_start", "min"), j=("jaccard", "max"))
    if (per["j"] > 0).any():
        per = per[(per["j"] > 0) | per["j"].isna()]
    return per["d"].idxmin()


def run(m, start_th, end_mode, tiebreak):
    if tiebreak != "date_veto":
        return v.run_variant(m, start_th, end_mode, tiebreak)
    th = pd.Timedelta(days=start_th)
    keep = m["d_start"] < th
    if end_mode == "strict":
        keep &= m["d_end"] < th
    elif end_mode == "tolerant":
        keep &= (m["d_end"] < th) | m["d_end"].isna()
    cand = m[keep]
    return cand.groupby("appealCode")[["DisNo.", "d_start", "jaccard"]].apply(choose_date_veto)


if __name__ == "__main__":
    ev = pd.read_csv(PROCESSED / "events_rouge.csv")
    appeals = ev.loc[ev["is_flood"] & ev["in_study_period"], "event_id"]
    ref = pd.read_csv(PROCESSED / "glide_reference_pairs.csv")
    ref_sets = ref[ref["appealCode"].isin(appeals)].groupby("appealCode")["DisNo."].apply(set)

    # 1. Common spatial framework
    hits = rouge_footprints(set(appeals))
    e = pd.read_excel(RAW / "emdat_floods.xlsx", usecols=["DisNo.", "GADM Admin Units"])
    e["gadm1"] = e["GADM Admin Units"].map(emdat_gadm1).map(lambda s: "|".join(sorted(s)))
    emdat_g = e.set_index("DisNo.")["gadm1"]
    emdat_g.to_csv(PROCESSED / "emdat_event_gadm1.csv")
    footprints(hits, MAIN_TH).rename("gadm1").to_csv(PROCESSED / "rouge_appeal_gadm1.csv")
    print(f"\nEM-DAT events with GADM codes: {(emdat_g != '').sum()} of {len(emdat_g)}")

    m = v.candidate_table(appeals)
    cols = ["overlap_th", "start_th", "end_mode", "tiebreak", "correct", "wrong", "unmatched",
            "precision", "recall", "f1"]
    rows = []
    for th in OVERLAP_THS:
        rouge_g = footprints(hits, th)
        m["jaccard"] = [jaccard_codes(rouge_g.get(a), emdat_g.get(d))
                        for a, d in zip(m["appealCode"], m["DisNo."])]

        # 2. Is the spatial criterion informative on reference appeals?
        rm = m[m["appealCode"].isin(ref_sets.index)].drop_duplicates(["appealCode", "DisNo."]).copy()
        rm["is_ref"] = [d in ref_sets[a] for a, d in zip(rm["appealCode"], rm["DisNo."])]
        both = rm.dropna(subset=["jaccard"])
        print(f"\n=== Overlap threshold {th:.0%} ===")
        print(f"Flood appeals with a GADM footprint: {len(rouge_g)} of {len(appeals)} "
              f"({len(rouge_g) / len(appeals):.0%})")
        print(f"Reference appeals with spatial information on both sides: "
              f"{both['appealCode'].nunique()} of {len(ref_sets)}")
        print(f"  mean Jaccard: correct event {both.loc[both['is_ref'], 'jaccard'].mean():.2f}"
              f" | other candidates {both.loc[~both['is_ref'], 'jaccard'].mean():.2f}")
        print(f"  share sharing >=1 province: correct event "
              f"{(both.loc[both['is_ref'], 'jaccard'] > 0).mean():.0%}"
              f" | other candidates {(both.loc[~both['is_ref'], 'jaccard'] > 0).mean():.0%}")

        # 3. Variants (full grid at the main threshold, key variants at the others)
        configs = [(90, "strict", "rouge")]
        if th == MAIN_TH:
            configs += [(st, end, tb) for st in (90, 180) for end in ("strict", "tolerant", "ignore")
                        for tb in ("date", "spatial", "date_veto")]
        else:
            configs += [(90, "tolerant", tb) for tb in ("date", "spatial", "date_veto")]
        for st, end, tb in configs:
            o = v.outcomes(run(m, st, end, tb), ref_sets)
            p, r, f = v.scores(o)
            lo, hi = v.bootstrap_ci(o)
            rows.append({"overlap_th": th, "start_th": st, "end_mode": end,
                         "tiebreak": {"spatial": "spatial (GADM)",
                                      "date_veto": "date + spatial veto"}.get(tb, tb),
                         "correct": (o == "correct").sum(), "wrong": (o == "wrong").sum(),
                         "unmatched": (o == "unmatched").sum(),
                         "precision": p, "precision_lo": lo[0], "precision_hi": hi[0],
                         "recall": r, "recall_lo": lo[1], "recall_hi": hi[1], "f1": f})

    res = pd.DataFrame(rows)
    res.round(3).to_csv(TABLES / "variants_spatial_gadm.csv", index=False)
    print("\n=== Key variants (90 days, tolerant end date) by overlap threshold ===")
    key = res[(res["start_th"] == 90) & (res["end_mode"] == "tolerant")]
    print(key[cols].round(3).to_string(index=False))
    print(f"\n=== Full grid at overlap threshold {MAIN_TH:.0%} ===")
    print(res[res["overlap_th"] == MAIN_TH][cols].round(3).to_string(index=False))
    print(f"\nSaved {TABLES / 'variants_spatial_gadm.csv'}")