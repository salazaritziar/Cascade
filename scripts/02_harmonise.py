"""
02_harmonise.py
Build a common event table for ROUGE and EM-DAT flood events.

Inputs  (data/raw/):        rouge.csv, emdat_floods.xlsx
Outputs (data/processed/):  events_rouge.csv, events_emdat.csv

One row = one event (ROUGE: one IFRC appeal; EM-DAT: one DisNo.).
List-valued fields are stored as "|"-separated strings.
Decision numbers (D02, D03...) refer to DECISIONS.md.
"""

import ast
import json
import re
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Paths and parameters
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
PROCESSED.mkdir(parents=True, exist_ok=True)

STUDY_START, STUDY_END = 2016, 2023                                 # D02
BUFFER_START, BUFFER_END = pd.Timestamp("2015-10-01"), pd.Timestamp("2024-03-31")  # D04

# ROUGE impact subtypes that are comparable with EM-DAT (people counts)
IMPACT_SUBTYPES = {
    "Human Deaths": "deaths",
    "Affected People": "affected",
    "Injured People": "injured",
    "Homeless People": "homeless",
    "Displaced People": "displaced",
    "Missing People": "missing",
}
EMDAT_IMPACTS = {
    "Total Deaths": "deaths",
    "Total Affected": "affected",
    "No. Injured": "injured",
    "No. Homeless": "homeless",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def parse_list(x):
    """ROUGE stores lists as text, e.g. "['HND', 'NIC']"."""
    if isinstance(x, list):
        return x
    if not isinstance(x, str) or x.strip() == "":
        return []
    try:
        out = ast.literal_eval(x)
        return out if isinstance(out, list) else [out]
    except (ValueError, SyntaxError):
        return []


def normalise_name(s):
    """Lowercase, strip accents and punctuation, collapse spaces."""
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9 ]", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def join(values):
    """Sorted unique values as a '|'-separated string."""
    vals = sorted({str(v) for v in values if pd.notna(v) and str(v) != ""})
    return "|".join(vals)


def build_date(year, month, day):
    """
    Build a date and record its precision.
    Missing day -> 15th; missing month -> 1 July (mid-period imputation).
    Matching scripts may apply other imputations (e.g. ROUGE's day/month = 1).
    """
    if pd.isna(year):
        return pd.NaT, "none"
    if pd.isna(month):
        return pd.Timestamp(int(year), 7, 1), "year"
    if pd.isna(day):
        return pd.Timestamp(int(year), int(month), 15), "month"
    try:
        return pd.Timestamp(int(year), int(month), int(day)), "day"
    except ValueError:                       # e.g. 31 February
        return pd.Timestamp(int(year), int(month), 15), "month"


def mode_date(df, prefix):
    """
    Most frequent (year, month, day) among an appeal's records (D06).
    The mode is robust to isolated LLM extraction errors. Ties -> earliest.
    """
    cols = [f"{prefix}Year", f"{prefix}Month", f"{prefix}Day"]
    d = df[cols].dropna(subset=[cols[0]])
    if d.empty:
        return (np.nan, np.nan, np.nan), 0
    counts = d.value_counts(dropna=False).reset_index(name="n")
    counts = counts.sort_values(["n"] + cols, ascending=[False, True, True, True])
    best = counts.iloc[0]
    n_distinct_years = d[cols[0]].nunique()
    return (best[cols[0]], best[cols[1]], best[cols[2]]), n_distinct_years


