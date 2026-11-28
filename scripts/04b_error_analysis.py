"""
04b_error_analysis.py
Classify why the ROUGE baseline rule fails on GLIDE reference appeals.

  - unmatched: which filter removed the reference event
  - wrong:     was the reference event a candidate at all? did the chosen event
               fall within the appeal's own time span (possible multi-event appeal)?
               would the spatial criterion (Jaccard on admin names, D09) have
               preferred the reference event?

Reuses the functions of 04_baseline_rouge.py.
Inputs:   outputs of 02, 03b and 04
Outputs:  data/processed/baseline_errors.csv, output/tables/baseline_error_summary.csv
"""

import importlib.util
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PROCESSED = ROOT / "data" / "processed"
TABLES = ROOT / "output" / "tables"

spec = importlib.util.spec_from_file_location("b", ROOT / "scripts" / "04_baseline_rouge.py")
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)

SPAN_MARGIN = pd.Timedelta(days=30)


def jaccard(a, c):
    a = set(a.split("|")) if isinstance(a, str) and a else set()
    c = set(c.split("|")) if isinstance(c, str) and c else set()
    return len(a & c) / len(a | c) if a and c else float("nan")


if __name__ == "__main__":
    res = pd.read_csv(PROCESSED / "baseline_matches.csv")
    ref = pd.read_csv(PROCESSED / "glide_reference_pairs.csv")
    ev_r = pd.read_csv(PROCESSED / "events_rouge.csv").set_index("event_id")
    ev_e = pd.read_csv(PROCESSED / "events_emdat.csv").set_index("event_id")

    appeals = res["appealCode"]
    g = b.rouge_grouped(appeals)
    em, _ = b.emdat_long()

    # All (appeal row x EM-DAT event) combinations before the date filters
    df1 = g.explode("country_iso3").dropna(subset=["country_iso3"])
    m = em.merge(df1, left_on="ISO", right_on="country_iso3", how="inner")
    m["hazard_ok"] = [t in hs for t, hs in zip(m["Disaster Type"], m["hazards_reclass"])]
    m["d_start"] = (m["EM_start"] - m["startDate"]).abs()
    m["d_end"] = (m["EM_end"] - m["endDate"]).abs()
    m["start_ok"] = m["d_start"] < b.DATE_TH
    m["end_ok"] = m["d_end"] < b.DATE_TH
    m["passes"] = m["hazard_ok"] & m["start_ok"] & m["end_ok"]
    em_with_figures = set(em["DisNo."])

    # Time span of the appeal's impact records (for the multi-event check)
    raw = pd.read_csv(b.RAW / "rouge.csv", low_memory=False,
                      usecols=["appealCode", "startYear", "startMonth", "startDay"])
    raw = raw[raw["appealCode"].isin(appeals)].dropna(subset=["startYear", "startMonth"])
    raw["d"] = pd.to_datetime(pd.DataFrame({"year": raw["startYear"], "month": raw["startMonth"],
                                            "day": raw["startDay"].fillna(15)}), errors="coerce")
    span = raw.groupby("appealCode")["d"].agg(["min", "max"])

    rows = []
    for _, r in res[res["outcome"].isin(["unmatched", "wrong"])].iterrows():
        code = r["appealCode"]
        refs = r["ref_DisNo"].split("|")
        mm = m[(m["appealCode"] == code) & m["DisNo."].isin(refs)]
        row = {"appealCode": code, "outcome": r["outcome"], "ref_DisNo": r["ref_DisNo"],
               "pred_DisNo": r["pred_DisNo"], "multi_event_suspect": r["multi_event_suspect"]}

        # Which filter removed the reference event?
        if not any(x in em_with_figures for x in refs):
            reason = "ref event has none of the 4 EM-DAT figures"
        elif mm.empty:
            reason = "no country overlap"
        elif not mm["hazard_ok"].any():
            reason = "hazard type mismatch"
        elif mm["passes"].any():
            reason = "ref event was a candidate"
        elif mm.loc[mm["hazard_ok"], "endDate"].isna().all():
            reason = "no end date in ROUGE rows"
        elif not mm.loc[mm["hazard_ok"], "start_ok"].any():
            reason = "start date > 90 days"
        else:
            reason = "end date > 90 days"
        row["ref_filter_status"] = reason
        row["ref_min_start_diff_days"] = mm["d_start"].min().days if not mm.empty and pd.notna(mm["d_start"].min()) else None
        row["ref_min_end_diff_days"] = mm["d_end"].min().days if not mm.empty and pd.notna(mm["d_end"].min()) else None

        # For wrong matches: is the chosen event inside the appeal's own time span?
        if r["outcome"] == "wrong" and code in span.index:
            lo, hi = span.loc[code, "min"] - SPAN_MARGIN, span.loc[code, "max"] + SPAN_MARGIN
            p_start = pd.to_datetime(ev_e.loc[r["pred_DisNo"], "start_date"])
            row["pred_within_appeal_span"] = bool(lo <= p_start <= hi)
            # Spatial check: Jaccard on admin names (exact match of normalised names)
            a_names = ev_r.loc[code, "admin_names"]
            row["jaccard_pred"] = jaccard(a_names, ev_e.loc[r["pred_DisNo"], "admin_names"])
            row["jaccard_ref"] = max(jaccard(a_names, ev_e.loc[x, "admin_names"])
                                     for x in refs if x in ev_e.index)
        rows.append(row)

    err = pd.DataFrame(rows)
    err.to_csv(PROCESSED / "baseline_errors.csv", index=False)

    print("=== Unmatched reference appeals: why was the reference event filtered out? ===")
    un = err[err["outcome"] == "unmatched"]
    print(un["ref_filter_status"].value_counts().to_string())

    print("\n=== Wrong matches ===")
    wr = err[err["outcome"] == "wrong"]
    print("Reference event status:")
    print(wr["ref_filter_status"].value_counts().to_string())
    print(f"\nChosen event starts within the appeal's own record span (+/-30 days): "
          f"{wr['pred_within_appeal_span'].sum()} of {len(wr)}")
    print("  -> possibly another event covered by the same appeal (Brazil-type case)")
    valid = wr.dropna(subset=["jaccard_pred", "jaccard_ref"])
    print(f"\nSpatial criterion (both events have admin names: {len(valid)} cases)")
    print(f"  reference event shares more regions than the chosen one: "
          f"{(valid['jaccard_ref'] > valid['jaccard_pred']).sum()}")
    print(f"  equal: {(valid['jaccard_ref'] == valid['jaccard_pred']).sum()} | "
          f"chosen event shares more: {(valid['jaccard_ref'] < valid['jaccard_pred']).sum()}")

    summary = pd.concat([
        un["ref_filter_status"].value_counts().rename("n").to_frame().assign(outcome="unmatched"),
        wr["ref_filter_status"].value_counts().rename("n").to_frame().assign(outcome="wrong")])
    summary.to_csv(TABLES / "baseline_error_summary.csv")
    print(f"\nSaved to {PROCESSED / 'baseline_errors.csv'}")