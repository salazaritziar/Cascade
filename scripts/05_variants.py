"""
05_variants.py
Sensitivity of ROUGE -> EM-DAT linkage to the rule: vary the start-date threshold,
the handling of end dates and the tie-break, and evaluate each variant against the
GLIDE reference pairs (D08) with bootstrap confidence intervals.

Variant dimensions
  start_th : max |start-date difference| in days (30, 60, 90, 180)
  end_mode : "strict"   = ROUGE: |end-date difference| < start_th, rows without end date dropped
             "tolerant" = as strict, but rows without end date are kept
             "ignore"   = end date not used
  tiebreak : "rouge"    = ROUGE: most linked rows, then smallest start-date difference
             "date"     = smallest start-date difference
             "spatial"  = highest Jaccard on admin names (D09), then smallest start-date difference

The ROUGE baseline is (90, strict, rouge) and must reproduce 04_baseline_rouge.py.
Note: all variants are evaluated on the same reference set used to compare them,
so the best variant's scores are optimistic; this is reported as a limitation.

Inputs:   outputs of 02, 03b and 04
Outputs:  output/tables/variants_evaluation.csv, output/figures/variants_precision_recall.png
"""

import importlib.util
from itertools import product
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from rapidfuzz import fuzz

ROOT = Path(__file__).resolve().parents[1]
PROCESSED = ROOT / "data" / "processed"
TABLES = ROOT / "output" / "tables"
FIGURES = ROOT / "output" / "figures"
FIGURES.mkdir(parents=True, exist_ok=True)

spec = importlib.util.spec_from_file_location("b", ROOT / "scripts" / "04_baseline_rouge.py")
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)

START_THS = [30, 60, 90, 180]
END_MODES = ["strict", "tolerant", "ignore"]
TIEBREAKS = ["rouge", "date", "spatial"]
FUZZY_MIN = 90          # rapidfuzz ratio (0-100) above which two region names are the same
N_BOOT = 2000
RNG = np.random.default_rng(42)


# ---------------------------------------------------------------------------
# Spatial similarity (D09): Jaccard on admin names, with approximate name matching
# ---------------------------------------------------------------------------
def to_set(s):
    return set(s.split("|")) if isinstance(s, str) and s else set()


def fuzzy_jaccard(a, c):
    """Jaccard where two names count as equal if their similarity >= FUZZY_MIN."""
    if not a or not c:
        return np.nan
    matched = sum(any(fuzz.ratio(x, y) >= FUZZY_MIN for y in c) for x in a)
    union = len(a) + len(c) - matched
    return matched / union


# ---------------------------------------------------------------------------
# Matching with a given variant
# ---------------------------------------------------------------------------
def candidate_table(appeals):
    """All appeal-row x EM-DAT combinations with same country and compatible hazard."""
    g = b.rouge_grouped(appeals)
    em, _ = b.emdat_long()
    df1 = g.explode("country_iso3").dropna(subset=["country_iso3"])
    m = em.merge(df1, left_on="ISO", right_on="country_iso3", how="inner")
    m = m[[t in hs for t, hs in zip(m["Disaster Type"], m["hazards_reclass"])]].copy()
    m["d_start"] = (m["EM_start"] - m["startDate"]).abs()
    m["d_end"] = (m["EM_end"] - m["endDate"]).abs()

    # Spatial similarity per (appeal, event) pair, computed once
    ev_r = pd.read_csv(PROCESSED / "events_rouge.csv").set_index("event_id")["admin_names"]
    ev_e = pd.read_csv(PROCESSED / "events_emdat.csv").set_index("event_id")["admin_names"]
    pairs = m[["appealCode", "DisNo."]].drop_duplicates()
    pairs["jaccard"] = [fuzzy_jaccard(to_set(ev_r.get(a)), to_set(ev_e.get(d)))
                        for a, d in zip(pairs["appealCode"], pairs["DisNo."])]
    return m.merge(pairs, on=["appealCode", "DisNo."], how="left")


def choose(c, tiebreak):
    if c["DisNo."].nunique() == 1:
        return c["DisNo."].iloc[0]
    if tiebreak == "rouge":
        return b.choose_unique_disno(c)
    per_event = c.groupby("DisNo.").agg(d=("d_start", "min"), j=("jaccard", "max"))
    if tiebreak == "date":
        return per_event["d"].idxmin()
    # spatial: highest Jaccard (missing = -1, i.e. no spatial evidence), then closest date
    per_event["j"] = per_event["j"].fillna(-1)
    return per_event.sort_values(["j", "d"], ascending=[False, True]).index[0]


def run_variant(m, start_th, end_mode, tiebreak):
    th = pd.Timedelta(days=start_th)
    keep = m["d_start"] < th
    if end_mode == "strict":
        keep &= m["d_end"] < th
    elif end_mode == "tolerant":
        keep &= (m["d_end"] < th) | m["d_end"].isna()
    cand = m[keep].rename(columns={"d_start": "date_diff_start"})
    if cand.empty:
        return pd.Series(dtype=object)
    cand = cand.assign(d_start=cand["date_diff_start"])
    return cand.groupby("appealCode")[["DisNo.", "date_diff_start", "d_start", "jaccard"]].apply(
        lambda c: choose(c, tiebreak))


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------
def outcomes(pred, ref_sets):
    out = []
    for code, refs in ref_sets.items():
        p = pred.get(code)
        out.append("unmatched" if p is None or pd.isna(p) else ("correct" if p in refs else "wrong"))
    return np.array(out)


def scores(o):
    ok, wr = (o == "correct").sum(), (o == "wrong").sum()
    precision = ok / (ok + wr) if ok + wr else np.nan
    recall = ok / len(o)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else np.nan
    return precision, recall, f1


