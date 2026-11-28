"""
04_baseline_rouge.py
Reproduce the ROUGE -> EM-DAT linkage rule as implemented in the ROUGE code (D07),
evaluate it against the GLIDE reference pairs (D08), and diagnose appeals that
probably cover several events (the "Brazil case", MDRBR010).

Reference implementation: github.com/luseverin/ROUGE_database, commit e93e70a
  - src/external_comparaison.py: clean_group, clean_structure_emdat,
    matching_emdat, choose_unique_disno
  - analysis/validation_external_sources.ipynb: threshold = 3 months (90 days),
    tie-break column = "date_diff_start"

Inputs:   data/raw/rouge.csv, data/raw/emdat_floods.xlsx,
          data/processed/events_rouge.csv, data/processed/glide_reference_pairs.csv
Outputs:  data/processed/baseline_matches.csv
          output/tables/baseline_evaluation.csv
"""

import ast
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
TABLES = ROOT / "output" / "tables"
TABLES.mkdir(parents=True, exist_ok=True)

DATE_TH = pd.Timedelta(days=3 * 30)          # ROUGE notebook: months = 3
MULTI_EVENT_SPAN = pd.Timedelta(days=90)     # diagnostic threshold (same as the rule)

# ROUGE src/hazard_def.py: hazard_mapping_emdat (subset relevant here, lower-cased)
HAZARD_MAPPING_EMDAT = {
    "Flood": ["flood", "glacial lake outburst flood", "flash flood", "riverine flood",
              "coastal flood", "ice jam flood", "rain", "heavy rain", "heavy rains", "overflow"],
    "Storm": ["storm", "other storm", "tropical storm", "convective storm",
              "extra-tropical cyclone", "severe local storm", "violent wind", "lightning",
              "hail", "storm surge", "storm tides", "tornado", "tropical cyclone", "fog",
              "blizzard", "windstorm", "electric storm", "snowstorm", "hail storm",
              "cyclone", "surge", "cond.atmosph.", "atmospheric cond.", "sandstorm",
              "tropical depression", "atmosphcondition", "strong wind"],
    "Mass movement": ["mass movement", "mass movement (dry)", "mass movement (wet)",
                      "landslide", "mud flow/slide", "avalanche", "alluvion",
                      "coastal erosion", "subsidence", "erosion", "sedimentation"],
    "Drought": ["drought"],
    "Wildfire": ["wildfire", "forest fire", "land fire", "fire"],
    "Earthquake": ["earthquake", "tsunami"],
    "Volcanic activity": ["volcanic activity", "eruption", "liquefaction", "lahar"],
    "Wave action": ["rogue wave", "seiche"],
    "Extreme temperature": ["extreme warm temperature", "extreme cold temperature",
                            "extreme temperature", "cold wave", "heat wave",
                            "severe winter conditions", "frost"],
}
REVERSE_HAZARD = {s: main for main, subs in HAZARD_MAPPING_EMDAT.items() for s in subs}

# ROUGE src/external_comparaison.py: mapping_impact_type (EM-DAT side)
EMDAT_IMPACT_COLS = {"Affected People": "Total Affected", "Injured People": "No. Injured",
                     "Human Deaths": "Total Deaths", "Homeless People": "No. Homeless"}


def parse_list(x):
    if not isinstance(x, str) or not x.strip():
        return []
    try:
        out = ast.literal_eval(x)
        return out if isinstance(out, list) else [out]
    except (ValueError, SyntaxError):
        return []


def to_date(df, y, m, d):
    """ROUGE convention: missing month and day are filled with 1."""
    parts = pd.DataFrame({"year": df[y],
                          "month": df[m].fillna(1),
                          "day": df[d].fillna(1)})
    return pd.to_datetime(parts, errors="coerce")


