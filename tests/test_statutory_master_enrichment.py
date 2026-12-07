import json
import pandas as pd

from src.search.normalization import MasterHSNEnricher, validate_enriched_master


def test_enriched_master_validation_strict_master_copy_9_chapters():
    df = pd.read_parquet("data/enriched_master_hsn.parquet")
    report = validate_enriched_master(df)

    # Strictly Master_copy_hsn.xlsx: 4,851 rows across the 9 active chapters
    expected_chapters = {"19", "39", "61", "62", "73", "84", "85", "87", "94"}
    assert report["total_rows"] == 4851
    assert report["sac_total_rows"] == 0
    assert report["distinct_chapters"] == 9
    assert set(df["chapter_code"].astype(str).str.zfill(2).unique()) == expected_chapters
    assert report["invalid_or_missing_codes"] == 0
    assert report["duplicate_codes"] == 0
    assert report["missing_parent_heading_count"] == 0
    # Legal-note coverage: 5 of 9 active chapters (61, 62, 85, 87, 94) have partial rules in statutory_rules.json
    assert report["chapters_with_legal_notes"] == 5
    assert report["chapters_without_legal_notes"] == 4

    for col in (
        "section_code",
        "section_title",
        "tariff_schedule",
        "parent_code",
        "is_residual",
        "is_truncated",
        "is_incomplete",
        "missing_parent_heading",
        "missing_parent_subheading",
        "invalid_code_format",
        "quality_flags",
        "source_provenance",
        "source_authority",
        "publication_version",
        "legal_notes_count",
        "legal_note_ids",
        "legal_note_coverage_status",
    ):
        assert col in df.columns

    ch19_notes = df[df["chapter_code"] == "19"]["legal_note_coverage_status"].iloc[0]
    assert ch19_notes == "NO_AUTHORITATIVE_NOTES_LOADED"

    # All 9 Master_copy_hsn chapters retain their article_keywords and material_keywords
    assert (df["article_keywords"].fillna("").str.strip() != "").sum() == 4851
    assert (df["material_keywords"].fillna("").str.strip() != "").sum() == 4851


def test_master_copy_hierarchy_and_residual_flags():
    df = pd.read_parquet("data/enriched_master_hsn.parquet")
    by_code = df.set_index("hsn_code")

    assert "73181500" in by_code.index
    assert "84182100" in by_code.index
    assert "61091000" in by_code.index
    assert bool(by_code.loc["39219099", "is_residual"]) is True
    assert str(by_code.loc["39219099", "tariff_item_desc"]).upper() == "OTHER"
    assert bool(by_code.loc["85044090", "is_residual"]) is True


def test_config_driven_update_and_explicit_incomplete_flags(tmp_path):
    stat_rows = [
        {
            "hsn_code": "1001",
            "chapter": "10",
            "description": "WHEAT AND MESLIN",
            "hsn_description": "WHEAT AND MESLIN",
            "effective_date": "2026-01-01",
            "is_blocked_17_5": 0,
            "blocked_17_5_reason": "",
        },
        {
            "hsn_code": "10019910",
            "chapter": "10",
            "description": "WHEAT AND MESLIN - OTHER : SEED QUALITY",
            "hsn_description": "WHEAT AND MESLIN - OTHER : SEED QUALITY",
            "effective_date": "2026-01-01",
            "is_blocked_17_5": 0,
            "blocked_17_5_reason": "",
        },
        {
            "hsn_code": "98060000",
            "chapter": "98",
            "description": "MISSING HEADING PARENT SAMPLE",
            "hsn_description": "MISSING HEADING PARENT SAMPLE",
            "effective_date": "2026-01-01",
            "is_blocked_17_5": 0,
            "blocked_17_5_reason": "",
        },
    ]
    stat_pq = tmp_path / "stat.parquet"
    pd.DataFrame(stat_rows).to_parquet(stat_pq, index=False)

    cfg = {
        "source_authority": "TEST_AUTHORITY",
        "publication_version": "TEST_V2",
        "default_effective_date": "2026-01-01",
        "default_notification_ref": "TEST_NOTIF",
        "sources": {
            "primary_statutory_parquet": str(stat_pq),
            "hierarchy_map_parquet": str(tmp_path / "missing_hm.parquet"),
            "keyword_enrichment_parquet": str(tmp_path / "missing_mc.parquet"),
            "keyword_enrichment_excel": str(tmp_path / "missing_mc.xlsx"),
            "itc_untruncated_json": str(tmp_path / "missing_itc.json"),
            "gst_rates_json": str(tmp_path / "missing_gst.json"),
            "legal_notes_json": str(tmp_path / "missing_notes.json"),
        },
        "wco_sections": [
            {"start": 6, "end": 14, "section": "Section II", "title": "Vegetable Products"},
        ],
    }
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

    enricher = MasterHSNEnricher(config_path=cfg_path)
    out_df = enricher.process().set_index("hsn_code")
    assert out_df.loc["10019910", "source_authority"] == "TEST_AUTHORITY"
    assert out_df.loc["10019910", "publication_version"] == "TEST_V2"
    assert out_df.loc["10019910", "section_code"] == "Section II"
    assert bool(out_df.loc["98060000", "missing_parent_heading"]) is True
    assert bool(out_df.loc["98060000", "is_incomplete"]) is True
    assert "MISSING_PARENT_HEADING" in str(out_df.loc["98060000", "quality_flags"])
