"""
06_map.py
Where does the linkage succeed? Share of GLIDE reference appeals correctly linked
to EM-DAT, per country, for the ROUGE code baseline and for the final variant
(90 days, tolerant end date, date tie-break with GADM spatial veto at 30% overlap,
see 05c). Also a summary by EM-DAT region.

Country of an appeal = its ROUGE country/ies (multi-country appeals count in each).
Per-country shares rest on few appeals (often 1-3): the map is descriptive; the
regional table carries the comparison.

Base map: Natural Earth 1:50m admin-0 countries (public domain), downloaded from the
natural-earth-vector GitHub repository on first run and cached in data/raw/.

Inputs:   outputs of 02, 03b, 04, 05, 05c (cached spatial overlay)
Outputs:  output/figures/map_linkage_by_country.png
          output/tables/linkage_by_country.csv, output/tables/linkage_by_region.csv
"""

import importlib.util
from pathlib import Path

import geopandas as gpd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import requests
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.patches import Patch

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
TABLES = ROOT / "output" / "tables"
FIGURES = ROOT / "output" / "figures"

NE_URL = ("https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/"
          "geojson/ne_50m_admin_0_countries.geojson")
NE_FILE = RAW / "ne_50m_admin_0_countries.geojson"

FINAL = (90, "tolerant", "date_veto")      # see 05c_spatial_gadm.py

# Sequential blue ramp, 4 ordered classes (light -> dark = low -> high share)
BINS = [0, 0.25, 0.50, 0.75, 1.0001]
CLASS_LABELS = ["0-25%", "25-50%", "50-75%", "75-100%"]
BLUES = ["#84b9f3", "#338ced", "#1b64be", "#0e3d7e"]
NO_REF = "#d9d9d9"        # ROUGE flood appeals, but none with a GLIDE reference
NO_APPEAL = "#f2f2f2"     # no ROUGE flood appeal 2016-2023
EDGE = "#ffffff"

def load_script(name, alias):
    spec = importlib.util.spec_from_file_location(alias, ROOT / "scripts" / name)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


v = load_script("05_variants.py", "v")
c = load_script("05c_spatial_gadm.py", "c")


def load_world():
    if not NE_FILE.exists():
        print("Downloading Natural Earth countries (first run only)...")
        resp = requests.get(NE_URL, timeout=120)
        resp.raise_for_status()
        NE_FILE.write_bytes(resp.content)
    w = gpd.read_file(NE_FILE)
    # ISO_A3 is -99 for some countries (e.g. France, Norway): use the 'EH' field, then ADM0_A3
    w["iso3"] = w["ISO_A3_EH"].where(w["ISO_A3_EH"] != "-99", w["ADM0_A3"])
    w.loc[w["ADM0_A3"] == "KOS", "iso3"] = "XKX"          # Kosovo code used by EM-DAT/IFRC
    return w[w["ADM0_A3"] != "ATA"][["iso3", "NAME", "geometry"]]   # drop Antarctica


def per_appeal_outcomes(pred, ref_sets):
    return {a: ("unmatched" if pd.isna(pred.get(a)) else
                ("correct" if pred.get(a) in refs else "wrong"))
            for a, refs in ref_sets.items()}


