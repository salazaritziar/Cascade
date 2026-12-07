# Decision log

This file records the methodological decisions taken in this project, why they were taken, and what they change. It accompanies the report *Linking disaster impact databases: a reproducibility and sensitivity analysis of ROUGE–EM-DAT flood matching* (Salazar Caballero, December 2026). Section numbers refer to that report.

Each entry gives the decision, the reason, and the script where it is implemented.

---

## 1. Scope and data

**D1. Hazard: floods only.**
Floods are the most frequent hazard in ROUGE and in EM-DAT, which gives enough cases to evaluate linkage, and they keep the analysis small enough to explain. Other hazards are left for future work. (`02_harmonise.py`)

**D2. Study period: events starting in 2016–2023.**
ROUGE starts in 2016. 2024–2025 are excluded because of reporting lags: ROUGE uses the latest available report for each appeal, which for recent appeals may not yet be the final one, and EM-DAT completes the records of recent events later. (`02_harmonise.py`)

**D3. Select by event start date, not by report date.**
For flood appeals, the median gap between the start of the event and the date of the report is about 10 months, so filtering by report date would move many events to the wrong year. (`02_harmonise.py`)

**D4. Three-month buffer for EM-DAT candidates.**
The study set has 1,374 EM-DAT floods starting in 2016–2023, but candidates are drawn from 1,439 floods, including a three-month buffer, so that appeals close to the edges of the period can still be matched. The EM-DAT export covers floods from 2015 to 2025 (1,796 events). (`02_harmonise.py`, `04_baseline_rouge.py`)

**D5. Definition of a flood appeal: flood is the dominant hazard.**
An appeal is a flood appeal when flood is the hazard with the most impact records, following the dominant-hazard definition of Hasbini et al. (2026). This gives 433 of 776 appeals, 49 of them through a tie with another hazard. Ties are flagged (`dominant_hazard_tie`) and kept. (`02_harmonise.py`)

**D6. One row per appeal, maximum value per impact subtype.**
ROUGE records are aggregated to one row per appeal, keeping the maximum value for each impact subtype, as recommended in the ROUGE usage notes (successive mentions of the same impact may duplicate each other, so values are not summed). Note: ROUGE's `impactType` has 3 main types; the aggregation is by `impactSubtype` (20 categories). (`02_harmonise.py`)

**D7. Spatial references as given by each source.**
ROUGE locates impacts with GAUL polygons for ADMIN1–2 and Natural Earth polygons for ADMIN0. EM-DAT gives GAUL and GADM administrative codes. (`05c_spatial_gadm.py`)

**D8. Raw data are not redistributed.**
EM-DAT terms of use and the ROUGE and GADM licences do not allow redistribution. `data/` is excluded in `.gitignore`, except `data/manual/`, which holds the manual Wikipedia selection and annotation files. The README explains how to obtain the raw data.

---

## 2. Reference set (Section 3.1)

**D9. Reference pairs from GLIDE numbers.**
GLIDE numbers are the only identifier shared by IFRC reports and EM-DAT (`External IDs`, 26.7% of floods). A reference pair is a ROUGE appeal and an EM-DAT event that share a GLIDE number and at least one country; the country condition is needed because one GLIDE number can cover several countries, while EM-DAT has one row per country.

**D10. GLIDE numbers read from report covers, not only from IFRC GO.**
The IFRC GO API (`/api/v2/event/`) gave GLIDE numbers for only 26 appeals. Reading pages 1–2 of each report PDF (`reportLink`) with the pattern `[A-Z]{2}-\d{4}-\d{6}` gives 267 of 304 (88%), including all 26 from GO. Result: 211 pairs covering 199 appeals. (`03_glide_ifrc.py`, `03b_glide_reports.py`)

**D11. Appeals with several reference events.**
Twelve appeals are linked to more than one EM-DAT event. Such an appeal counts as correctly linked when the rule selects any of its reference events.

---

## 3. Baseline and evaluation (Sections 3.2–3.3)

**D12. Baseline = the rule as implemented in the ROUGE code.**
We reproduce the function `matching_emdat` from the ROUGE repository: same country; EM-DAT disaster type in the appeal's hazard list; start and end dates within 90 days; missing month or day set to 1; tie-break by the number of linked impact records, then by the closest start date. (`04_baseline_rouge.py`)

**D13. The published method description is also evaluated.**
The procedure described in Hasbini et al. (2026) differs from the code: same country and year, dominant hazard, closest EM-DAT entry date to the report date. As the description does not say which year is meant, we use the event start year and report the report year as an alternative. In the code and outputs it is called "published method", never "paper text". (`05b_rouge_rule.py` → `rouge_published_method_evaluation.csv`)

**D14. Metrics: precision, recall and F1 with bootstrap intervals.**
Precision = correct / (correct + wrong); recall = correct / reference appeals; F1 = harmonic mean. 95% intervals from 2,000 bootstrap resamples of the reference appeals. (`04_baseline_rouge.py`, `05_variants.py`)

---

## 4. Error analysis (Section 3.4)

