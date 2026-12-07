# Linking disaster impact databases: ROUGE–EM-DAT flood matching

Code for the report *Linking disaster impact databases: a reproducibility and sensitivity analysis of ROUGE–EM-DAT flood matching* (Itziar Salazar Caballero, December 2026).

The project asks how sensitive flood event linkage between [ROUGE](https://doi.org/10.1038/s41597-026-08159-2) and [EM-DAT](https://www.emdat.be) is to the linkage rule, and whether spatio-temporal harmonisation makes it more reliable. It:

1. builds an independent reference set of 199 ROUGE flood appeals (2016–2023) from GLIDE numbers printed on IFRC report covers;
2. reproduces the ROUGE–EM-DAT linkage, both as implemented in the ROUGE code and as described in the publication;
3. decomposes the linkage errors (end dates, tie-break, appeals spanning several events);
4. tests 36 rule variants and a spatial criterion in a common GADM level-1 framework;
5. runs a small pilot of LLM impact extraction from Spanish-language Wikipedia.

Main result: the implemented rule reaches precision 0.81 and recall 0.68 on the reference set; two changes in date handling and a GADM-based spatial veto raise them to 0.90 and 0.87.

Methodological choices and their reasons are listed in [`DECISIONS.md`](DECISIONS.md).

---

## Repository structure

```
Cascade/
├── scripts/            numbered scripts, run in order (see below)
├── data/
│   ├── raw/            raw data and download caches (not in the repository)
│   ├── processed/      intermediate files created by the scripts (not in the repository)
│   └── manual/         manual Wikipedia selection and annotation (in the repository)
├── output/
│   ├── tables/         result tables (CSV)
│   └── figures/        figures of the report
├── DECISIONS.md        decision log
├── requirements.txt
└── .env                API key and settings (never committed; see below)
```

## Installation

```bash
git clone https://github.com/salazaritziar/Cascade.git
cd Cascade
python -m venv .venv
# Windows:  .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
python -m pip install -r requirements.txt
```

## Data

Raw data are **not redistributed**, in line with the EM-DAT terms of use and the ROUGE and GADM licences. Place them in `data/raw/` as follows.

| File | Source | How to obtain it |
|---|---|---|
| `data/raw/rouge.csv` | ROUGE database, version v080726 (Hasbini et al., 2026) | Download the CSV from the data repository linked in the ROUGE article. |
| `data/raw/rouge_parquet/*.parquet` | ROUGE, GeoParquet files with geometries (one per continent) | Same repository as above. Needed only for the spatial step (`05c`). |
| `data/raw/emdat_floods.xlsx` | EM-DAT, CRED/UCLouvain | Free account at [emdat.be](https://www.emdat.be). Export natural hazards, type **Flood**, start years **2015–2025**. The report uses the export of 26 November 2026. |

Downloaded automatically on first run and cached in `data/raw/`:

- IFRC GO events (`ifrc_go_events.json`) and IFRC report PDFs (`ifrc_reports/`), used for the GLIDE numbers;
- GADM 4.1 level-1 boundaries (`gadm/gadm41_<ISO>_1.json`), from geodata.ucdavis.edu;
- Natural Earth country boundaries, for the map;
- Wikipedia search results and articles (`wiki_search/`, `wikipedia/`).

Delete a cache to download it again.

## Settings for the LLM pilot (`.env`)

Scripts `07a` and `07b` read their settings from a `.env` file in the project root. Create it with three lines:

```
GROQ_API_KEY=your_key_here
GROQ_MODEL=openai/gpt-oss-120b
WIKI_CONTACT=your_email@example.com
```

- `GROQ_API_KEY`: a free key from [console.groq.com](https://console.groq.com).
- `WIKI_CONTACT`: a contact address sent in the User-Agent, as Wikipedia's API policy requires.

`.env` is listed in `.gitignore`. Never commit it or paste the key anywhere.

## How to run

Run the scripts from the project root, in this order:

| Step | Script | What it does | Main outputs |
|---|---|---|---|
| 1 | `02_harmonise.py` | One row per ROUGE appeal and per EM-DAT event; flood appeals, dates, study period | `data/processed/events_rouge.csv`, `events_emdat.csv` |
| 2 | `03_glide_ifrc.py` | GLIDE numbers from the IFRC GO API | `data/processed/appeal_glide.csv` |
| 3 | `03b_glide_reports.py` | GLIDE numbers from report covers; reference set | `data/processed/glide_reference_pairs.csv` |
| 4 | `04_baseline_rouge.py` | ROUGE rule as implemented in the code (baseline) | `output/tables/baseline_evaluation.csv` |
| 5 | `04b_error_analysis.py` | Causes of baseline failures | `output/tables/baseline_error_summary.csv` |
| 6 | `05_variants.py` | 36 rule variants | `output/tables/variants_evaluation.csv`, `output/figures/variants_precision_recall.png` |
| 7 | `05b_rouge_rule.py` | ROUGE published method description | `output/tables/rouge_published_method_evaluation.csv` |
| 8 | `05c_spatial_gadm.py` | GADM level-1 framework and spatial veto | `output/tables/variants_spatial_gadm.csv` |
| 9 | `06_map.py` | Linkage by country and region, baseline vs final | `output/figures/map_linkage_by_country.png`, `output/tables/linkage_by_region.csv` |
| 10 | `07a_wiki_candidates.py` | Candidate Spanish Wikipedia articles | `data/manual/wiki_selection.xlsx` |
| — | *manual step* | Mark the selected articles with `x` in `wiki_selection.xlsx` | |
| 11 | `07b_llm_extraction.py` | LLM extraction, validation and comparison | `output/tables/llm_validation.csv`, `llm_source_comparison.csv` |

Example:

```bash
python scripts/02_harmonise.py
```

Notes:

- `05c_spatial_gadm.py` downloads GADM for 86 countries and runs a spatial join; the first run takes several minutes and prints its progress. Later runs use the cache.
- The manual files in `data/manual/` (article selection and blind annotation) are included, so step 11 can be reproduced without repeating the manual work.

## Report figures and tables

| In the report | File |
|---|---|
| Table 2, linkage rules | `variants_evaluation.csv`, `rouge_published_method_evaluation.csv`, `variants_spatial_gadm.csv` |
| Table 3, causes of failures | `baseline_error_summary.csv` |
| Table 4, results by region | `linkage_by_region.csv` |
| Figure 1, rule variants | `variants_precision_recall.png` |
| Figure 2, map | `map_linkage_by_country.png` |

## References

- Hasbini, L., Severino, L. G., Madruga de Brito, M. et al. (2026). ROUGE: a database of disaster impacts in the Global South using Red Cross reports and Large Language Models. *Scientific Data* (in press). https://doi.org/10.1038/s41597-026-08159-2
- Li, N., Thiery, W., Zahra, S., Madruga de Brito, M. et al. (2026). Wikimpacts 1.0: a new global climate impact database based on automated information extraction from Wikipedia. *Natural Hazards and Earth System Sciences*, 26, 2609–2636. https://doi.org/10.5194/nhess-26-2609-2026
- CRED / UCLouvain. EM-DAT, the International Disaster Database. https://www.emdat.be
- GADM, Database of Global Administrative Areas, version 4.1. https://gadm.org
- GLIDE, GLobal IDEntifier Number. https://glidenumber.net

## Author

Itziar Salazar Caballero. MSc Statistics and Operations Research (UPC-UB).