# ---------------------------------------------------------------------------
# 1. ROUGE side: clean_group (one row per appeal x impact subtype, max value)
# ---------------------------------------------------------------------------
def rouge_grouped(appeals):
    r = pd.read_csv(RAW / "rouge.csv", low_memory=False)
    r = r[r["appealCode"].isin(appeals)].copy()
    r["hazards"] = r["hazards"].apply(parse_list)
    r["country_iso3"] = r["country_iso3"].apply(parse_list)

    # consolidate_startYear: missing startYear -> year of the report
    r["startYear"] = r["startYear"].fillna(pd.to_datetime(r["reportDate"]).dt.year)
    # consolidate_impact_value: value -> min -> max; rows without any value dropped
    r["impactValue_final"] = (r["impactValue"].combine_first(r["impactValueMin"])
                              .combine_first(r["impactValueMax"]))
    r = r.dropna(subset=["impactValue_final"])
    # group_quanti_country_level: keep the row with the max value per appeal x subtype
    idx = r.groupby(["appealCode", "impactSubtype"])["impactValue_final"].idxmax()
    g = r.loc[idx].reset_index(drop=True)

    g["hazards_reclass"] = g["hazards"].apply(
        lambda hs: sorted({REVERSE_HAZARD[h.lower()] for h in hs if h.lower() in REVERSE_HAZARD}))
    g["startDate"] = to_date(g, "startYear", "startMonth", "startDay")
    g["endDate"] = to_date(g, "endYear", "endMonth", "endDay")   # NaT if endYear missing
    return g


# ---------------------------------------------------------------------------
# 2. EM-DAT side: open_emdat + clean_structure_emdat (one row per non-null impact)
# ---------------------------------------------------------------------------
def emdat_long():
    e = pd.read_excel(RAW / "emdat_floods.xlsx")
    if "Disaster Type" not in e.columns:          # floods-only export
        e["Disaster Type"] = "Flood"
    e = e[e["Disaster Type"].isin(HAZARD_MAPPING_EMDAT.keys())].copy()
    e["EM_start"] = to_date(e, "Start Year", "Start Month", "Start Day")
    e["EM_end"] = to_date(e, "End Year", "End Month", "End Day")
    base = e[["DisNo.", "ISO", "Disaster Type", "EM_start", "EM_end"]]
    rows = []
    for subtype, col in EMDAT_IMPACT_COLS.items():
        sub = base[e[col].notna()].copy()            # events without this figure are dropped
        sub["EM_impactSubtype"] = subtype
        rows.append(sub)
    long = pd.concat(rows, ignore_index=True)
    n_without_figures = e["DisNo."].nunique() - long["DisNo."].nunique()
    return long, n_without_figures


# ---------------------------------------------------------------------------
# 3. matching_emdat + choose_unique_disno
# ---------------------------------------------------------------------------
def choose_unique_disno(c):
    if c["DisNo."].nunique() == 1:
        return c["DisNo."].iloc[0]
    counts = c["DisNo."].value_counts()
    top = counts[counts == counts.max()].index
    return c[c["DisNo."].isin(top)].groupby("DisNo.")["date_diff_start"].min().idxmin()


def match_baseline(g, em):
    df1 = g.explode("country_iso3").dropna(subset=["country_iso3"])
    m = em.merge(df1, left_on="ISO", right_on="country_iso3", how="inner")
    m = m[[t in hs for t, hs in zip(m["Disaster Type"], m["hazards_reclass"])]]
    m["date_diff_start"] = (m["EM_start"] - m["startDate"]).abs()
    m["date_diff_end"] = (m["EM_end"] - m["endDate"]).abs()
    n_rows_no_end = m["date_diff_end"].isna().sum()
    # comparisons with NaT are False -> rows without end date are excluded
    cand = m[(m["date_diff_start"] < DATE_TH) & (m["date_diff_end"] < DATE_TH)]
    chosen = cand.groupby("appealCode")[["DisNo.", "date_diff_start"]].apply(choose_unique_disno)
    n_cand = cand.groupby("appealCode")["DisNo."].nunique()
    return chosen.rename("pred_DisNo"), n_cand.rename("n_candidates"), n_rows_no_end


# ---------------------------------------------------------------------------
# 4. Multi-event diagnostic: spread of impact-record start dates within an appeal
# ---------------------------------------------------------------------------
def date_span(appeals):
    r = pd.read_csv(RAW / "rouge.csv", low_memory=False,
                    usecols=["appealCode", "startYear", "startMonth", "startDay"])
    r = r[r["appealCode"].isin(appeals)].dropna(subset=["startYear", "startMonth"])
    r["d"] = pd.to_datetime(pd.DataFrame({"year": r["startYear"], "month": r["startMonth"],
                                          "day": r["startDay"].fillna(15)}), errors="coerce")
    s = r.groupby("appealCode")["d"].agg(lambda x: x.max() - x.min())
    return s.dt.days.rename("start_span_days")