# ---------------------------------------------------------------------------
# ROUGE
# ---------------------------------------------------------------------------
def harmonise_rouge():
    r = pd.read_csv(RAW / "rouge.csv", low_memory=False)
    for col in ["hazards", "country_iso3", "locationPolygon"]:
        r[col] = r[col].apply(parse_list)

    # Dominant hazard = hazard with most impact records in the appeal (D05)
    haz = r[["appealCode", "hazards"]].explode("hazards").dropna()
    haz_counts = haz.groupby(["appealCode", "hazards"]).size().reset_index(name="n")
    haz_counts = haz_counts.sort_values(["appealCode", "n", "hazards"],
                                        ascending=[True, False, True])
    dominant = haz_counts.drop_duplicates("appealCode").set_index("appealCode")["hazards"]
    # Flag ties (two hazards with the same top count): resolved alphabetically above,
    # which is arbitrary, so they are flagged for sensitivity checks
    top_n = haz_counts.groupby("appealCode")["n"].transform("max")
    n_top = haz_counts[haz_counts["n"] == top_n].groupby("appealCode").size()
    dominant_tie = n_top > 1
    all_haz = haz.groupby("appealCode")["hazards"].apply(join)

    # Country names (to exclude them from the sub-national name sets)
    country_names = {normalise_name(n) for n in
                     pd.read_excel(RAW / "emdat_floods.xlsx", usecols=["Country"])["Country"].dropna()}

    rows = []
    for code, g in r.groupby("appealCode"):
        (sy, sm, sd), n_years_start = mode_date(g, "start")
        (ey, em, ed), _ = mode_date(g, "end")
        start, start_prec = build_date(sy, sm, sd)
        end, end_prec = build_date(ey, em, ed)

        countries = {c for lst in g["country_iso3"] for c in lst}
        sub = g[g["locationLowestAdmin"].isin(["ADM_1", "ADM_2"])]
        admin_names = {normalise_name(n) for lst in sub["locationPolygon"] for n in lst}
        admin_names -= country_names

        row = {
            "source": "ROUGE",
            "event_id": code,
            "report_date": pd.to_datetime(g["reportDate"].iloc[0], errors="coerce"),
            "disaster_type_src": g["disasterType_IFRC"].iloc[0],
            "dominant_hazard": dominant.get(code),
            "dominant_hazard_tie": bool(dominant_tie.get(code, False)),
            "hazards_all": all_haz.get(code, ""),
            "iso3": join(countries),
            "n_countries": len(countries),
            "start_date": start, "start_precision": start_prec,
            "end_date": end, "end_precision": end_prec,
            "n_distinct_start_years": n_years_start,
            "admin_names": join(admin_names),
            "n_admin_names": len(admin_names),
            "n_records": len(g),
        }
        # Quantitative impacts: max per subtype, people units only (D06)
        q = g[(g["impactUnit"] == "people") & g["impactValue"].notna()]
        for subtype, short in IMPACT_SUBTYPES.items():
            vals = q.loc[q["impactSubtype"] == subtype, "impactValue"]
            row[short] = vals.max() if not vals.empty else np.nan
        rows.append(row)

    ev = pd.DataFrame(rows)
    ev["is_flood"] = ev["dominant_hazard"] == "Flood"                          # D05
    ev["flood_mentioned"] = ev["hazards_all"].str.split("|").apply(lambda l: "Flood" in l)
    ev["in_study_period"] = ev["start_date"].dt.year.between(STUDY_START, STUDY_END)  # D02, D03
    return ev


# ---------------------------------------------------------------------------
# EM-DAT
# ---------------------------------------------------------------------------
def parse_glide(x):
    """'GLIDE:FL-2025-000145|GLIDE:...' -> ['FL-2025-000145', ...]"""
    if not isinstance(x, str):
        return []
    return re.findall(r"GLIDE:([A-Z]{2}-\d{4}-\d{6})", x)


def parse_admin_units(x):
    """EM-DAT 'Admin Units' JSON -> (adm1 names, adm2 names, adm1 codes, adm2 codes)."""
    if not isinstance(x, str):
        return set(), set(), set(), set()
    try:
        units = json.loads(x)
    except json.JSONDecodeError:
        return set(), set(), set(), set()
    a1n = {normalise_name(u["adm1_name"]) for u in units if "adm1_name" in u}
    a2n = {normalise_name(u["adm2_name"]) for u in units if "adm2_name" in u}
    a1c = {str(u["adm1_code"]) for u in units if "adm1_code" in u}
    a2c = {str(u["adm2_code"]) for u in units if "adm2_code" in u}
    return a1n, a2n, a1c, a2c


