"""
tests/test_stage3_dynamic_clarification.py
==========================================
Comprehensive tests for the fully dynamic, zero-hardcoding Stage 3 Customer
Clarification & HSN Reclassification Engine.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from backend import main as backend_main
from src.ml.candidate_evidence_evaluator import (
    CONTRADICTED,
    INSUFFICIENT_EVIDENCE,
    POSSIBLY_SUPPORTED,
    SUPPORTED,
    build_candidate_profile,
    evaluate_candidate_evidence,
)
from src.ml.multi_candidate_engine import MultiCandidateEngine
from src.ml.product_tariff_reranker import RerankedTariffCandidate
from src.ml.relevance_classifier import ClassifiedTariffCandidate, RelationLabel
from src.ml.stage3_clarification_engine import (
    generate_dynamic_clarification_questions,
    validate_and_normalize_clarification_answers,
)
from src.nlp.product_intent_analyzer import analyze_product_intent
from src.search.statutory_master_index import StatutoryComparisonResult


ROOT = Path(__file__).resolve().parent.parent


def _make_cand(
    hsn: str,
    *,
    hd4: str = "",
    sub6: str = "",
    t8: str = "",
    stat: str = "",
    mat_kw: str = "",
    art_kw: str = "",
    conf: float = 0.84,
    logit: float = 1.6,
    rel: RelationLabel = RelationLabel.SAME_PRODUCT,
) -> ClassifiedTariffCandidate:
    return ClassifiedTariffCandidate(
        candidate=RerankedTariffCandidate(
            hsn_code=hsn,
            chapter_code=hsn[:2],
            description=stat or t8,
            relevance_score=conf,
            raw_logit=logit,
            chapter_title=f"Chapter {hsn[:2]}",
            heading_4digit_desc=hd4,
            subheading_6digit_desc=sub6,
            tariff_item_desc=t8,
            material_keywords=mat_kw,
            article_keywords=art_kw,
            tariff_level="LEAF_8DIGIT",
        ),
        relation=rel,
        confidence=conf,
        relevance_confidence=conf,
    )


def test_shared_head_noun_never_grants_supported_for_different_subtypes():
    """Requirement 6: Shared head noun alone must NEVER produce SUPPORTED when qualifiers differ."""
    pi_lamp = analyze_product_intent("brass table lamp")
    rec_miner = {
        "hsn_code": "94055020",
        "code_length": 8,
        "chapter_code": "94",
        "chapter_title": "Lamps and lighting fittings",
        "heading_4digit_desc": "LAMPS AND LIGHTING FITTINGS INCLUDING SEARCHLIGHTS AND SPOTLIGHTS",
        "subheading_6digit_desc": "NON-ELECTRICAL LAMPS AND LIGHTING FITTINGS",
        "tariff_item_desc": "Miner's safety lamps",
        "statutory_description": "LAMPS AND LIGHTING FITTINGS - NON-ELECTRICAL LAMPS: Miner's safety lamps",
        "material_keywords": "clear glass font, brass plated wick burner",
        "article_keywords": "other kerosene lamps",
    }
    ev_miner = evaluate_candidate_evidence(pi_lamp, build_candidate_profile(rec_miner, None), "SAME_PRODUCT", 0.78)
    assert ev_miner.status != SUPPORTED
    assert ev_miner.compatibility_level == "RELATED_DIFFERENT_ARTICLE"
    assert ev_miner.status == INSUFFICIENT_EVIDENCE
    assert ev_miner.material_alignment != "MATCHED"  # non-statutory material_keywords must not claim statutory match

    # Unseen completely synthetic commodity sharing only head noun ("resonator")
    pi_res = analyze_product_intent("bamboo acoustic resonator")
    rec_medical_res = {
        "hsn_code": "90189910",
        "code_length": 8,
        "chapter_code": "90",
        "chapter_title": "Optical and medical instruments",
        "heading_4digit_desc": "INSTRUMENTS AND APPLIANCES USED IN MEDICAL OR VETERINARY SCIENCES",
        "subheading_6digit_desc": "DIAGNOSTIC RESONATOR APPARATUS",
        "tariff_item_desc": "Surgical cryogenic resonator",
        "statutory_description": "DIAGNOSTIC RESONATOR APPARATUS: Surgical cryogenic resonator",
        "material_keywords": "",
        "article_keywords": "resonator",
    }
    ev_med = evaluate_candidate_evidence(pi_res, build_candidate_profile(rec_medical_res, None), "SAME_PRODUCT", 0.76)
    assert ev_med.status != SUPPORTED
    assert ev_med.compatibility_level == "RELATED_DIFFERENT_ARTICLE"


def test_runtime_question_and_option_generation_for_unseen_vocabularies():
    """Requirements 2 & 8: Questions and options generated at runtime for unseen products & vocabularies."""
    pi = analyze_product_intent("titanium cryogenic flange valve")
    c1 = _make_cand(
        "84818011",
        hd4="TAPS, COCKS, VALVES AND SIMILAR APPLIANCES",
        sub6="OTHER APPLIANCES",
        t8="Single-stage diaphragm pressure regulating valve for aerospace propulsion",
        stat="TAPS, COCKS, VALVES - Single-stage diaphragm pressure regulating valve for aerospace propulsion",
    )
    c2 = _make_cand(
        "84818022",
        hd4="TAPS, COCKS, VALVES AND SIMILAR APPLIANCES",
        sub6="OTHER APPLIANCES",
        t8="Multi-stage cryogenic butterfly valve for marine propulsion",
        stat="TAPS, COCKS, VALVES - Multi-stage cryogenic butterfly valve for marine propulsion",
    )
    raw_map = {
        "84818011": {
            "hsn_code": "84818011",
            "heading_4digit_desc": c1.candidate.heading_4digit_desc,
            "subheading_6digit_desc": c1.candidate.subheading_6digit_desc,
            "tariff_item_desc": c1.candidate.tariff_item_desc,
            "statutory_description": c1.candidate.description,
        },
        "84818022": {
            "hsn_code": "84818022",
            "heading_4digit_desc": c2.candidate.heading_4digit_desc,
            "subheading_6digit_desc": c2.candidate.subheading_6digit_desc,
            "tariff_item_desc": c2.candidate.tariff_item_desc,
            "statutory_description": c2.candidate.description,
        },
    }
    questions = generate_dynamic_clarification_questions(
        original_description="titanium cryogenic flange valve",
        product_intent=pi,
        competing_candidates=[c1, c2],
        evidence_by_hsn={},
        raw_records_by_id=raw_map,
    )
    assert len(questions) >= 1
    all_opts = [opt for q in questions for opt in q.get("options", [])]
    assert len(all_opts) >= 2
    # Must discover intended-use or statutory specification differences dynamically
    joined = " ".join(all_opts).lower()
    assert ("aerospace" in joined and "marine" in joined) or ("diaphragm" in joined and "butterfly" in joined)
    # Must NEVER expose raw HSN codes as selectable options
    for opt in all_opts:
        assert not re.search(r"\b8481\d{4}\b", opt)
    # Must support UI interaction controls
    q0 = questions[0]
    assert q0["allow_other"] is True
    assert q0["allow_free_text"] is True
    assert q0["allow_unknown"] is True
    assert q0["selection_mode"] in {"single_select", "multi_select"}


def test_dynamic_questions_across_material_construction_process_and_use():
    """Requirement 8: Different materials, construction methods, processing states, and intended uses."""
    # 1. Different materials
    pi_mat = analyze_product_intent("industrial fastener bracket")
    qs_mat = generate_dynamic_clarification_questions(
        original_description="industrial fastener bracket",
        product_intent=pi_mat,
        competing_candidates=[
            _make_cand("39269099", hd4="OTHER ARTICLES OF PLASTICS", sub6="OTHER", t8="OF PLASTICS"),
            _make_cand("73269099", hd4="OTHER ARTICLES OF IRON OR STEEL", sub6="OTHER", t8="OF IRON OR STEEL"),
        ],
        evidence_by_hsn={},
        raw_records_by_id={},
    )
    assert any(q["attribute"] == "material" for q in qs_mat)

    # 2. Different construction methods
    pi_con = analyze_product_intent("cotton athletic shirt")
    qs_con = generate_dynamic_clarification_questions(
        original_description="cotton athletic shirt",
        product_intent=pi_con,
        competing_candidates=[
            _make_cand("61051020", hd4="MEN'S SHIRTS, KNITTED OR CROCHETED", sub6="OF COTTON", t8="KNIT SHIRTS"),
            _make_cand("62052000", hd4="MEN'S SHIRTS, NOT KNITTED OR CROCHETED", sub6="OF COTTON", t8="WOVEN SHIRTS"),
        ],
        evidence_by_hsn={},
        raw_records_by_id={},
    )
    assert any(q["attribute"] == "construction" for q in qs_con)

    # 3. Different processing states
    pi_proc = analyze_product_intent("arabica coffee seed batch")
    qs_proc = generate_dynamic_clarification_questions(
        original_description="arabica coffee seed batch",
        product_intent=pi_proc,
        competing_candidates=[
            _make_cand("09011100", hd4="COFFEE", sub6="NOT ROASTED", t8="UNROASTED BEANS"),
            _make_cand("09012100", hd4="COFFEE", sub6="ROASTED", t8="ROASTED BEANS"),
        ],
        evidence_by_hsn={},
        raw_records_by_id={},
    )
    assert any(q["attribute"] == "processing_state" for q in qs_proc)


def test_answer_validation_blocks_direct_hsn_and_empty_other():
    """Requirement 3 & 4: Answer validation, 'Other', 'I don't know', multi-select, and anti-HSN-forcing."""
    # Empty 'Other' must fail validation
    bad_other = validate_and_normalize_clarification_answers(
        new_answers={"power_or_light_source": {"answer_type": "other", "other_text": ""}},
    )
    assert bad_other["valid"] is False

    # Missing required attribute must fail validation
    bad_req = validate_and_normalize_clarification_answers(
        new_answers={"optional_attr": "value"},
        required_attributes=["power_or_light_source"],
    )
    assert bad_req["valid"] is False

    # Pure HSN code input must not directly select an HSN
    bad_hsn = validate_and_normalize_clarification_answers(
        new_answers={"statutory_specification": "94052010"},
    )
    assert bad_hsn["valid"] is False

    # Multi-select + 'I don't know' + free-text
    ok = validate_and_normalize_clarification_answers(
        new_answers={
            "intended_use": {"answer_type": "multi_select", "values": ["Household lighting", "Desk reading"]},
            "power_or_light_source": {"answer_type": "unknown", "value": "I don't know", "is_unknown": True},
        },
        round_number=1,
    )
    assert ok["valid"] is True
    assert ok["confirmed_attributes"]["intended_use"] == ["Household lighting", "Desk reading"]
    assert "power_or_light_source" not in ok["confirmed_attributes"]
    assert "power_or_light_source" in ok["unknown_attributes"]


