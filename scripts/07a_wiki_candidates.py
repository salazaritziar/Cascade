"""
07a_wiki_candidates.py
Find candidate Spanish-language Wikipedia articles for the ROUGE flood appeals
(2016-2023) in Spanish-speaking Latin American countries, for MANUAL selection
before LLM extraction (07b). Brazil (Portuguese) is excluded: the manual selection
and annotation must be done by a reader of the article's language (DECISIONS.md).

For each appeal, the Wikipedia search API is queried in the country's language
(e.g. "inundaciones Colombia 2022", "lluvias Colombia 2022").
The top results are written to a review file. The researcher then fills in the
selection file with the article that describes the same event (or leaves it empty
if none does). Selection criteria are documented in DECISIONS.md.

Inputs:   data/processed/events_rouge.csv, data/processed/glide_reference_pairs.csv
Searches are cached in data/raw/wiki_search/, so a re-run only repeats failed ones.

Outputs:  output/tables/wiki_candidates.csv          (search results)
          data/manual/wiki_selection.xlsx            (workbook to fill in: mark the right
                                                      article with "x"; created once,
                                                      never overwritten)
"""

import json
import re
import time
from pathlib import Path

import pandas as pd
import requests
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

ROOT = Path(__file__).resolve().parents[1]
PROCESSED = ROOT / "data" / "processed"
TABLES = ROOT / "output" / "tables"
MANUAL = ROOT / "data" / "manual"
MANUAL.mkdir(parents=True, exist_ok=True)
WORKBOOK = MANUAL / "wiki_selection.xlsx"
SEARCH_CACHE = ROOT / "data" / "raw" / "wiki_search"
SEARCH_CACHE.mkdir(parents=True, exist_ok=True)

# Wikimedia's API policy asks for a User-Agent with contact information.
# E-mail address:
CONTACT = "salazaritziar20@gmail.com"

API = "https://{lang}.wikipedia.org/w/api.php"
HEADERS = {"User-Agent": f"flood-impact-linkage/0.1 (research pilot; {CONTACT})"}
N_RESULTS = 5
PAUSE_S = 1.5                       # between requests

# Country -> (Wikipedia language, country name in that language)
COUNTRIES = {
    "ARG": ("es", "Argentina"), "BOL": ("es", "Bolivia"),
    "CHL": ("es", "Chile"), "COL": ("es", "Colombia"), "CRI": ("es", "Costa Rica"),
    "CUB": ("es", "Cuba"), "DOM": ("es", "República Dominicana"), "ECU": ("es", "Ecuador"),
    "GTM": ("es", "Guatemala"), "HND": ("es", "Honduras"), "MEX": ("es", "México"),
    "NIC": ("es", "Nicaragua"), "PAN": ("es", "Panamá"), "PER": ("es", "Perú"),
    "PRY": ("es", "Paraguay"), "SLV": ("es", "El Salvador"), "URY": ("es", "Uruguay"),
    "VEN": ("es", "Venezuela"),
}
TERMS = {"es": ["inundaciones", "lluvias"]}


def search(lang, query):
    """Wikipedia search, cached; waits and retries if the API asks to slow down."""
    path = SEARCH_CACHE / (re.sub(r"[^\w\-]+", "_", f"{lang}_{query}") + ".json")
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    params = {"action": "query", "list": "search", "srsearch": query,
              "srlimit": N_RESULTS, "format": "json", "maxlag": 5}
    wait = 10
    for attempt in range(6):
        resp = requests.get(API.format(lang=lang), params=params, headers=HEADERS, timeout=30)
        if resp.status_code in (429, 503):
            wait = float(resp.headers.get("retry-after", wait))
            print(f"    HTTP {resp.status_code}: waiting {wait:.0f}s before retrying", flush=True)
            time.sleep(wait)
            wait = min(wait * 2, 120)
            continue
        if resp.status_code != 200:
            raise requests.HTTPError(f"HTTP {resp.status_code}: {resp.text[:150]}")
        results = resp.json()["query"]["search"]
        path.write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
        time.sleep(PAUSE_S)
        return results
    raise requests.HTTPError("still rate-limited after 6 attempts")


def clean(snippet):
    return re.sub(r"<[^>]+>", "", snippet).replace("&quot;", '"').strip()


