"""
05b_rouge_rule.py
Evaluate the ROUGE -> EM-DAT linkage method as published in the ROUGE data
descriptor (Technical Validation, "Comparison with external data"), for transparency.
This is not the baseline: the baseline (04, 05) reproduces the public ROUGE code
implementation, which differs from the published method description (D07).

Published method:
  1. EM-DAT events in the same country and the same year as the ROUGE appeal
  2. keep events whose Disaster Type matches the dominant hazard (Flood here)
  3. if several remain, the one whose EM-DAT entry date is closest to the
     ROUGE report date (one-to-one)

The published description does not specify which "year" is meant, so two readings
are evaluated:
  - event start year (main reading)
  - report year (alternative reading)

Inputs:   data/raw/emdat_floods.xlsx, data/processed/events_rouge.csv,
          data/processed/glide_reference_pairs.csv,
          output/tables/variants_evaluation.csv (from 05, for comparison)
Output:   output/tables/rouge_published_method_evaluation.csv
"""

import importlib.util
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
TABLES = ROOT / "output" / "tables"

# Reuse the evaluation functions of 05 (same metrics, same bootstrap)
spec = importlib.util.spec_from_file_location("v", ROOT / "scripts" / "05_variants.py")
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)


def published_method(rf, emdat, year_from):
    """year_from: 'start' (event start year) or 'report' (report year)."""
    pred = {}
    for _, r in rf.iterrows():
        isos = r["iso3"].split("|") if isinstance(r["iso3"], str) else []
        year = r["start_date"].year if year_from == "start" else r["report_date"].year
        c = emdat[emdat["ISO"].isin(isos) & (emdat["Start Year"] == year)]
        if len(c):
            closest = (c["Entry Date"] - r["report_date"]).abs().idxmin()
            pred[r["event_id"]] = c.loc[closest, "DisNo."]
    return pd.Series(pred, dtype=object)


if __name__ == "__main__":
    ev = pd.read_csv(PROCESSED / "events_rouge.csv", parse_dates=["start_date", "report_date"])
    rf = ev[ev["is_flood"] & ev["in_study_period"]]

    emdat = pd.read_excel(RAW / "emdat_floods.xlsx")
    if "Disaster Type" in emdat.columns:                 # all-hazards export
        emdat = emdat[emdat["Disaster Type"] == "Flood"]
    emdat["Entry Date"] = pd.to_datetime(emdat["Entry Date"], errors="coerce")

    ref = pd.read_csv(PROCESSED / "glide_reference_pairs.csv")
    ref_sets = ref[ref["appealCode"].isin(rf["event_id"])].groupby("appealCode")["DisNo."].apply(set)

    rows = []
    for year_from, label in [("start", "ROUGE published method (event start year)"),
                             ("report", "ROUGE published method (report year)")]:
        pred = published_method(rf, emdat, year_from)
        o = v.outcomes(pred, ref_sets)
        p, r, f = v.scores(o)
        lo, hi = v.bootstrap_ci(o)
        rows.append({"rule": label, "matched_all": len(pred),
                     "correct": (o == "correct").sum(), "wrong": (o == "wrong").sum(),
                     "unmatched": (o == "unmatched").sum(),
                     "precision": p, "precision_lo": lo[0], "precision_hi": hi[0],
                     "recall": r, "recall_lo": lo[1], "recall_hi": hi[1], "f1": f})

    # Add the code baseline and the proposed variant from 05, for comparison
    var = pd.read_csv(TABLES / "variants_evaluation.csv")
    for (th, end, tb), label in [((90, "strict", "rouge"), "ROUGE code implementation (baseline)"),
                                 ((90, "tolerant", "date"), "Proposed variant")]:
        x = var[(var["start_th"] == th) & (var["end_mode"] == end) & (var["tiebreak"] == tb)].iloc[0]
        rows.append({"rule": label, **{k: x[k] for k in
                     ["matched_all", "correct", "wrong", "unmatched", "precision", "precision_lo",
                      "precision_hi", "recall", "recall_lo", "recall_hi", "f1"]}})

    out = pd.DataFrame(rows)
    out.round(3).to_csv(TABLES / "rouge_published_method_evaluation.csv", index=False)

    print(f"Reference appeals: {len(ref_sets)}\n")
    for _, x in out.iterrows():
        print(f"{x['rule']}")
        print(f"   correct {int(x['correct'])} | wrong {int(x['wrong'])} | unmatched {int(x['unmatched'])}")
        print(f"   precision {x['precision']:.2f} [{x['precision_lo']:.2f}-{x['precision_hi']:.2f}]"
              f" | recall {x['recall']:.2f} [{x['recall_lo']:.2f}-{x['recall_hi']:.2f}]\n")
    print(f"Saved {TABLES / 'rouge_published_method_evaluation.csv'}")