if __name__ == "__main__":
    ev = pd.read_csv(PROCESSED / "events_rouge.csv")
    rf = ev[ev["is_flood"] & ev["in_study_period"]][["event_id", "iso3"]].copy()
    rf["iso3"] = rf["iso3"].fillna("").str.split("|")
    rf = rf.explode("iso3")
    rf = rf[rf["iso3"] != ""]

    ref = pd.read_csv(PROCESSED / "glide_reference_pairs.csv")
    ref_sets = ref[ref["appealCode"].isin(rf["event_id"])].groupby("appealCode")["DisNo."].apply(set)

    # Outcomes: baseline from 04, final variant recomputed with the functions of 05 and 05c
    base = pd.read_csv(PROCESSED / "baseline_matches.csv").set_index("appealCode")["outcome"]
    appeals = rf["event_id"].unique()
    m = v.candidate_table(appeals)
    hits = c.rouge_footprints(set(appeals))                 # uses the cached overlay of 05c
    rouge_g = c.footprints(hits, c.MAIN_TH)
    emdat_g = pd.read_csv(PROCESSED / "emdat_event_gadm1.csv", index_col=0)["gadm1"]
    m["jaccard"] = [c.jaccard_codes(rouge_g.get(a), emdat_g.get(d))
                    for a, d in zip(m["appealCode"], m["DisNo."])]
    prop = per_appeal_outcomes(c.run(m, *FINAL), ref_sets)

    rf["has_ref"] = rf["event_id"].isin(ref_sets.index)
    rf["baseline_correct"] = rf["event_id"].map(base).eq("correct")
    rf["final_correct"] = rf["event_id"].map(prop).eq("correct")

    # Per country
    r = rf[rf["has_ref"]]
    by_country = (rf.groupby("iso3").agg(flood_appeals=("event_id", "nunique"))
                  .join(r.groupby("iso3").agg(reference_appeals=("event_id", "nunique"),
                                              baseline_correct=("baseline_correct", "sum"),
                                              final_correct=("final_correct", "sum"))))
    by_country = by_country.fillna(0).astype(int)
    for k in ["baseline", "final"]:
        by_country[f"{k}_share"] = (by_country[f"{k}_correct"] /
                                    by_country["reference_appeals"].replace(0, np.nan))
    by_country.round(3).to_csv(TABLES / "linkage_by_country.csv")

    # Per EM-DAT region (more robust than per country)
    emdat = pd.read_excel(RAW / "emdat_floods.xlsx", usecols=["ISO", "Region"]).drop_duplicates("ISO")
    r = r.merge(emdat, left_on="iso3", right_on="ISO", how="left")
    by_region = r.groupby("Region").agg(reference_appeals=("event_id", "nunique"),
                                        baseline_correct=("baseline_correct", "sum"),
                                        final_correct=("final_correct", "sum"))
    by_region.loc["All"] = [len(ref_sets),
                            sum(base.get(a) == "correct" for a in ref_sets.index),
                            sum(prop[a] == "correct" for a in ref_sets.index)]
    for k in ["baseline", "final"]:
        by_region[f"{k}_share"] = by_region[f"{k}_correct"] / by_region["reference_appeals"]
    by_region.round(3).to_csv(TABLES / "linkage_by_region.csv")

    # Map
    world = load_world().merge(by_country.reset_index(), on="iso3", how="left")
    cmap = ListedColormap(BLUES)
    norm = BoundaryNorm(BINS, cmap.N)
    fig, axes = plt.subplots(2, 1, figsize=(10, 10.5))
    titles = {"baseline": "ROUGE code implementation (baseline)",
              "final": "Final variant (90 days, tolerant end date, date tie-break + spatial veto)"}
    for ax, k in zip(axes, ["baseline", "final"]):
        n_ok = by_country[f"{k}_correct"].sum()
        world.plot(ax=ax, color=NO_APPEAL, edgecolor=EDGE, linewidth=0.3)
        world[world["flood_appeals"] > 0].plot(ax=ax, color=NO_REF, edgecolor=EDGE, linewidth=0.3)
        has = world[world["reference_appeals"] > 0]
        has.plot(ax=ax, column=f"{k}_share", cmap=cmap, norm=norm, edgecolor=EDGE, linewidth=0.3)
        share_all = by_region.loc["All", f"{k}_share"]
        ax.set_title(f"{titles[k]}\n{share_all:.0%} of {len(ref_sets)} reference appeals correctly linked",
                     fontsize=11, loc="left")
        ax.set_xlim(-170, 180)
        ax.set_ylim(-58, 84)
        ax.set_axis_off()

    handles = [Patch(facecolor=c, edgecolor="#bbbbbb", label=l) for c, l in zip(BLUES, CLASS_LABELS)]
    handles += [Patch(facecolor=NO_REF, edgecolor="#bbbbbb", label="flood appeals, no GLIDE reference"),
                Patch(facecolor=NO_APPEAL, edgecolor="#bbbbbb", label="no ROUGE flood appeal")]
    fig.legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, 0.025), ncol=3, fontsize=9, frameon=False,
               title="Share of GLIDE reference appeals correctly linked to EM-DAT, per country",
               title_fontsize=9)
    fig.text(0.01, 0.005, "ROUGE flood appeals 2016-2023. Most countries have 1-3 reference appeals; "
             "small island states are not visible at this scale. Base map: Natural Earth.",
             fontsize=7.5, color="#555555")
    fig.tight_layout(rect=(0, 0.1, 1, 1))
    fig.savefig(FIGURES / "map_linkage_by_country.png", dpi=200)

    # Report
    cmp = by_country[by_country["reference_appeals"] > 0]
    print(f"Countries with ROUGE flood appeals: {(by_country['flood_appeals'] > 0).sum()} | "
          f"with GLIDE reference appeals: {len(cmp)}")
    print(f"  reference appeals per country: median {cmp['reference_appeals'].median():.0f}, "
          f"max {cmp['reference_appeals'].max()} ({cmp['reference_appeals'].idxmax()})")
    print(f"  countries where the final variant links more appeals correctly: "
          f"{(cmp['final_correct'] > cmp['baseline_correct']).sum()} | same: "
          f"{(cmp['final_correct'] == cmp['baseline_correct']).sum()} | fewer: "
          f"{(cmp['final_correct'] < cmp['baseline_correct']).sum()}")
    print("\n=== By EM-DAT region ===")
    print(by_region.round(2).to_string())
    worst = cmp.assign(missed=cmp["reference_appeals"] - cmp["final_correct"]) \
               .sort_values("missed", ascending=False).head(5)
    print("\nCountries with most reference appeals still not correctly linked (final variant):")
    print(worst[["reference_appeals", "baseline_correct", "final_correct"]].to_string())
    print(f"\nSaved {FIGURES / 'map_linkage_by_country.png'}")