"""
03b_glide_reports.py
Extract GLIDE numbers from the IFRC report PDFs linked in ROUGE (`reportLink`),
to enlarge the GLIDE reference set (D08). IFRC GO's GLIDE field is rarely filled.

1. Downloads the report of each ROUGE flood appeal (2016-2023) and caches it.
2. Reads the first two pages and extracts GLIDE numbers (cover field "Glide N°").
3. Combines them with the IFRC GO GLIDEs (03_glide_ifrc.py) and rebuilds the
   reference pairs with EM-DAT (same GLIDE and same country).

Inputs:   data/raw/rouge.csv, data/processed/events_rouge.csv,
          data/processed/events_emdat.csv, data/processed/appeal_glide.csv
Outputs:  data/raw/ifrc_reports/<appealCode>.pdf      (cache)
          data/processed/appeal_glide_reports.csv     (GLID extracted from reports)
          data/processed/glide_reference_pairs.csv    (overwritten: combined sources)
"""

import re
import time
from pathlib import Path

import pandas as pd
import requests
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
REPORTS = RAW / "ifrc_reports"
REPORTS.mkdir(parents=True, exist_ok=True)

GLIDE_RE = re.compile(r"[A-Z]{2}-\d{4}-\d{6}")
HEADERS = {"User-Agent": "Mozilla/5.0 (research project; flood-impact-linkage)"}


# ---------------------------------------------------------------------------
# Download and extraction
# ---------------------------------------------------------------------------
def download_report(code, url):
    """Download one report PDF (cached). Returns a status string."""
    path = REPORTS / f"{code}.pdf"
    if path.exists() and path.stat().st_size > 0:
        return "cached"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=60)
        resp.raise_for_status()
    except requests.RequestException as err:
        return f"download_error: {type(err).__name__}"
    if not resp.content.startswith(b"%PDF"):
        return "not_pdf"
    path.write_bytes(resp.content)
    time.sleep(0.5)                      # be polite to the IFRC servers
    return "downloaded"


def extract_glides(path, n_pages=2):
    """GLIDE numbers found in the first pages, core form 'XX-YYYY-NNNNNN'."""
    try:
        reader = PdfReader(path)
        text = " ".join((p.extract_text() or "") for p in reader.pages[:n_pages])
    except Exception as err:             # corrupted or unreadable PDF
        return None, f"read_error: {type(err).__name__}"
    glides = sorted(set(GLIDE_RE.findall(text.upper())))
    return glides, ("ok" if glides else "no_glide")


# ---------------------------------------------------------------------------
# Reference pairs (same logic as in 03_glide_ifrc.py)
# ---------------------------------------------------------------------------
def split(s):
    return set(s.split("|")) if isinstance(s, str) and s else set()


def build_reference_pairs(appeal_glide, rf, emdat):
    a = rf[["event_id", "iso3"]].rename(columns={"event_id": "appealCode", "iso3": "rouge_iso3"})
    a = a.merge(appeal_glide, on="appealCode", how="inner")
    e = emdat[["event_id", "iso3", "glide"]].rename(
        columns={"event_id": "DisNo.", "iso3": "emdat_iso3", "glide": "emdat_glide"})
    e["glide"] = e["emdat_glide"].apply(lambda s: sorted(split(s)))
    e = e.explode("glide").dropna(subset=["glide"])
    pairs = a.merge(e, on="glide", how="inner")
    keep = [bool(split(r) & {c}) for r, c in zip(pairs["rouge_iso3"], pairs["emdat_iso3"])]
    return (pairs[keep][["appealCode", "DisNo.", "glide", "glide_source", "rouge_iso3", "emdat_iso3"]]
            .drop_duplicates(["appealCode", "DisNo."]))


# ---------------------------------------------------------------------------
# Run and report
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    rouge = pd.read_csv(PROCESSED / "events_rouge.csv", parse_dates=["start_date"])
    emdat = pd.read_csv(PROCESSED / "events_emdat.csv")
    rf = rouge[rouge["is_flood"] & rouge["in_study_period"]]

    links = (pd.read_csv(RAW / "rouge.csv", usecols=["appealCode", "reportLink"], low_memory=False)
             .drop_duplicates("appealCode").set_index("appealCode")["reportLink"])

    rows = []
    for i, code in enumerate(rf["event_id"], start=1):
        url = links.get(code)
        status = download_report(code, url) if isinstance(url, str) else "no_link"
        glides, read_status = (None, status)
        if status in ("cached", "downloaded"):
            glides, read_status = extract_glides(REPORTS / f"{code}.pdf")
        rows.append({"appealCode": code, "reportLink": url,
                     "glide": "|".join(glides) if glides else "",
                     "n_glide": len(glides) if glides else 0,
                     "status": read_status})
        if i % 25 == 0 or i == len(rf):
            print(f"  processed {i} / {len(rf)} reports")

    rep = pd.DataFrame(rows)
    rep.to_csv(PROCESSED / "appeal_glide_reports.csv", index=False)

    # Combine report GLIDEs with IFRC GO GLIDEs
    from_reports = rep.assign(glide=rep["glide"].str.split("|")).explode("glide")
    from_reports = from_reports[from_reports["glide"] != ""][["appealCode", "glide"]]
    from_reports["glide_source"] = "report"
    go = pd.read_csv(PROCESSED / "appeal_glide.csv").dropna(subset=["glide"])[["appealCode", "glide"]]
    go["glide_source"] = "ifrc_go"
    combined = (pd.concat([from_reports, go])
                .groupby(["appealCode", "glide"])["glide_source"]
                .apply(lambda s: "|".join(sorted(set(s)))).reset_index())

    pairs = build_reference_pairs(combined, rf, emdat)
    pairs.to_csv(PROCESSED / "glide_reference_pairs.csv", index=False)

    print("\n=== Reports ===")
    print(rep["status"].value_counts().to_string())
    print(f"Appeals with >1 GLIDE on the cover: {(rep['n_glide'] > 1).sum()}")

    print("\n=== GLIDE coverage, ROUGE flood appeals 2016-2023 ===")
    print(f"Total appeals: {len(rf)}")
    print(f"  GLIDE from reports: {from_reports['appealCode'].nunique()}")
    print(f"  GLIDE from IFRC GO: {go[go['appealCode'].isin(rf['event_id'])]['appealCode'].nunique()}")
    print(f"  GLIDE from either:  {combined[combined['appealCode'].isin(rf['event_id'])]['appealCode'].nunique()}")
    print(f"  reference pairs with EM-DAT (same GLIDE and country): {len(pairs)} "
          f"covering {pairs['appealCode'].nunique()} appeals  <- reference set")
    n_per_appeal = pairs.groupby("appealCode").size()
    print(f"  appeals linked to >1 EM-DAT event: {(n_per_appeal > 1).sum()}")
    print(f"\nSaved to {PROCESSED}")