# ---------------------------------------------------------------------------
# Run and report
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    ev = pd.read_csv(PROCESSED / "events_rouge.csv")
    appeals = ev.loc[ev["is_flood"] & ev["in_study_period"], "event_id"]

    g = rouge_grouped(appeals)
    em, n_em_no_fig = emdat_long()
    pred, n_cand, n_no_end = match_baseline(g, em)

    ref = pd.read_csv(PROCESSED / "glide_reference_pairs.csv")
    ref_sets = ref.groupby("appealCode")["DisNo."].apply(set)
    span = date_span(appeals)

    out = pd.DataFrame({"appealCode": appeals.values}).set_index("appealCode")
    out = out.join(pred).join(n_cand).join(span)
    out["n_candidates"] = out["n_candidates"].fillna(0).astype(int)
    out["ref_DisNo"] = ref_sets.reindex(out.index).apply(
        lambda s: "|".join(sorted(s)) if isinstance(s, set) else "")
    out["in_reference"] = out["ref_DisNo"] != ""

    def outcome(row):
        if not row["in_reference"]:
            return "no_reference"
        if pd.isna(row["pred_DisNo"]):
            return "unmatched"
        return "correct" if row["pred_DisNo"] in row["ref_DisNo"].split("|") else "wrong"

    out["outcome"] = out.apply(outcome, axis=1)
    out["multi_event_suspect"] = out["start_span_days"] > MULTI_EVENT_SPAN.days
    out.reset_index().to_csv(PROCESSED / "baseline_matches.csv", index=False)

    ref_out = out[out["in_reference"]]
    n_ref = len(ref_out)
    n_ok = (ref_out["outcome"] == "correct").sum()
    n_wrong = (ref_out["outcome"] == "wrong").sum()
    n_un = (ref_out["outcome"] == "unmatched").sum()
    precision = n_ok / (n_ok + n_wrong) if (n_ok + n_wrong) else np.nan
    recall = n_ok / n_ref if n_ref else np.nan

    summary = pd.DataFrame([{
        "rule": "ROUGE baseline (90 days, as implemented)",
        "appeals": len(out), "matched": out["pred_DisNo"].notna().sum(),
        "reference_appeals": n_ref, "correct": n_ok, "wrong": n_wrong, "unmatched": n_un,
        "precision": round(precision, 3), "recall": round(recall, 3)}])
    summary.to_csv(TABLES / "baseline_evaluation.csv", index=False)

    print("=== Reproduction of the ROUGE rule ===")
    print(f"Flood appeals 2016-2023: {len(out)} | matched to an EM-DAT event: "
          f"{out['pred_DisNo'].notna().sum()}")
    print("Candidates per matched appeal:", out.loc[out['n_candidates'] > 0, 'n_candidates']
          .value_counts().sort_index().to_dict())
    print(f"EM-DAT events excluded because they report none of the 4 figures: {n_em_no_fig}")
    no_end = g["endDate"].isna()
    all_no_end = no_end.groupby(g["appealCode"]).all()
    print(f"ROUGE grouped rows (appeal x subtype) without end date, excluded by the rule: "
          f"{no_end.sum()} of {len(g)} ({no_end.mean():.1%})")
    print(f"Appeals that cannot be matched at all because no row has an end date: "
          f"{all_no_end.sum()}")

    print("\n=== Evaluation against GLIDE reference pairs ===")
    print(f"Reference appeals: {n_ref}")
    print(f"  correct:   {n_ok}")
    print(f"  wrong:     {n_wrong}")
    print(f"  unmatched: {n_un}")
    print(f"  precision = correct / (correct + wrong) = {precision:.2f}")
    print(f"  recall    = correct / reference         = {recall:.2f}")

    print("\n=== Multi-event diagnostic ===")
    known = out["start_span_days"].notna()
    print(f"Appeals whose impact records start >{MULTI_EVENT_SPAN.days} days apart: "
          f"{out['multi_event_suspect'].sum()} of {known.sum()} "
          f"({out.loc[known, 'multi_event_suspect'].mean():.1%})")
    print("Outcome by multi-event suspicion (reference appeals):")
    print(pd.crosstab(ref_out["multi_event_suspect"], ref_out["outcome"], margins=True).to_string())
    print(f"\nSaved to {PROCESSED / 'baseline_matches.csv'} and {TABLES / 'baseline_evaluation.csv'}")