**D15. Trace each failure to the first condition that removed the reference event.**
Unmatched appeals are classified by the first failing condition (country, hazard, start date, end date, missing end date); wrong links by whether the reference event was a candidate and whether the chosen event falls within the appeal's own date span (±30 days). (`04b_error_analysis.py`)

**D16. Multi-event appeals flagged when impact records start more than 90 days apart.**
59 of 304 appeals (19%). Example: MDRBR010 (Brazil) groups at least four floods. (`04b_error_analysis.py`)

**D17. Meaning of ROUGE end dates checked in the IFRC reports.**
Three appeals with end-date failures were checked against their reports:
- MDRDO009: ROUGE end date 2018-06-30 = the operation end date on the report cover.
- MDRYE007: ROUGE end date 2019-08-15 ≠ operation end (31 March 2020); it matches later floods in August 2019 reported in the same appeal.
- MDRZM015: PDF not readable online; to be checked in `data/raw/ifrc_reports/`.

Conclusion stated in the report: ROUGE end dates mark either the end of the operation or a later flood in the same appeal, not the end of the original event. This agrees with Hasbini et al. (2026), whose manual annotation shows that end dates are often missing from the reports themselves.

---

## 5. Rule variants (Section 3.5)

**D18. 36 variants from three components.**
Start-date threshold (30, 60, 90, 180 days) × end-date handling (strict, tolerant, ignored) × tie-break (ROUGE, closest start date, spatial). (`05_variants.py` → `variants_evaluation.csv`, `variants_precision_recall.png`)

**D19. The proposed variant is chosen by principle, not by the highest F1.**
Proposed: 90 days, tolerant end date, date tie-break (F1 0.878). The best F1 (180 days, end date ignored, 0.879) is practically equal, but the proposed variant changes the baseline less and avoids a six-month window. Choosing the maximum would add selection bias.

**D20. The scores are acknowledged as optimistic.**
The same reference set is used to compare and to evaluate the variants. This is limited by choosing the variant from the error analysis and by checking stability across thresholds; independent validation remains future work.

---

## 6. Common spatial framework (Section 3.6)

**D21. Region names abandoned; GADM 4.1 level 1 used instead.**
A first attempt compared region names (Jaccard on names), but it mixed ADMIN2 (ROUGE) with ADMIN1 (EM-DAT) and was of little use. Both sources are expressed as GADM 4.1 provinces. (`05c_spatial_gadm.py`)

**D22. Spatial join with an area-share threshold of 30%.**
Each ROUGE sub-national polygon is assigned to the GADM provinces covering at least 30% of its area, computed in EPSG:6933 (equal-area). 10% and 50% are used as sensitivity tests (173, 174 and 175 correct links). Polygons are simplified at 500 m and only invalid geometries are repaired; results are cached in `rouge_gadm1_overlaps.csv`. Country-level records carry no spatial information and are not used.

**D23. Spatial criterion used as a veto.**
As the main tie-break it is less precise than dates (precision 0.86). As a veto (discard candidates sharing no province when both sides have spatial information, then choose the closest start date), it gives the final variant: precision 0.90, recall 0.87. (`05c_spatial_gadm.py` → `variants_spatial_gadm.csv`; `06_map.py` uses `FINAL = (90, "tolerant", "date_veto")`)

---

## 7. LLM extraction pilot (Section 3.7)

**D24. Spanish-language Wikipedia, Spanish-speaking countries only.**
Brazil is excluded from the LLM pilot (not from the linkage analysis) so that article selection and validation are done by a reader of the article's language. 46 appeals. (`07a_wiki_candidates.py`)

**D25. Manual article selection.**
An article is accepted when the event started within about one month of the appeal, the regions overlap and the topic is floods or heavy rain. Matches are labelled *same event*, *covers several events* or *partial match*. The Honduras 2017 selection (MDRHN011, "El Niño costero de 2017") was discarded after reading because it covers Peru and Ecuador. Result: 10 articles. Selections are stored in `data/manual/wiki_selection.xlsx`.

**D26. Model: gpt-oss-120b through Groq.**
The Llama 4 Scout model used to build ROUGE is no longer served by Groq. Temperature 0, fixed output schema validated with pydantic, a supporting quote per value; JSON-mode fallback when the API rejects the schema. All responses are stored so the extraction stays reproducible. The API key is kept in `.env` and never committed. (`07b_llm_extraction.py`)

**D27. Blind validation with a 10% tolerance.**
A random sample of 10 articles was annotated manually without looking at the model output; one was later discarded (D25), leaving 9. A field agrees when values are within 10% or both are missing. Annotations are in `data/manual/manual_annotation.xlsx`. The sample is too small for statistical inference; results are reported as illustrative. (`07b_llm_extraction.py` → `llm_validation.csv`, `llm_source_comparison.csv`)

---

## 8. Reporting choices

**D28. Tone towards ROUGE.**
The project builds on ROUGE and tests the sensitivity of its linkage step; it does not "correct" it. The ROUGE authors themselves list matching limitations among the possible causes of discrepancies with EM-DAT.

**D29. Terminology.**
"Published method description" and "code implementation" (not "paper text"); `impactSubtype` for the 20 ROUGE categories; "appeal" for an IFRC appeal and "event" for an EM-DAT record.