def test_multi_round_clarification_preserves_pool_re_evaluates_and_abstains_on_unknown(tmp_path):
    """Requirements 4, 5, 8: Multi-round re-verification, pool preservation, provenance, and abstention."""
    from src.training.feedback_collector import FeedbackCollector

    records = [
        {
            "hsn_code": "94052010",
            "code_length": 8,
            "chapter_code": "94",
            "chapter_title": "Lamps and lighting fittings",
            "heading_4digit_desc": "LAMPS AND LIGHTING FITTINGS",
            "subheading_6digit_desc": "ELECTRIC TABLE, DESK, BEDSIDE OR FLOOR-STANDING LAMPS",
            "tariff_item_desc": "Table lamps, complete fittings",
            "statutory_description": "LAMPS AND LIGHTING FITTINGS - ELECTRIC TABLE, DESK, BEDSIDE OR FLOOR-STANDING LAMPS: Table lamps, complete fittings",
            "article_keywords": "table lamps",
            "material_keywords": "plastic",
            "source_record_id": "r1",
            "retrieval_source": "hybrid",
            "bm25_score": 0.9,
            "vector_score": 0.85,
            "rrf_score": 0.03,
        },
        {
            "hsn_code": "94052100",
            "code_length": 8,
            "chapter_code": "94",
            "chapter_title": "Lamps and lighting fittings",
            "heading_4digit_desc": "LAMPS AND LIGHTING FITTINGS",
            "subheading_6digit_desc": "DES",
            "tariff_item_desc": "DESIGNED FOR USE SOLELY WITH LIGHT-EMITTING DIODE (LED) LIGHT SOURCES",
            "statutory_description": "LAMPS AND LIGHTING FITTINGS - DESIGNED FOR USE SOLELY WITH LIGHT-EMITTING DIODE (LED) LIGHT SOURCES",
            "article_keywords": "led table lamp",
            "material_keywords": "aluminum",
            "source_record_id": "r2",
            "retrieval_source": "hybrid",
            "bm25_score": 0.8,
            "vector_score": 0.82,
            "rrf_score": 0.025,
        },
        {
            "hsn_code": "94055000",
            "code_length": 8,
            "chapter_code": "94",
            "chapter_title": "Lamps and lighting fittings",
            "heading_4digit_desc": "LAMPS AND LIGHTING FITTINGS",
            "subheading_6digit_desc": "NON-ELECTRICAL LAMPS AND LIGHTING FITTINGS",
            "tariff_item_desc": "NON-ELECTRICAL LUMINAIRES AND LIGHTING FITTINGS",
            "statutory_description": "LAMPS AND LIGHTING FITTINGS - NON-ELECTRICAL LAMPS AND LIGHTING FITTINGS: NON-ELECTRICAL LUMINAIRES",
            "article_keywords": "non-electrical lamp",
            "material_keywords": "brass",
            "source_record_id": "r3",
            "retrieval_source": "hybrid",
            "bm25_score": 0.82,
            "vector_score": 0.80,
            "rrf_score": 0.024,
        },
    ]

    class _MockHybrid:
        total_records = len(records)

        def _expand_abbreviated_query(self, q: str):
            return q.lower(), q.lower().split()

        def retrieve_with_lineage(self, raw_query: str, branch_k: int = 30, stage1_result=None):
            return [dict(r) for r in records]

        def get_hierarchy_depth_info(self, hsn: str):
            return {"has_4digit": True, "has_6digit": True, "has_8digit": True}

    class _MockClassifier:
        calibration_bundle = None
        reranker = MagicMock()

        def classify(self, product_intent: str, tariff_rows):
            out = []
            q = product_intent.lower()
            for r in tariff_rows:
                hsn = r["hsn_code"]
                score = 0.84
                if "electric" in q and hsn.startswith("94052"):
                    score = 0.90
                if "non-led" in q and hsn == "94052010":
                    score = 0.93
                cand = RerankedTariffCandidate(
                    hsn_code=hsn,
                    chapter_code=r["chapter_code"],
                    description=r["statutory_description"],
                    relevance_score=score,
                    raw_logit=2.0,
                    chapter_title=r["chapter_title"],
                    heading_4digit_desc=r["heading_4digit_desc"],
                    subheading_6digit_desc=r["subheading_6digit_desc"],
                    tariff_item_desc=r["tariff_item_desc"],
                    article_keywords=r["article_keywords"],
                    material_keywords=r["material_keywords"],
                    tariff_level="LEAF_8DIGIT",
                )
                out.append(ClassifiedTariffCandidate(
                    candidate=cand, relation=RelationLabel.SAME_PRODUCT, confidence=score, relevance_confidence=score
                ))
            return out

    stat = MagicMock()
    stat.compare_active_vs_statutory.return_value = StatutoryComparisonResult(
        query="brass table lamp", is_out_of_schedule=False, best_active_score=0.90, best_inactive_score=0.1, reason="Active"
    )
    eng = MultiCandidateEngine(
        hybrid_engine=_MockHybrid(),
        relevance_classifier=_MockClassifier(),
        statutory_index=stat,
        feedback_collector=FeedbackCollector(feedback_dir=tmp_path),
    )

    # Round 0
    r0 = eng.classify_adaptive("brass table lamp", page=1, page_size=10)
    s3_0 = r0["stage3_decision"]
    assert s3_0["decision_outcome"] == "CUSTOMER_CLARIFICATION_REQUIRED"
    q0 = s3_0["clarification_questions"][0]
    assert q0["attribute"] == "power_or_light_source"
    assert "Electric / electrically powered" in q0["options"]
    assert "Non-electrical" in q0["options"]

    # Round 1: Customer answers "Electric / electrically powered"
    r1 = eng.clarify_and_refine(
        original_description="brass table lamp",
        previous_confirmed=r0["confirmed_attributes"],
        new_answers={"power_or_light_source": {"answer_type": "single_select", "value": "Electric / electrically powered"}},
        clarification_state=r0["clarification_state"],
    )
    s3_1 = r1["stage3_decision"]
    assert r1["input_description"] == "brass table lamp"
    assert s3_1["clarification_round"] == 1
    # Provenance distinguishes original vs newly supplied evidence
    prov1 = s3_1["evidence_provenance"]
    assert prov1["original_description"] == "brass table lamp"
    assert len(prov1["customer_supplied_evidence"]) == 1
    # Original Stage 2 pool preserved; 94055000 (non-electrical) is now CONTRADICTED!
    re_eval1 = s3_1["evidence_re_evaluation"]
    assert re_eval1["preserved_original_pool_count"] == 3
    contra_hsns = [x["hsn_code"] for x in re_eval1["contradicted"]]
    assert "94055000" in contra_hsns

    # Round 2: Customer answers "I don't know" to remaining questions -> must ABSTAIN rather than force HSN
    rem_qs = s3_1["clarification_questions"]
    if rem_qs:
        unk_answers = {
            q["attribute"]: {"answer_type": "unknown", "value": "I don't know", "is_unknown": True}
            for q in rem_qs
        }
        r2 = eng.clarify_and_refine(
            original_description="brass table lamp",
            previous_confirmed=r1["confirmed_attributes"],
            new_answers=unk_answers,
            clarification_state=r1["clarification_state"],
        )
        # Keep answering unknown if secondary questions surface, up to exhaustion
        cur = r2
        for _ in range(3):
            if cur["stage3_decision"]["decision_outcome"] != "CUSTOMER_CLARIFICATION_REQUIRED":
                break
            nxt_qs = cur["stage3_decision"]["clarification_questions"]
            if not nxt_qs:
                break
            cur = eng.clarify_and_refine(
                original_description="brass table lamp",
                previous_confirmed=cur["confirmed_attributes"],
                new_answers={q["attribute"]: {"answer_type": "unknown", "is_unknown": True} for q in nxt_qs},
                clarification_state=cur["clarification_state"],
            )
        assert cur["stage3_decision"]["decision_outcome"] == "ABSTAIN"
        assert cur["stage3_decision"]["final_hsn"] is None
        assert "I don't know" not in cur["effective_query"].lower()