def write_workbook(cand, appeals):
    """Excel workbook for manual selection: one row per candidate article.
    Sheet 'candidates': write x in column 'choose' next to the article describing the
    same event (at most one per appeal); add a note in 'match_note'.
    Sheet 'manual_additions': articles found outside the candidate list."""
    wb = Workbook()
    ws = wb.active
    ws.title = "candidates"
    cols = [("appealCode", 12), ("start_date", 11), ("rouge_regions", 34), ("title", 42),
            ("snippet", 60), ("url", 12), ("choose", 8), ("match_note", 28)]
    ws.append([c for c, _ in cols])
    for i, (_, w) in enumerate(cols, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
        ws.cell(1, i).font = Font(bold=True)
    ws.cell(1, 7).fill = ws.cell(1, 8).fill = PatternFill("solid", fgColor="FFF2CC")
    shade = PatternFill("solid", fgColor="EEF3FA")
    order = {a: k for k, a in enumerate(appeals)}
    cand = cand.assign(_o=cand["appealCode"].map(order)).sort_values(["_o", "rank"])
    for k, (code, grp) in enumerate(cand.groupby("_o", sort=True)):
        for _, r in grp.iterrows():
            ws.append([r["appealCode"], str(r["start_date"]),
                       str(r["rouge_regions"]).replace("|", ", "), r["title"], r["snippet"],
                       "open", "", ""])
            row = ws.max_row
            ws.cell(row, 6).hyperlink = r["url"]
            ws.cell(row, 6).font = Font(color="0563C1", underline="single")
            for c in range(1, 9):
                ws.cell(row, c).alignment = Alignment(wrap_text=c in (3, 4, 5), vertical="top")
                if k % 2:
                    ws.cell(row, c).fill = shade
    dv = DataValidation(type="list", formula1='"x"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"G2:G{ws.max_row}")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:H{ws.max_row}"

    ws2 = wb.create_sheet("manual_additions")
    ws2.append(["appealCode", "title", "match_note"])
    for i, w in enumerate([12, 50, 30], start=1):
        ws2.column_dimensions[get_column_letter(i)].width = w
        ws2.cell(1, i).font = Font(bold=True)

    ws3 = wb.create_sheet("instructions")
    for line in [
        "For each appeal (rows of the same colour band), open the candidate articles ('open').",
        "Check date (+/- 1 month of start_date), regions (rouge_regions) and topic (floods / heavy rain).",
        "Write x in 'choose' next to the article describing the same event (max. one per appeal).",
        "Add a note in 'match_note': same event / article covers several events / partial match.",
        "If no candidate fits, leave the appeal without x (you may write 'no article found').",
        "Articles found by searching Wikipedia yourself go in sheet 'manual_additions'.",
        "Save as Excel workbook (.xlsx), same name and folder."]:
        ws3.append([line])
    ws3.column_dimensions["A"].width = 110
    wb.save(WORKBOOK)


if __name__ == "__main__":
    ev = pd.read_csv(PROCESSED / "events_rouge.csv", parse_dates=["start_date"])
    rf = ev[ev["is_flood"] & ev["in_study_period"]].copy()
    rf["iso_list"] = rf["iso3"].fillna("").str.split("|")
    la = rf[rf["iso_list"].apply(lambda l: any(i in COUNTRIES for i in l))].copy()
    ref = pd.read_csv(PROCESSED / "glide_reference_pairs.csv")
    la["has_glide_reference"] = la["event_id"].isin(ref["appealCode"])
    print(f"Flood appeals 2016-2023 in Spanish-speaking Latin America: {len(la)} "
          f"({la['has_glide_reference'].sum()} with a GLIDE reference)")

    rows = []
    for k, (_, a) in enumerate(la.iterrows(), start=1):
        iso = next(i for i in a["iso_list"] if i in COUNTRIES)   # first LatAm country
        lang, name = COUNTRIES[iso]
        year = a["start_date"].year
        print(f"  [{k}/{len(la)}] {a['event_id']} {iso} {year}", flush=True)
        seen = set()
        for term in TERMS[lang]:
            query = f"{term} {name} {year}"
            try:
                results = search(lang, query)
            except requests.RequestException as err:
                print(f"    search failed ({err}): {query}")
                continue
            for rank, r in enumerate(results, start=1):
                if r["title"] in seen:
                    continue
                seen.add(r["title"])
                rows.append({
                    "appealCode": a["event_id"], "iso3": a["iso3"], "lang": lang,
                    "start_date": a["start_date"].date(), "rouge_regions": a["admin_names"],
                    "has_glide_reference": a["has_glide_reference"],
                    "query": query, "rank": rank, "title": r["title"],
                    "snippet": clean(r["snippet"]),
                    "url": f"https://{lang}.wikipedia.org/wiki/{r['title'].replace(' ', '_')}"})

    cand = pd.DataFrame(rows)
    cand.to_csv(TABLES / "wiki_candidates.csv", index=False, encoding="utf-8-sig")
    print(f"\nCandidates: {len(cand)} for {cand['appealCode'].nunique()} appeals "
          f"-> {TABLES / 'wiki_candidates.csv'}")

    if WORKBOOK.exists():
        print(f"Selection workbook already exists, not overwritten: {WORKBOOK}")
    else:
        write_workbook(cand, list(la["event_id"]))
        print(f"Workbook to fill in: {WORKBOOK}")