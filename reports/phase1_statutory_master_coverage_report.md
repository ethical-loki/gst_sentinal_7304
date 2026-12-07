# Phase 1 — Statutory Master Coverage & Data Quality Report

- **Source Authority:** Curated Master_copy_hsn.xlsx (9-Chapter Schedule)
- **Publication Version:** Master_copy_hsn.xlsx (Chapters 19, 39, 61, 62, 73, 84, 85, 87, 94)
- **Distinct Effective Dates:** 
- **Total Goods HSN Records:** 4851 across 9 chapters (Chapters 01–98; WCO-reserved Chapter 77 empty)
- **Total SAC Service Records (Chapter 99, separated):** 0
- **Invalid/Corrupted Format Codes:** 0
- **Duplicate Codes After Deduplication:** 0
- **Missing Statutory Descriptions:** 1
- **Remaining Truncated (255-char) Statutory Descriptions:** 27
- **Missing 4-digit Parent Heading Rows:** 0
- **Direct-to-8d Rows Without Explicit 6-digit Row:** 1197
- **Incomplete Records (flagged explicitly, never fabricated):** 28
- **Residual (`OTHER`) Leaf Records:** 1036
- **Legal-Note Coverage:** 5 / 9 goods chapters have partial digitized rules loaded (`data/statutory_rules.json`); 4 chapters are explicitly flagged `NO_AUTHORITATIVE_NOTES_LOADED`.

## Chapter-Wise Coverage Table

| Ch | Sec | Schedule | Total | 4d | 6d | 8d | Missing Desc | Trunc 255 | Missing 4d Parent | Incomplete | Residual | Notes Count | Note Status |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 19 | Section IV | HSN_GOODS | 51 | 5 | 9 | 37 | 0 | 1 | 0 | 1 | 8 | 0 | NO_AUTHORITATIVE_NOTES_LOADED |
| 39 | Section VII | HSN_GOODS | 577 | 26 | 84 | 467 | 0 | 2 | 0 | 2 | 154 | 0 | NO_AUTHORITATIVE_NOTES_LOADED |
| 61 | Section XI | HSN_GOODS | 290 | 17 | 49 | 224 | 0 | 0 | 0 | 0 | 37 | 1 | PARTIAL_AUTHORITATIVE_NOTES_LOADED |
| 62 | Section XI | HSN_GOODS | 434 | 17 | 83 | 334 | 0 | 1 | 0 | 1 | 109 | 1 | PARTIAL_AUTHORITATIVE_NOTES_LOADED |
| 73 | Section XV | HSN_GOODS | 404 | 26 | 65 | 313 | 0 | 2 | 0 | 2 | 121 | 0 | NO_AUTHORITATIVE_NOTES_LOADED |
| 84 | Section XVI | HSN_GOODS | 1526 | 87 | 217 | 1222 | 0 | 12 | 0 | 12 | 318 | 0 | NO_AUTHORITATIVE_NOTES_LOADED |
| 85 | Section XVI | HSN_GOODS | 1095 | 49 | 121 | 925 | 0 | 7 | 0 | 7 | 208 | 1 | PARTIAL_AUTHORITATIVE_NOTES_LOADED |
| 87 | Section XVII | HSN_GOODS | 336 | 16 | 50 | 270 | 1 | 1 | 0 | 2 | 47 | 1 | PARTIAL_AUTHORITATIVE_NOTES_LOADED |
| 94 | Section XX | HSN_GOODS | 138 | 6 | 20 | 112 | 0 | 1 | 0 | 1 | 34 | 1 | PARTIAL_AUTHORITATIVE_NOTES_LOADED |