def test_clarify_adaptive_api_validation_and_ui_controls(tmp_path, monkeypatch):
    """Verify FastAPI /api/v1/hsn-v2/clarify-adaptive validation and UI clarification widgets."""
    client = TestClient(backend_main.app)
    bad = client.post(
        "/api/v1/hsn-v2/clarify-adaptive",
        json={
            "original_description": "cotton shirt",
            "new_answers": {"construction": {"answer_type": "other", "other_text": ""}},
        },
    )
    assert bad.status_code == 400

    for ui_rel in ("frontend/index.html", "static/index.html"):
        html = (ROOT / ui_rel).read_text(encoding="utf-8")
        for tok in (
            "stage3ClarificationCard",
            "submitStage3ClarificationForm",
            "_setClarifySingle",
            "_toggleClarifyMulti",
            "_selectClarifyOther",
            "_selectClarifyUnknown",
            "_onClarifyFreeTextInput",
            "I don't know",
            "Evidence Provenance",
        ):
            assert tok in html, f"Missing '{tok}' in {ui_rel}"


def test_zero_hardcoding_audit_on_stage3_clarification_modules():
    """Requirement 1 & 9: Ensure zero product-specific or HSN-specific clarification hardcoding."""
    files = [
        ROOT / "src" / "ml" / "stage3_clarification_engine.py",
        ROOT / "src" / "ml" / "stage3_statutory_verifier.py",
        ROOT / "src" / "ml" / "candidate_evidence_evaluator.py",
    ]
    forbidden_products = ("brass table", "table lamp", "lamp", "miner", "safety lamp", "hurricane", "lantern")
    for fp in files:
        src = fp.read_text(encoding="utf-8")
        low = src.lower()
        for term in forbidden_products:
            assert not re.search(rf"\b{re.escape(term)}\b", low), f"Found forbidden product term '{term}' in {fp.name}"
        if fp.name != "candidate_evidence_evaluator.py":
            assert not re.search(r"\bbrass\b", low), f"Found material term 'brass' in {fp.name}"
        # No hardcoded 6/8-digit HSN code literals inside clarification/evaluation logic
        # (Allow 4-digit heading checks only for Ch 98 special statutory regime in candidate_evidence_evaluator)
        assert not re.search(r"['\"]\d{8}['\"]", src), f"Found hardcoded 8-digit HSN in {fp.name}"
        assert not re.search(r"['\"]\d{6}['\"]", src), f"Found hardcoded 6-digit HSN in {fp.name}"


