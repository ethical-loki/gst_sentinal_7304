"""
tests/test_no_legacy_chapters.py
================================
9-Chapter Master_copy_hsn.xlsx Schedule Scope Guard.
Verifies that Stage 1 dynamically derives the exact 9 active chapters from
Master_copy_hsn.xlsx (19, 39, 61, 62, 73, 84, 85, 87, 94), handles active-chapter
items cleanly, and rejects vague/unrecognized inputs without fabricating chapters.
"""

import pytest
import src.nlp.intent_extractor as intent_mod
from src.nlp.intent_extractor import IntentExtractor, DeterministicLLMClient, LLMIntentOutput


EXPECTED_MASTER_COPY_CHAPTERS = {"19", "39", "61", "62", "73", "84", "85", "87", "94"}


@pytest.fixture(scope="module")
def extractor():
    ext = IntentExtractor()
    ext._llm_client = DeterministicLLMClient()
    ext.interpretation_cache = {}
    return ext


def test_active_chapters_match_master_copy_hsn_nine_chapters(extractor):
    """Confirms active schedule dynamically matches the 9 chapters of Master_copy_hsn.xlsx."""
    assert not hasattr(intent_mod, "VALID_SCHEDULE_CHAPTERS")
    assert extractor.active_chapters == EXPECTED_MASTER_COPY_CHAPTERS


@pytest.mark.parametrize(
    "query",
    [
        "stainless steel water bottle",
        "cotton t-shirt",
        "plastic storage box",
        "laptop computer",
        "instant noodles",
    ],
)
def test_master_copy_nine_chapter_goods_are_recognized(extractor, query):
    """Items within the 9 Master_copy_hsn.xlsx chapters must be recognized and grounded."""
    res = extractor.extract_intent(query, use_cache=False)
    assert res.outcome_type in {"SUCCESS", "AMBIGUOUS_MATERIAL"}
    assert len(res.grounded_search_terms) > 0


def test_unrecognized_vague_query_still_abstains_without_chapter(extractor):
    """Vague non-commodity input must strictly return UNRECOGNIZED without fabricated terms or chapters."""
    res = extractor.extract_intent("aunty", use_cache=False)
    assert res.outcome_type == "UNRECOGNIZED"
    assert res.is_valid is False
    assert res.grounded_search_terms == []


def test_dynamic_out_of_schedule_when_active_subset_excludes_commodity():
    """Verifies OUT_OF_SCHEDULE detection when active subset excludes a clear commodity."""
    ext = IntentExtractor.__new__(IntentExtractor)
    ext.master_path = "custom_subset"
    ext.active_chapters = {"39", "73"}
    ext.word_to_rows = {"bottle": {0}, "plastic": {0}, "steel": {1}}
    ext.chapter_titles = ["Plastics", "Articles of iron or steel"]

    intent = LLMIntentOutput(
        physical_product="coffee beans",
        finished_article="coffee beans",
        search_terms=["coffee beans"],
        reading_confidence="clear",
    )
    outcome, reason = ext._determine_outcome_type(
        "coffee beans",
        intent,
        grounded_terms=[],
        top_headings=[],
        finished_article="coffee beans",
    )
    assert outcome == "OUT_OF_SCHEDULE"
    assert reason is not None