def harmonise_emdat():
    e = pd.read_excel(RAW / "emdat_floods.xlsx")
    rows = []
    for _, x in e.iterrows():
        start, start_prec = build_date(x["Start Year"], x["Start Month"], x["Start Day"])
        end, end_prec = build_date(x["End Year"], x["End Month"], x["End Day"])
        a1n, a2n, a1c, a2c = parse_admin_units(x["Admin Units"])
        row = {
            "source": "EM-DAT",
            "event_id": x["DisNo."],
            "disaster_type_src": x["Disaster Subtype"] if "Disaster Subtype" in e.columns else "Flood",
            "dominant_hazard": "Flood",          # export contains floods only
            "iso3": x["ISO"],
            "n_countries": 1,
            "start_date": start, "start_precision": start_prec,
            "end_date": end, "end_precision": end_prec,
            "admin_names": join(a1n | a2n),
            "n_admin_names": len(a1n | a2n),
            "adm1_codes_gaul": join(a1c),
            "adm2_codes_gaul": join(a2c),
            "glide": join(parse_glide(x["External IDs"])),
            "entry_date": pd.to_datetime(x["Entry Date"], errors="coerce"),
            "last_update": pd.to_datetime(x["Last Update"], errors="coerce"),
        }
        for col, short in EMDAT_IMPACTS.items():
            row[short] = x[col]
        rows.append(row)

    ev = pd.DataFrame(rows)
    ev["is_flood"] = True
    ev["in_study_period"] = ev["start_date"].dt.year.between(STUDY_START, STUDY_END)  # D02
    ev["is_candidate"] = ev["start_date"].between(BUFFER_START, BUFFER_END)           # D04
    return ev


# ---------------------------------------------------------------------------
# Run and report
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    rouge = harmonise_rouge()
    emdat = harmonise_emdat()

    rouge.to_csv(PROCESSED / "events_rouge.csv", index=False)
    emdat.to_csv(PROCESSED / "events_emdat.csv", index=False)

    rf = rouge[rouge["is_flood"] & rouge["in_study_period"]]
    ef = emdat[emdat["in_study_period"]]

    print("=== ROUGE ===")
    print(f"Appeals: {len(rouge)} | flood dominant: {rouge['is_flood'].sum()} "
          f"| flood mentioned: {rouge['flood_mentioned'].sum()}")
    print(f"  flood dominant via a tie with another hazard: "
          f"{(rouge['is_flood'] & rouge['dominant_hazard_tie']).sum()}")
    print(f"Flood appeals starting {STUDY_START}-{STUDY_END}: {len(rf)}")
    print("  start date precision:", rf["start_precision"].value_counts().to_dict())
    print("  end date precision:  ", rf["end_precision"].value_counts().to_dict())
    print(f"  appeals whose records disagree on start year: "
          f"{(rf['n_distinct_start_years'] > 1).mean():.1%}")
    print(f"  multi-country appeals: {(rf['n_countries'] > 1).sum()}")
    print(f"  with sub-national names: {(rf['n_admin_names'] > 0).mean():.1%}")
    print(f"  with deaths value: {rf['deaths'].notna().mean():.1%} "
          f"| affected: {rf['affected'].notna().mean():.1%}")

    print("\n=== EM-DAT ===")
    print(f"Events: {len(emdat)} | starting {STUDY_START}-{STUDY_END}: {len(ef)} "
          f"| candidates incl. buffer: {emdat['is_candidate'].sum()}")
    print("  start date precision:", ef["start_precision"].value_counts().to_dict())
    print(f"  with GLIDE: {(ef['glide'] != '').mean():.1%}")
    print(f"  with sub-national names: {(ef['n_admin_names'] > 0).mean():.1%}")

    print("\n=== Events per start year (study period) ===")
    print(pd.DataFrame({
        "ROUGE": rf["start_date"].dt.year.value_counts().sort_index(),
        "EM-DAT": ef["start_date"].dt.year.value_counts().sort_index(),
    }).astype("Int64").to_string())

    print(f"\nSaved to {PROCESSED}")