@pytest.mark.slow
def test_live_brass_table_lamp_multi_round_end_to_end():
    """Live 9-chapter master integration: brass table lamp discovers dynamic clarification without hardcoding."""
    eng = MultiCandidateEngine()
    r0 = eng.classify_adaptive("brass table lamp", page=1, page_size=10)
    s3_0 = r0["stage3_decision"]
    assert s3_0["decision_outcome"] == "CUSTOMER_CLARIFICATION_REQUIRED"

    # 94055020 ("Miner's safety lamps") must NOT be SUPPORTED
    by_hsn = {c["hsn_code"]: c for c in r0["candidates"]}
    if "94055020" in by_hsn:
        assert by_hsn["94055020"]["evidence_status"] != SUPPORTED

    # Runtime questions must include clickable options
    qs0 = s3_0["clarification_questions"]
    assert len(qs0) >= 1
    assert any(len(q.get("options") or []) >= 2 for q in qs0)

    # Answer Round 1 using first runtime option (e.g., Electric)
    q0 = qs0[0]
    r1 = eng.clarify_and_refine(
        original_description="brass table lamp",
        previous_confirmed=r0["confirmed_attributes"],
        new_answers={q0["attribute"]: {"answer_type": "single_select", "value": q0["options"][0]}},
        clarification_state=r0["clarification_state"],
        page=1,
        page_size=10,
    )
    assert r1["input_description"] == "brass table lamp"
    assert r1["stage3_decision"]["clarification_round"] == 1
    assert r1["evidence_re_evaluation"]["preserved_original_pool_count"] >= 2