def bootstrap_ci(o):
    """95% CI by resampling reference appeals with replacement."""
    boots = np.array([scores(o[RNG.integers(0, len(o), len(o))]) for _ in range(N_BOOT)])
    lo, hi = np.nanpercentile(boots, [2.5, 97.5], axis=0)
    return lo, hi


if __name__ == "__main__":
    ev = pd.read_csv(PROCESSED / "events_rouge.csv")
    appeals = ev.loc[ev["is_flood"] & ev["in_study_period"], "event_id"]
    ref = pd.read_csv(PROCESSED / "glide_reference_pairs.csv")
    ref_sets = ref[ref["appealCode"].isin(appeals)].groupby("appealCode")["DisNo."].apply(set)

    print("Building candidate table (includes fuzzy spatial similarity)...")
    m = candidate_table(appeals)

    rows = []
    for start_th, end_mode, tiebreak in product(START_THS, END_MODES, TIEBREAKS):
        pred = run_variant(m, start_th, end_mode, tiebreak)
        o = outcomes(pred, ref_sets)
        p, r, f = scores(o)
        lo, hi = bootstrap_ci(o)
        rows.append({
            "start_th": start_th, "end_mode": end_mode, "tiebreak": tiebreak,
            "baseline": (start_th, end_mode, tiebreak) == (90, "strict", "rouge"),
            "matched_all": len(pred), "correct": (o == "correct").sum(),
            "wrong": (o == "wrong").sum(), "unmatched": (o == "unmatched").sum(),
            "precision": p, "precision_lo": lo[0], "precision_hi": hi[0],
            "recall": r, "recall_lo": lo[1], "recall_hi": hi[1],
            "f1": f, "f1_lo": lo[2], "f1_hi": hi[2]})

    res = pd.DataFrame(rows).sort_values("f1", ascending=False)
    res.round(3).to_csv(TABLES / "variants_evaluation.csv", index=False)

    base = res[res["baseline"]].iloc[0]
    best = res.iloc[0]
    cols = ["start_th", "end_mode", "tiebreak", "correct", "wrong", "unmatched",
            "precision", "recall", "f1"]
    print(f"\nReference appeals: {len(ref_sets)}")
    print("\n=== Baseline (must match 04_baseline_rouge.py) ===")
    print(base[cols].to_string())
    print("\n=== Top 10 variants by F1 ===")
    print(res[cols].head(10).round(3).to_string(index=False))
    print("\n=== Effect of each dimension, others at baseline values ===")
    one_at_a_time = res[((res["end_mode"] == "strict") & (res["tiebreak"] == "rouge")) |
                        ((res["start_th"] == 90) & (res["tiebreak"] == "rouge")) |
                        ((res["start_th"] == 90) & (res["end_mode"] == "strict"))]
    print(one_at_a_time[cols].round(3).sort_values(cols[:3]).to_string(index=False))
    print(f"\nBest variant: start_th={best['start_th']}, end={best['end_mode']}, "
          f"tiebreak={best['tiebreak']}")
    print(f"  precision {best['precision']:.2f} [{best['precision_lo']:.2f}-{best['precision_hi']:.2f}] "
          f"vs baseline {base['precision']:.2f} [{base['precision_lo']:.2f}-{base['precision_hi']:.2f}]")
    print(f"  recall    {best['recall']:.2f} [{best['recall_lo']:.2f}-{best['recall_hi']:.2f}] "
          f"vs baseline {base['recall']:.2f} [{base['recall_lo']:.2f}-{base['recall_hi']:.2f}]")

    # Figure: precision vs recall for all variants
    fig, ax = plt.subplots(figsize=(7, 5.5))
    markers = {"rouge": "o", "date": "s", "spatial": "^"}
    colors = {"strict": "#4c78a8", "tolerant": "#f58518", "ignore": "#54a24b"}
    for _, r in res.iterrows():
        ax.scatter(r["recall"], r["precision"], marker=markers[r["tiebreak"]],
                   color=colors[r["end_mode"]], s=25 + r["start_th"] / 2, alpha=0.8,
                   edgecolor="black" if r["baseline"] else "none", linewidth=1.5)
    ax.annotate("ROUGE baseline", (base["recall"], base["precision"]),
                xytext=(10, -15), textcoords="offset points", fontsize=9)
    prop = res[(res["start_th"] == 90) & (res["end_mode"] == "tolerant")
               & (res["tiebreak"] == "date")].iloc[0]
    ax.scatter(prop["recall"], prop["precision"], marker="s", s=70,
               facecolor="none", edgecolor="black", linewidth=1.5)
    ax.annotate("proposed variant\n(90 days, tolerant end, date tie-break)",
                (prop["recall"], prop["precision"]), xytext=(-215, 30),
                textcoords="offset points", fontsize=9,
                bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.9),
                arrowprops=dict(arrowstyle="->", lw=0.8))
    for k, v in colors.items():
        ax.scatter([], [], color=v, label=f"end date: {k}")
    for k, v in markers.items():
        ax.scatter([], [], marker=v, color="grey", label=f"tie-break: {k}")
    ax.set_xlabel("Recall (share of reference appeals correctly linked)")
    ax.set_ylabel("Precision (share of links that are correct)")
    ax.set_title("ROUGE to EM-DAT flood linkage: 36 rule variants\n(marker size = start-date threshold, 30 to 180 days)")
    ax.legend(fontsize=8, loc="lower left")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(FIGURES / "variants_precision_recall.png", dpi=200)
    print(f"\nSaved {TABLES / 'variants_evaluation.csv'} and {FIGURES / 'variants_precision_recall.png'}")