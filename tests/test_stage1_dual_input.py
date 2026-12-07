"""
tests/test_stage1_dual_input.py
===============================
Comprehensive tests for Stage 1 dual-input analysis (Product Name + Product Description),
dynamic attribute extraction, statutory chapter prediction, conflict/uncertainty reporting,
API/Stage-2 handoff, UI elements, and zero-hardcoding audit.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from src.ml.multi_candidate_engine import MultiCandidateEngine
from src.nlp.product_intent_analyzer import analyze_product_intent
from src.nlp.stage1_chapter_analyzer import build_canonical_stage1_result


ROOT = Path(__file__).resolve().parent.parent


def test_1_dual_input_name_and_detailed_description_control_panel():
    name = "Industrial Electrical Control Panel"
    desc = (
        "A factory-assembled industrial electrical control panel housed in a powder-coated steel enclosure. "
        "It contains a programmable logic controller (PLC), variable-frequency drive (VFD), "
        "circuit breakers, contactors, relays and terminal blocks. The panel controls motor speed, "
        "monitors machine operations and distributes electrical power to production machines."
    )
    s1 = build_canonical_stage1_result(product_name=name, product_description=desc)

    assert s1["product_name_received"] == name
    assert s1["product_description_received"] == desc
    assert s1["primary_commercial_article"] == "Industrial Electrical Control Panel"
    assert s1["product_head_noun"].lower() == "panel"
    assert s1["article_category"] == "finished_article"

    mats = [m.lower() for m in s1["materials_and_composition"]["constituent_materials"]]
    encl_mats = [m.lower() for m in s1["materials_and_composition"]["enclosure_materials"]]
    assert "steel" in mats
    assert "steel" in encl_mats
    assert s1["materials_and_composition"]["ingredients_or_additives"] == []

    comps_low = " | ".join(s1["components_and_relationships"]["components_or_parts"]).lower()
    for expected_comp in ("steel enclosure", "programmable logic controller", "variable-frequency drive", "circuit breakers", "contactors", "relays", "terminal blocks"):
        assert expected_comp in comps_low

    proc = (s1["characteristics"]["processing_state"] or "").lower()
    assert "powder-coated" in proc
    assert "factory-assembled" in proc

    tech_vals = " ".join(str(a.get("value", "")).lower() for a in s1["physical_and_technical_attributes"])
    assert "plc" in tech_vals
    assert "vfd" in tech_vals

    fn = s1["intended_function_and_application"]
    assert "controls motor speed" in (fn["function_use"] or "").lower()
    assert "monitors" in (fn["actions"] or [])
    assert "distributes" in (fn["actions"] or [])

    chapters = s1["chapter_candidates"]
    assert len(chapters) >= 1
    assert chapters[0]["chapter_code"] == "85"
    ch73 = [c for c in chapters if c["chapter_code"] == "73"]
    if ch73:
        lim_text = " ".join(ch73[0]["limiting_or_contradictory_evidence"]).lower()
        assert "enclosure" in lim_text or "head noun" in lim_text


def test_2_name_with_short_description():
    s1 = build_canonical_stage1_result(
        product_name="Centrifugal Water Pump",
        product_description="2HP single-phase electric pump with cast iron casing.",
    )
    assert s1["primary_commercial_article"] == "Centrifugal Water Pump"
    assert s1["product_head_noun"].lower() == "pump"
    assert "2hp" in " ".join(a["value"].lower() for a in s1["physical_and_technical_attributes"])
    assert any(c["chapter_code"] == "84" for c in s1["chapter_candidates"])


def test_3_same_product_name_with_different_descriptions():
    s_plastic = build_canonical_stage1_result(
        product_name="Industrial Storage Container",
        product_description="Rotationally molded high-density polyethylene plastic tank for agricultural water storage.",
    )
    s_steel = build_canonical_stage1_result(
        product_name="Industrial Storage Container",
        product_description="Seamless welded stainless steel pressure vessel container for chemical reactor storage.",
    )
    assert s_plastic["materials_and_composition"]["constituent_materials"] != s_steel["materials_and_composition"]["constituent_materials"]
    ch_p = {c["chapter_code"] for c in s_plastic["chapter_candidates"]}
    ch_s = {c["chapter_code"] for c in s_steel["chapter_candidates"]}
    assert "39" in ch_p
    assert "73" in ch_s


def test_4_same_description_with_different_product_names():
    shared_desc = "Compact benchtop unit in an anodized aluminum housing with copper coils and digital readout."
    s_a = build_canonical_stage1_result(product_name="Laboratory Induction Heater", product_description=shared_desc)
    s_b = build_canonical_stage1_result(product_name="Ultrasonic Dental Cleaner", product_description=shared_desc)
    assert s_a["primary_commercial_article"] == "Laboratory Induction Heater"
    assert s_b["primary_commercial_article"] == "Ultrasonic Dental Cleaner"
    assert s_a["product_head_noun"].lower() != s_b["product_head_noun"].lower()
    assert s_a["stage2_search_representation"]["primary_commercial_product"] != s_b["stage2_search_representation"]["primary_commercial_product"]


def test_5_missing_product_name():
    desc = "Men's knitted 100% cotton round-neck short-sleeve casual t-shirt."
    s1 = build_canonical_stage1_result(product_name="", product_description=desc)
    assert s1["product_name_received"] == ""
    assert s1["product_description_received"] == desc
    assert s1["product_head_noun"].lower() in {"shirt", "t-shirt", "tshirt"}
    assert "cotton" in " ".join(s1["materials_and_composition"]["constituent_materials"]).lower()
    assert "knitted" in (s1["characteristics"]["processing_state"] or "").lower()
    assert any(c["chapter_code"] == "61" for c in s1["chapter_candidates"])


def test_6_missing_product_description():
    s1 = build_canonical_stage1_result(product_name="Industrial Water Pump", product_description="")
    assert s1["product_name_received"] == "Industrial Water Pump"
    assert s1["product_description_received"] == ""
    assert "detailed_product_description" in s1["missing_attributes"]
    assert "material" in s1["missing_attributes"]
    assert s1["stage1_status"] == "AMBIGUOUS_OR_INCOMPLETE"


def test_7_ambiguous_material_and_intended_use():
    s1 = build_canonical_stage1_result(
        product_name="Mounting Bracket Assembly",
        product_description="Standard L-shaped mounting bracket supplied without fasteners.",
    )
    assert "material" in s1["missing_attributes"]
    assert "intended_use" in s1["missing_attributes"]
    assert s1["materials_and_composition"]["constituent_materials"] == []
    assert len(s1["confidence_and_uncertainty"]["uncertainty_reasons"]) >= 1


def test_8_conflicting_information_between_inputs():
    s1 = build_canonical_stage1_result(
        product_name="Wooden Dining Chair",
        product_description="Injection-molded polypropylene plastic swivel stool with cast aluminum base.",
    )
    assert len(s1["input_conflicts"]) >= 1
    assert s1["stage1_status"] == "AMBIGUOUS_OR_INCOMPLETE"
    assert s1["confidence_and_uncertainty"]["intent_confidence"] < 0.60
    assert any(c["limiting_or_contradictory_evidence"] for c in s1["chapter_candidates"])


def test_9_unseen_product_within_tariff_dataset():
    s1 = build_canonical_stage1_result(
        product_name="Cryogenic Flanged Check Valve",
        product_description="Precision machined stainless steel non-return swing check valve for cryogenic pipeline flow control.",
    )
    assert s1["product_head_noun"].lower() == "valve"
    assert "steel" in " ".join(s1["materials_and_composition"]["constituent_materials"]).lower()
    assert any(c["chapter_code"] == "84" for c in s1["chapter_candidates"])


def test_10_insufficient_evidence_unrecognized_product():
    s1 = build_canonical_stage1_result(
        product_name="Zorblax Q900 Module",
        product_description="Proprietary quantum thingamajig unit.",
    )
    assert "material" in s1["missing_attributes"]
    assert "intended_use" in s1["missing_attributes"]
    assert s1["stage1_status"] in {"AMBIGUOUS_OR_INCOMPLETE", "NO_ACTIVE_CHAPTER_MATCH"}
    assert len(s1["chapter_candidates"]) == 0 or all(c["confidence"] < 0.65 for c in s1["chapter_candidates"])


def test_api_dual_inputs_and_stage2_handoff_and_ui_sync():
    client = TestClient(app)

    # Empty both inputs returns 400
    r_bad = client.post("/api/v1/hsn-rag/step1-context-aggregator", json={})
    assert r_bad.status_code == 400

    # Dual inputs accepted & forwarded to Stage 2
    name = "Industrial Electrical Control Panel"
    desc = (
        "A factory-assembled industrial electrical control panel housed in a powder-coated steel enclosure. "
        "It contains a programmable logic controller (PLC), variable-frequency drive (VFD), circuit breakers and relays."
    )
    r1 = client.post(
        "/api/v1/hsn-rag/step1-context-aggregator",
        json={"product_name": name, "product_description": desc},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["product_name_received"] == name
    assert d1["product_description_received"] == desc
    s1 = d1["stage1_result"]
    assert s1["primary_commercial_article"] == name
    assert any(c["chapter_code"] == "85" for c in s1["chapter_candidates"])

    # One-click Stage 1 -> Stage 2 handoff preserves dual-input structured Stage 1 output
    r2 = client.post(
        "/api/v1/hsn-v2/classify-adaptive",
        json={"description": s1["original_description"], "stage1_result": s1, "page": 1, "page_size": 5},
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["stage1_handoff"]["received_stage1"] is True
    assert d2["stage1_handoff"]["primary_commercial_article"] == name
    assert any(c["chapter_code"] == "85" for c in d2.get("candidates", []))

    # UI checks on both HTML copies
    for rel in ("frontend/index.html", "static/index.html"):
        html = (ROOT / rel).read_text(encoding="utf-8")
        for token in (
            "stepProductNameInput",
            "stepProductDescInput",
            "Product Name Received",
            "Product Description Received",
            "Consolidated Product Identity",
            "Finished Article",
            "Head Noun",
            "Materials and Components",
            "Physical &amp; Technical Attributes",
            "Intended Function and Application",
            "Missing Information &amp; Reasons for Uncertainty",
            "Dynamic Chapter Candidates &amp; Evidence",
            "Structured Stage 1 Handoff to Stage 2",
        ):
            assert token in html, f"Missing UI element '{token}' in {rel}"


def test_zero_product_specific_hardcoding_in_stage1_modules():
    for rel in ("src/nlp/product_intent_analyzer.py", "src/nlp/stage1_chapter_analyzer.py"):
        src = (ROOT / rel).read_text(encoding="utf-8")
        low = src.lower()
        for forbidden in ("control panel", "contactor", "terminal block", "variable-frequency drive", "programmable logic"):
            assert forbidden not in low, f"Found forbidden product-specific term '{forbidden}' in {rel}"
        tree = ast.parse(src)
        hsn_literals = [
            node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and re.fullmatch(r"\d{4,8}", node.value)
        ]
        assert not hsn_literals, f"Found hardcoded HSN numeric literals in {rel}: {hsn_literals}"
