"""
src/ml/stage3_clarification_engine.py
=====================================
Fully Dynamic, Evidence-Driven Stage 3 Customer Clarification Engine.

Design guarantees (ZERO classification hardcoding):
  - Zero product-name-to-HSN or product-name-to-chapter mappings.
  - Zero predefined product-specific questions or answer-option libraries.
  - All questions and answer options are discovered at runtime by comparing
    actual competing statutory tariff descriptions, missing/uncertain Stage 1
    attributes, and applicable Section/Chapter Notes & GIRs.
  - Supports single-select, multi-select, free-text, "Other", "I don't know",
    required/optional questions, and multi-round re-verification.
  - Customer selections supply attribute evidence only and never directly
    select an HSN code; if ambiguity cannot be resolved by any useful question,
    Stage 3 abstains cleanly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from src.ml.ambiguity_resolver import (
    ATTRIBUTE_CUE_VOCAB,
    extract_numeric_constraints,
    extract_query_numeric_values,
)
from src.ml.hierarchy_intelligence import _MATERIAL_PREP_RE, extract_statutory_exclusions, get_hierarchy_intelligence


_UNKNOWN_MARKERS = {
    "i don't know",
    "i dont know",
    "don't know",
    "dont know",
    "unknown",
    "not sure",
    "unsure",
    "n/a",
    "na",
}

_STOPWORDS_DIFF = {
    "a", "an", "the", "and", "or", "of", "for", "with", "without", "in", "on",
    "at", "to", "from", "by", "as", "is", "are", "be", "not", "no", "other",
    "others", "thereof", "therefor", "similar", "articles", "goods", "items",
    "products", "such", "kind", "type", "types", "whether", "including",
    "excluding", "nes", "elsewhere", "specified", "included", "des", "made",
}

# General WCO tariff energy / power / light / propulsion cues (non-product-specific)
_ENERGY_POWER_LIGHT_PATTERNS: Tuple[Tuple[str, str, str], ...] = (
    ("electric", r"\b(?<!non-)(?<!non\s)electric(?:al)?\b", "Electric / electrically powered"),
    ("non_electrical", r"\bnon[-\s]*electric(?:al)?\b", "Non-electrical"),
    ("led", r"\b(?:light[-\s]*emitting\s+diode|led)\b", "Designed solely for LED light sources"),
    ("solar", r"\bsolar\b|\bphotovoltaic\b", "Solar powered"),
    ("wind", r"\bwind[-\s]*powered\b|\bwind\s+turbine\b", "Wind powered"),
    ("water_hydro", r"\bwater\s+turbine\b|\bhydro[-\s]*electric\b|\bhydraulic\s+turbine\b", "Water / hydraulic turbine powered"),
    ("steam", r"\bsteam\s+turbine\b|\bvapor\s+turbine\b", "Steam / vapor turbine powered"),
    ("nuclear", r"\bnuclear\s+reactor\b", "Nuclear reactor powered"),
    ("spark_ignition", r"\bspark[-\s]*ignition\b|\bpetrol\b|\bgasoline\b", "Spark-ignition (petrol/gasoline)"),
    ("compression_ignition", r"\bcompression[-\s]*ignition\b|\bdiesel\b", "Compression-ignition (diesel)"),
    ("hybrid_electric", r"\bwith\s+both\b[^;]*\band\s+electric\s+motor\b|\bhybrid\b", "Hybrid (internal combustion + electric motor)"),
    ("battery_primary", r"\bprimary\s+cells?\b|\bprimary\s+batter(?:y|ies)\b", "Primary (non-rechargeable) cell/battery"),
    ("battery_secondary", r"\bstorage\s+batter(?:y|ies)\b|\baccumulator\b|\brechargeable\b", "Rechargeable / storage battery"),
    ("hand_operated", r"\bhand[-\s]*(?:operated|driven)\b|\bmanual\b", "Hand-operated / manual"),
    ("power_operated", r"\bpower[-\s]*(?:operated|driven)\b|\bmotor[-\s]*driven\b", "Power-operated / motor-driven"),
    ("oil_liquid_fuel", r"\bkerosene\b|\bliquid\s+fuel\b|\boil[-\s]*fired\b|\boil\s+pressure\b", "Liquid fuel / oil / kerosene"),
    ("gas_fuel", r"\bgas[-\s]*(?:operated|fired)\b|\blpg\b|\bacetylene\b", "Gas-operated"),
)

_INTENDED_USE_CLAUSE_RE = re.compile(
    r"\b(?:of\s+a\s+kind\s+used\s+(?:in|for)|primarily\s+designed\s+(?:to|for)|designed\s+(?:solely\s+)?(?:for|to)|"
    r"suitable\s+for(?:\s+use\s+(?:in|for|with))?|used\s+(?:in|for)|for\s+use\s+(?:in|with|on))\s+"
    r"([a-z0-9][a-z0-9\s,\-/()]{2,55}?)(?=[;:\.]|$)",
    re.IGNORECASE,
)

_RAW_HSN_TOKEN_RE = re.compile(r"\b\d{6,8}\b")


def _clean_phrase(text: str) -> str:
    txt = re.sub(r"\s+", " ", (text or "").strip(" -:;,.")).strip()
    if not txt:
        return ""
    # Strip leading hyphenated tariff tree markers
    txt = re.sub(r"^(?:-+\s*)+", "", txt).strip()
    if not txt:
        return ""
    # Preserve standard acronyms while normalizing all-caps statutory text
    if txt.isupper() or txt.islower():
        words = txt.split()
        out_words: List[str] = []
        for idx, w in enumerate(words):
            core = re.sub(r"[^A-Za-z0-9]", "", w)
            if core.upper() in {"LED", "LCD", "OLED", "PVC", "UPVC", "CPVC", "HDPE", "LDPE", "LLDPE", "PTFE", "ABS", "AC", "DC", "KVA", "KW", "HP", "CC", "RPM", "HZ", "LPG"}:
                out_words.append(w.upper())
            elif idx == 0:
                out_words.append(w.capitalize())
            else:
                out_words.append(w.lower())
        return " ".join(out_words)
    return txt[0].upper() + txt[1:]


def _strip_boilerplate(text: str) -> str:
    if not text:
        return ""
    s = re.sub(r"\bnot\s+elsewhere\s+specified(?:\s+or\s+included)?\b", "", text, flags=re.IGNORECASE)
    s = re.sub(r"\band\s+parts\s+thereof\b", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip(" -:;,.")
    return s


def _recover_statutory_segments(cand: Any, raw: Dict[str, Any]) -> Dict[str, str]:
    """Reads actual statutory hierarchy fields cleanly without relying on synthetic keyword fields."""
    c_obj = getattr(cand, "candidate", cand)
    h4_desc = str(raw.get("heading_4digit_desc") or getattr(c_obj, "heading_4digit_desc", "") or "").strip()
    sub6_desc = str(raw.get("subheading_6digit_desc") or getattr(c_obj, "subheading_6digit_desc", "") or "").strip()
    t8_desc = str(raw.get("tariff_item_desc") or getattr(c_obj, "tariff_item_desc", "") or "").strip()
    stat_desc = str(raw.get("statutory_description") or getattr(c_obj, "description", "") or "").strip()
    chap_title = str(raw.get("chapter_title") or getattr(c_obj, "chapter_title", "") or "").strip()
    hsn_code = str(raw.get("hsn_code") or getattr(c_obj, "hsn_code", "") or "").strip()

    # Recover truncated sub6 stubs (e.g. 'DES' for 'DESIGNED FOR...')
    if sub6_desc and len(sub6_desc) <= 4 and t8_desc and t8_desc.upper().startswith(sub6_desc.upper()):
        sub6_desc = ""

    # Recover intermediate subheading clause from statutory_description when sub6_desc is empty
    if not sub6_desc and stat_desc and " - " in stat_desc:
        mid = stat_desc.split(" - ", 1)[1].strip()
        if t8_desc and mid.upper().endswith(t8_desc.upper()) and len(mid) > len(t8_desc):
            mid = mid[: len(mid) - len(t8_desc)].strip(" -:;")
        if mid and mid.upper() not in {"OTHER", "OTHERS"}:
            sub6_desc = mid

    pos_h4, _, _, _ = extract_statutory_exclusions(h4_desc)
    pos_sub6, _, _, _ = extract_statutory_exclusions(sub6_desc)
    pos_t8, _, _, _ = extract_statutory_exclusions(t8_desc)
    pos_stat, _, _, _ = extract_statutory_exclusions(stat_desc)

    t8_up = (pos_t8 or t8_desc).strip().upper()
    stat_up = (pos_stat or stat_desc).strip().upper()
    is_residual = (t8_up in {"OTHER", "OTHERS"}) or (not t8_up and stat_up in {"OTHER", "OTHERS"})

    return {
        "hsn_code": hsn_code,
        "chapter_code": str(raw.get("chapter_code") or getattr(c_obj, "chapter_code", "") or hsn_code[:2]).zfill(2),
        "chapter_title": chap_title,
        "heading_4digit": hsn_code[:4],
        "subheading_6digit": hsn_code[:6],
        "h4_pos": _strip_boilerplate(pos_h4 or h4_desc),
        "sub6_pos": _strip_boilerplate(pos_sub6 or sub6_desc),
        "t8_pos": _strip_boilerplate(pos_t8 or t8_desc),
        "stat_pos": _strip_boilerplate(pos_stat or stat_desc),
        "is_residual": is_residual,
    }


def _extract_known_state(
    product_intent: Any,
    customer_evidence: Optional[Dict[str, Any]],
) -> Tuple[Set[str], Set[str], Set[str], Set[str]]:
    """
    Returns:
      known_tokens: all normalized tokens from original Stage 1 + prior valid customer evidence
      confirmed_attrs: attribute keys already explicitly answered or known from Stage 1
      unknown_attrs: attribute keys explicitly marked 'I don't know' by customer
      known_materials: confirmed constituent material strings
    """
    ce = customer_evidence or {}
    unknown_attrs: Set[str] = {str(a).lower().strip() for a in (ce.get("unknown_attributes") or []) if str(a).strip()}
    answered_attrs: Set[str] = {str(a).lower().strip() for a in (ce.get("confirmed_attributes") or {}).keys() if str(a).strip()}

    known_parts = [
        str(getattr(product_intent, "raw_description", "") or ""),
        str(getattr(product_intent, "finished_article", "") or ""),
        str(getattr(product_intent, "processing_form", "") or ""),
        str(getattr(product_intent, "product_form", "") or ""),
    ]
    fn = str(getattr(product_intent, "function_use", "") or "")
    if fn and fn.lower().strip() not in {"general commercial goods", "none", "not_applicable"}:
        known_parts.append(fn)
    mats = [str(m).strip() for m in (getattr(product_intent, "constituent_materials", []) or []) if str(m).strip()]
    known_parts.extend(mats)
    for v in (ce.get("confirmed_attributes") or {}).values():
        if isinstance(v, list):
            known_parts.extend(str(x) for x in v)
        elif v is not None:
            known_parts.append(str(v))

    known_text = " ".join(known_parts).lower()
    known_tokens = {
        w for w in re.findall(r"\b[a-z0-9]{2,}\b", known_text)
        if w not in _STOPWORDS_DIFF
    }
    for hy in re.findall(r"\b[a-z0-9]+-[a-z0-9]+\b", known_text):
        known_tokens.add(hy.lower())
        known_tokens.add(hy.replace("-", "").lower())

    confirmed_attrs = set(answered_attrs)
    if mats:
        confirmed_attrs.add("material")
    if getattr(product_intent, "processing_form", None):
        confirmed_attrs.add("processing_state")
    if fn and fn.lower().strip() not in {"general commercial goods", "none", "not_applicable"}:
        confirmed_attrs.add("intended_use")

    return known_tokens, confirmed_attrs, unknown_attrs, {m.lower() for m in mats}


def _collect_distinct_candidate_pool(
    competing_candidates: Sequence[Any],
    raw_records_by_id: Dict[str, Dict[str, Any]],
    max_candidates: int = 12,
) -> List[Tuple[Any, Dict[str, str]]]:
    """Builds a diverse pool of competing candidates preserving distinct headings/subheadings/leaves."""
    items: List[Tuple[Any, Dict[str, str]]] = []
    seen_hsn: Set[str] = set()
    # First pass: distinct subheadings/headings
    seen_sub6: Set[str] = set()
    for c in competing_candidates:
        hsn = str(getattr(getattr(c, "candidate", c), "hsn_code", "") or "").strip()
        if not hsn or hsn in seen_hsn:
            continue
        sub6 = hsn[:6]
        if sub6 not in seen_sub6:
            seen_sub6.add(sub6)
            seen_hsn.add(hsn)
            items.append((c, _recover_statutory_segments(c, raw_records_by_id.get(hsn, {}))))
            if len(items) >= max_candidates:
                return items
    # Second pass: sibling leaves within those subheadings
    for c in competing_candidates:
        hsn = str(getattr(getattr(c, "candidate", c), "hsn_code", "") or "").strip()
        if not hsn or hsn in seen_hsn:
            continue
        seen_hsn.add(hsn)
        items.append((c, _recover_statutory_segments(c, raw_records_by_id.get(hsn, {}))))
        if len(items) >= max_candidates:
            break
    return items


def _build_option_item(value: str, label: str, source_evidence: str, count: int) -> Dict[str, Any]:
    return {
        "value": value,
        "label": label,
        "source_evidence": source_evidence,
        "distinguishes_count": count,
    }


def generate_dynamic_clarification_questions(
    *,
    original_description: str,
    product_intent: Any,
    competing_candidates: Sequence[Any],
    evidence_by_hsn: Dict[str, Dict[str, Any]],
    raw_records_by_id: Dict[str, Dict[str, Any]],
    note_evaluation: Optional[Dict[str, Any]] = None,
    customer_evidence: Optional[Dict[str, Any]] = None,
    max_questions: int = 3,
) -> List[Dict[str, Any]]:
    """
    Discovers missing/ambiguous attributes dynamically by comparing actual competing
    tariff descriptions, extracted Stage 1 attributes, and statutory notes.
    Never returns hardcoded product-specific questions or direct HSN selectors.
    """
    pool = _collect_distinct_candidate_pool(competing_candidates, raw_records_by_id)
    if len(pool) < 2:
        return []

    known_tokens, confirmed_attrs, unknown_attrs, known_materials = _extract_known_state(
        product_intent, customer_evidence
    )
    known_text_low = " ".join(sorted(known_tokens))
    q_label = (original_description or getattr(product_intent, "finished_article", "") or "this product").strip()

    candidate_questions: List[Tuple[int, Dict[str, Any]]] = []
    hi = get_hierarchy_intelligence()

    def _is_blocked_attr(attr_name: str) -> bool:
        a = attr_name.lower().strip()
        return a in unknown_attrs or a in {str(k).lower().strip() for k in ((customer_evidence or {}).get("confirmed_attributes") or {}).keys()}

    # ------------------------------------------------------------------
    # 1. Power / Energy / Light Source / Propulsion Distinctions
    # ------------------------------------------------------------------
    if not _is_blocked_attr("power_or_light_source"):
        per_cand_energy: List[Set[str]] = []
        energy_labels: Dict[str, str] = {}
        energy_hsn_map: Dict[str, List[str]] = {}
        for _, seg in pool:
            txt = f"{seg['sub6_pos']} {seg['t8_pos']} {seg['stat_pos']}".lower()
            hits: Set[str] = set()
            for key, pat, label in _ENERGY_POWER_LIGHT_PATTERNS:
                if re.search(pat, txt, re.IGNORECASE):
                    hits.add(key)
                    energy_labels[key] = label
                    energy_hsn_map.setdefault(key, []).append(seg["hsn_code"])
            per_cand_energy.append(hits)

        union_e = set().union(*per_cand_energy) if per_cand_energy else set()
        common_e = set.intersection(*per_cand_energy) if per_cand_energy else set()
        diff_e = sorted(k for k in (union_e - common_e))
        # Special case: when one sibling requires solely LED and others are non-LED 'Other' within electric
        if "led" in diff_e and len(diff_e) == 1:
            non_led_hsns = [seg["hsn_code"] for (_, seg), hits in zip(pool, per_cand_energy) if "led" not in hits]
            if non_led_hsns:
                energy_labels["non_led"] = "Non-LED / conventional light source"
                energy_hsn_map["non_led"] = non_led_hsns
                diff_e.append("non_led")

        # Filter out options already stated in known_tokens
        active_opts: List[Dict[str, Any]] = []
        if len(diff_e) >= 2:
            already_answered_e = False
            for key in diff_e:
                if key == "electric" and re.search(r"\b(?<!non-)electric(?:al)?\b", known_text_low):
                    already_answered_e = True
                elif key == "non_electrical" and re.search(r"\bnon[-\s]*electric(?:al)?\b", known_text_low):
                    already_answered_e = True
                elif key == "led" and re.search(r"\b(?:led|light[-\s]*emitting\s+diode)\b", known_text_low):
                    already_answered_e = True
                elif key == "non_led" and re.search(r"\b(?:non[-\s]*led|incandescent|halogen|fluorescent)\b", known_text_low):
                    already_answered_e = True
                elif key in known_tokens:
                    already_answered_e = True

            if not already_answered_e:
                for key in diff_e[:6]:
                    lbl = energy_labels[key]
                    hsns = energy_hsn_map.get(key, [])
                    active_opts.append(_build_option_item(
                        value=lbl,
                        label=lbl,
                        source_evidence=f"Matches statutory scope of {len(hsns)} candidate(s)",
                        count=len(hsns),
                    ))
        if len(active_opts) >= 2:
            has_cross_sub6 = len({seg["subheading_6digit"] for _, seg in pool}) > 1
            priority = 95 if has_cross_sub6 else 85
            is_led_split = set(diff_e) <= {"led", "non_led"}
            q_text = (
                f"Which light source is '{q_label}' designed for?"
                if is_led_split
                else f"What power, energy, or operating source applies to '{q_label}'?"
            )
            candidate_questions.append((priority, {
                "question_id": "q_power_or_light_source",
                "attribute": "power_or_light_source",
                "dimension_label": "Light Source" if is_led_split else "Power / Operating Source",
                "question": q_text,
                "why_needed": (
                    f"Competing tariff scopes split on {', '.join(o['label'] for o in active_opts)} "
                    f"across {', '.join(seg['hsn_code'] for _, seg in pool[:4])}."
                ),
                "why_it_matters": "Tariff headings and subheadings legally separate goods by electrical vs non-electrical operation and light/power source.",
                "selection_mode": "single_select",
                "required": True,
                "options": [o["label"] for o in active_opts],
                "option_details": active_opts,
                "allow_other": True,
                "allow_free_text": True,
                "allow_unknown": True,
                "distinguishes_hsn_codes": [seg["hsn_code"] for _, seg in pool],
                "essential": True,
            }))

    # ------------------------------------------------------------------
    # 2. Constituent Material Distinction (only if unconfirmed/ambiguous)
    # ------------------------------------------------------------------
    if not _is_blocked_attr("material") and "material" not in confirmed_attrs:
        mat_sets: List[Set[str]] = []
        mat_hsns: Dict[str, List[str]] = {}
        for _, seg in pool:
            ha = hi.analyze_record({
                "hsn_code": seg["hsn_code"],
                "heading_4digit_desc": seg["h4_pos"],
                "subheading_6digit_desc": seg["sub6_pos"],
                "tariff_item_desc": seg["t8_pos"],
                "statutory_description": seg["stat_pos"],
            })
            stat_sub = (f"{seg['sub6_pos']} {seg['t8_pos']}".strip() or seg["stat_pos"]).lower()
            prep_hits: Set[str] = set()
            for pm in _MATERIAL_PREP_RE.finditer(stat_sub):
                p_clean = re.sub(r"\s+", " ", pm.group(1)).strip()
                if 3 <= len(p_clean) <= 30 and not any(bad in p_clean for bad in ("heading", "chapter", "kind", "other")):
                    prep_hits.add(p_clean)
            cand_mats = set(ha.statutory_materials) | prep_hits
            mat_sets.append(cand_mats)
            for m in cand_mats:
                mat_hsns.setdefault(m, []).append(seg["hsn_code"])

        non_empty = [m for m in mat_sets if m]
        if len(non_empty) >= 2:
            union_m = set().union(*non_empty)
            common_m = set.intersection(*non_empty)
            diff_m = sorted(m for m in (union_m - common_m) if m not in known_materials and m not in known_tokens)
            if len(diff_m) >= 2:
                opts = [
                    _build_option_item(
                        value=_clean_phrase(m),
                        label=_clean_phrase(m),
                        source_evidence=f"Statutory material clause in {len(mat_hsns.get(m, []))} candidate(s)",
                        count=len(mat_hsns.get(m, [])),
                    )
                    for m in diff_m[:6]
                ]
                candidate_questions.append((92, {
                    "question_id": "q_material",
                    "attribute": "material",
                    "dimension_label": "Constituent Material",
                    "question": f"What is the primary constituent material of '{q_label}'?",
                    "why_needed": (
                        f"Competing tariff chapters/subheadings depend on constituent material "
                        f"({', '.join(o['label'] for o in opts[:4])})."
                    ),
                    "why_it_matters": "GST tariff chapters and headings depend on the primary constituent material.",
                    "selection_mode": "single_select",
                    "required": True,
                    "options": [o["label"] for o in opts],
                    "option_details": opts,
                    "allow_other": True,
                    "allow_free_text": True,
                    "allow_unknown": True,
                    "distinguishes_hsn_codes": [seg["hsn_code"] for _, seg in pool],
                    "essential": True,
                }))

    # ------------------------------------------------------------------
    # 3. Numerical Rating / Capacity / Dimension Thresholds
    # ------------------------------------------------------------------
    if not _is_blocked_attr("numeric_rating"):
        q_nums = extract_query_numeric_values(known_text_low)
        num_opts: List[Dict[str, Any]] = []
        seen_raw_num: Set[str] = set()
        for _, seg in pool:
            cs = extract_numeric_constraints(f"{seg['t8_pos']} {seg['sub6_pos']} {seg['stat_pos']}")
            for nc in cs:
                lbl = _clean_phrase(nc.raw_text)
                if lbl and lbl.lower() not in seen_raw_num:
                    seen_raw_num.add(lbl.lower())
                    num_opts.append(_build_option_item(
                        value=lbl,
                        label=lbl,
                        source_evidence=f"Statutory threshold in {seg['hsn_code']}",
                        count=1,
                    ))
        if num_opts and not q_nums:
            candidate_questions.append((90, {
                "question_id": "q_numeric_rating",
                "attribute": "numeric_rating",
                "dimension_label": "Technical Rating / Capacity / Size",
                "question": f"Which technical rating, capacity, or dimension applies to '{q_label}'?",
                "why_needed": "Competing tariff items are legally partitioned by numerical thresholds in the schedule.",
                "why_it_matters": "Subheadings separate goods by exact capacity, power rating, weight, or dimensions.",
                "selection_mode": "single_select",
                "required": True,
                "options": [o["label"] for o in num_opts[:6]],
                "option_details": num_opts[:6],
                "allow_other": True,
                "allow_free_text": True,
                "allow_unknown": True,
                "distinguishes_hsn_codes": [seg["hsn_code"] for _, seg in pool],
                "essential": True,
            }))

    # ------------------------------------------------------------------
    # 4. Statutory Note Conditions (from evaluate_statutory_notes)
    # ------------------------------------------------------------------
    if note_evaluation:
        for ne in (note_evaluation.get("note_evaluations") or []):
            if ne.get("effect") != "CONDITIONAL":
                continue
            rule_id = str(ne.get("rule_id") or "note").lower()
            attr_k = f"note_condition_{rule_id}"
            if _is_blocked_attr(attr_k):
                continue
            # Extract condition words from reason or matching rule
            cond_matches = re.findall(r"requires\s+\[([^\]]+)\]", str(ne.get("reason") or ""))
            cond_vals: List[str] = []
            if cond_matches:
                cond_vals = [
                    _clean_phrase(x.strip(" '\""))
                    for x in cond_matches[0].split(",")
                    if x.strip(" '\"") and x.strip(" '\"").lower() not in known_tokens
                ]
            if cond_vals:
                opts = [
                    _build_option_item(v, v, f"Statutory note condition ({ne.get('source_note', '')})", 1)
                    for v in cond_vals[:5]
                ]
                candidate_questions.append((88, {
                    "question_id": f"q_{attr_k}",
                    "attribute": attr_k,
                    "dimension_label": "Statutory Legal Note Condition",
                    "question": f"Does '{q_label}' satisfy {ne.get('source_note', 'the applicable statutory note')} ({', '.join(cond_vals[:3])})?",
                    "why_needed": str(ne.get("reason") or "Required by applicable Section/Chapter Note."),
                    "why_it_matters": f"Legal verification under {ne.get('source_note', 'Chapter Note')} requires confirming this condition.",
                    "selection_mode": "single_select",
                    "required": True,
                    "options": [o["label"] for o in opts],
                    "option_details": opts,
                    "allow_other": True,
                    "allow_free_text": True,
                    "allow_unknown": True,
                    "distinguishes_hsn_codes": [seg["hsn_code"] for _, seg in pool],
                    "essential": True,
                }))

    # ------------------------------------------------------------------
    # 5. Construction / Processing State / Completeness (Statutory Text Only!)
    # ------------------------------------------------------------------
    for attr_name, cue_words in ATTRIBUTE_CUE_VOCAB.items():
        if attr_name == "intended_use" or _is_blocked_attr(attr_name) or attr_name in confirmed_attrs:
            continue
        per_cand_hits: List[Set[str]] = []
        cue_hsn_map: Dict[str, List[str]] = {}
        for _, seg in pool:
            # Evaluate strictly over statutory descriptions (never synthetic keywords)
            stat_txt = f"{seg['h4_pos']} {seg['sub6_pos']} {seg['t8_pos']}".lower()
            hits: Set[str] = set()
            for w in cue_words:
                if w.startswith("not "):
                    if re.search(rf"\b{re.escape(w)}\b", stat_txt):
                        hits.add(w)
                else:
                    # Do not let "not <w>" or "non-<w>" count as positive <w>
                    masked_txt = re.sub(rf"\b(?:not\s+|non[-\s]+){re.escape(w)}\b", " ", stat_txt)
                    if re.search(rf"\b{re.escape(w)}\b", masked_txt):
                        hits.add(w)
            per_cand_hits.append(hits)
            for h in hits:
                cue_hsn_map.setdefault(h, []).append(seg["hsn_code"])

        union_h = set().union(*per_cand_hits) if per_cand_hits else set()
        common_h = set.intersection(*per_cand_hits) if per_cand_hits else set()
        diff_h = sorted(w for w in (union_h - common_h) if not re.search(rf"\b{re.escape(w)}\b", known_text_low))
        non_matching_exists = len(diff_h) == 1 and any(diff_h[0] not in h for h in per_cand_hits)
        if len(diff_h) >= 2 or (non_matching_exists and (any(seg["is_residual"] for _, seg in pool) or attr_name in {"construction", "processing_state", "product_completeness"})):
            opts = [
                _build_option_item(
                    value=_clean_phrase(w),
                    label=_clean_phrase(w),
                    source_evidence=f"Statutory {attr_name.replace('_', ' ')} term in {len(cue_hsn_map.get(w, []))} candidate(s)",
                    count=len(cue_hsn_map.get(w, [])),
                )
                for w in diff_h[:5]
            ]
            if len(diff_h) == 1 and non_matching_exists:
                w0 = diff_h[0]
                neg_label = f"Not {w0} / other"
                # Prefer actual statutory negation phrase if present in a non-matching candidate
                for (_, seg), hits in zip(pool, per_cand_hits):
                    if w0 not in hits:
                        st_low = f"{seg['sub6_pos']} {seg['t8_pos']}".lower()
                        nm = re.search(rf"\b(?:not\s+{re.escape(w0)}|un{re.escape(w0)}|non[-\s]+{re.escape(w0)})\b", st_low)
                        if nm:
                            neg_label = _clean_phrase(nm.group(0))
                            break
                opts.append(_build_option_item(
                    value=neg_label,
                    label=neg_label,
                    source_evidence="Contrasting statutory state/category",
                    count=sum(1 for h in per_cand_hits if w0 not in h),
                ))
            dim_lbl = attr_name.replace("_", " ").title()
            candidate_questions.append((78, {
                "question_id": f"q_{attr_name}",
                "attribute": attr_name,
                "dimension_label": dim_lbl,
                "question": f"Which {attr_name.replace('_', ' ')} describes '{q_label}'?",
                "why_needed": f"Competing statutory descriptions separate on {attr_name.replace('_', ' ')}: {', '.join(o['label'] for o in opts)}.",
                "why_it_matters": f"Tariff classification depends on {attr_name.replace('_', ' ')} under GIR 1 & GIR 6.",
                "selection_mode": "single_select",
                "required": len(candidate_questions) == 0,
                "options": [o["label"] for o in opts],
                "option_details": opts,
                "allow_other": True,
                "allow_free_text": True,
                "allow_unknown": True,
                "distinguishes_hsn_codes": [seg["hsn_code"] for _, seg in pool],
                "essential": len(candidate_questions) == 0,
            }))

    # ------------------------------------------------------------------
    # 6. Dynamic Intended-Use / Functional Clause Extraction (Open-Vocabulary!)
    # ------------------------------------------------------------------
    if not _is_blocked_attr("intended_use") and "intended_use" not in confirmed_attrs:
        use_phrases: Dict[str, List[str]] = {}
        for _, seg in pool:
            txt = f"{seg['sub6_pos']}; {seg['t8_pos']}"
            for m in _INTENDED_USE_CLAUSE_RE.finditer(txt):
                phrase = _clean_phrase(m.group(1))
                p_toks = {t for t in re.findall(r"[a-z0-9]{3,}", phrase.lower()) if t not in _STOPWORDS_DIFF}
                if phrase and len(p_toks) >= 1 and not (p_toks <= known_tokens):
                    use_phrases.setdefault(phrase, []).append(seg["hsn_code"])
        if len(use_phrases) >= 2 or (len(use_phrases) == 1 and any(seg["is_residual"] for _, seg in pool)):
            opts = [
                _build_option_item(
                    value=ph,
                    label=ph,
                    source_evidence=f"Intended-use scope in {len(hsns)} candidate(s)",
                    count=len(hsns),
                )
                for ph, hsns in list(use_phrases.items())[:5]
            ]
            if len(use_phrases) == 1 and any(seg["is_residual"] for _, seg in pool):
                opts.append(_build_option_item(
                    value="General / other application",
                    label="General / other application",
                    source_evidence="Residual tariff item",
                    count=sum(1 for _, seg in pool if seg["is_residual"]),
                ))
            candidate_questions.append((76, {
                "question_id": "q_intended_use",
                "attribute": "intended_use",
                "dimension_label": "Intended Use / Application",
                "question": f"What is the intended use or application of '{q_label}'?",
                "why_needed": "Competing tariff descriptions distinguish specific end-use or target apparatus.",
                "why_it_matters": "Statutory subheadings classify articles by specific end-use where specified.",
                "selection_mode": "multi_select" if len(opts) >= 3 else "single_select",
                "required": False,
                "options": [o["label"] for o in opts],
                "option_details": opts,
                "allow_other": True,
                "allow_free_text": True,
                "allow_unknown": True,
                "distinguishes_hsn_codes": [seg["hsn_code"] for _, seg in pool],
                "essential": False,
            }))

    # ------------------------------------------------------------------
    # 7. Universal Runtime Statutory Clause Diff (Handles ANY Unseen Attribute!)
    # ------------------------------------------------------------------
    if not _is_blocked_attr("statutory_specification"):
        # Compute contrasting leaf / subheading clauses after removing shared heading & query tokens
        diff_options: List[Dict[str, Any]] = []
        seen_opt_norm: Set[str] = set()
        has_residual = any(seg["is_residual"] for _, seg in pool)
        specific_clauses: List[Tuple[str, str]] = []
        for _, seg in pool:
            if seg["is_residual"]:
                # If sub6 itself carries a distinguishing phrase (not 'OTHER' and not identical across pool), include sub6
                if seg["sub6_pos"] and seg["sub6_pos"].upper() not in {"OTHER", "OTHERS"}:
                    clause = seg["sub6_pos"]
                else:
                    continue
            else:
                clause = seg["t8_pos"] or seg["sub6_pos"] or seg["stat_pos"]
            cleaned = _clean_phrase(clause)
            norm = re.sub(r"[^a-z0-9\s]", "", cleaned.lower()).strip()
            if not norm or norm in {"other", "others"} or norm in seen_opt_norm:
                continue
            # Ensure the clause contains at least one token not already confirmed in known_tokens
            c_toks = {t for t in norm.split() if t not in _STOPWORDS_DIFF and len(t) >= 2}
            if c_toks and (c_toks - known_tokens):
                seen_opt_norm.add(norm)
                specific_clauses.append((cleaned, seg["hsn_code"]))

        for cleaned, hsn in specific_clauses[:5]:
            diff_options.append(_build_option_item(
                value=cleaned,
                label=cleaned,
                source_evidence=f"Statutory clause in {hsn}",
                count=1,
            ))
        if has_residual and len(specific_clauses) >= 1:
            diff_options.append(_build_option_item(
                value="None of the above / other type",
                label="None of the above / other type",
                source_evidence="Residual statutory tariff category",
                count=sum(1 for _, seg in pool if seg["is_residual"]),
            ))

        if len(diff_options) >= 2:
            # Priority lower than explicit dimensions unless no explicit dimension matched
            prio = 82 if not candidate_questions else 65
            candidate_questions.append((prio, {
                "question_id": "q_statutory_specification",
                "attribute": "statutory_specification",
                "dimension_label": "Tariff Specification",
                "question": f"Which statutory product specification best matches '{q_label}'?",
                "why_needed": (
                    f"Competing tariff items under {', '.join(sorted({seg['heading_4digit'] for _, seg in pool})[:3])} "
                    f"differ by these statutory specifications."
                ),
                "why_it_matters": "GIR 1 and GIR 6 require matching the most specific statutory description.",
                "selection_mode": "single_select",
                "required": len(candidate_questions) == 0,
                "options": [o["label"] for o in diff_options],
                "option_details": diff_options,
                "allow_other": True,
                "allow_free_text": True,
                "allow_unknown": True,
                "distinguishes_hsn_codes": [seg["hsn_code"] for _, seg in pool],
                "essential": len(candidate_questions) == 0,
            }))

    # Sort by priority desc, deduplicate by attribute, cap at max_questions
    candidate_questions.sort(key=lambda x: -x[0])
    out: List[Dict[str, Any]] = []
    seen_attrs: Set[str] = set()
    for _, q in candidate_questions:
        attr = q["attribute"]
        if attr in seen_attrs:
            continue
        seen_attrs.add(attr)
        # Ensure top question is marked essential & required
        q["essential"] = len(out) == 0
        q["required"] = len(out) == 0
        out.append(q)
        if len(out) >= max_questions:
            break

    return out


def validate_and_normalize_clarification_answers(
    new_answers: Optional[Dict[str, Any]],
    previous_confirmed: Optional[Dict[str, Any]] = None,
    previous_unknown: Optional[Sequence[str]] = None,
    previous_history: Optional[Sequence[Dict[str, Any]]] = None,
    required_attributes: Optional[Sequence[str]] = None,
    round_number: int = 1,
) -> Dict[str, Any]:
    """
    Validates customer clarification answers, distinguishes original vs customer-supplied
    evidence, handles single-select / multi-select / free-text / Other / I don't know,
    and strips raw HSN-code forcing so customer inputs never directly select an HSN.
    """
    confirmed: Dict[str, Any] = dict(previous_confirmed or {})
    unknown_attrs: List[str] = list(dict.fromkeys(str(a) for a in (previous_unknown or []) if str(a).strip()))
    history: List[Dict[str, Any]] = list(previous_history or [])
    errors: List[str] = []

    raw_answers = dict(new_answers or {})
    if not raw_answers and not confirmed and not unknown_attrs:
        errors.append("No clarification answers provided.")

    for attr_raw, val in raw_answers.items():
        attr = str(attr_raw or "").strip()
        if not attr:
            continue

        answer_type = "single_select"
        is_unknown = False
        raw_val: Any = val
        normalized_vals: List[str] = []

        if isinstance(val, dict):
            answer_type = str(val.get("answer_type") or "single_select").strip().lower()
            is_unknown = bool(val.get("is_unknown")) or answer_type == "unknown"
            if answer_type == "other":
                other_txt = str(val.get("other_text") or val.get("value") or "").strip()
                if not other_txt or other_txt.lower() == "other":
                    errors.append(f"Please specify details for 'Other' on '{attr}'.")
                    continue
                normalized_vals = [other_txt]
            elif answer_type == "multi_select":
                raw_list = val.get("values") if val.get("values") is not None else val.get("value")
                if isinstance(raw_list, list):
                    normalized_vals = [str(x).strip() for x in raw_list if str(x).strip()]
                elif raw_list is not None and str(raw_list).strip():
                    normalized_vals = [str(raw_list).strip()]
            else:
                v_str = str(val.get("value") or "").strip()
                if v_str.lower() in _UNKNOWN_MARKERS:
                    is_unknown = True
                    answer_type = "unknown"
                elif v_str:
                    normalized_vals = [v_str]
        elif isinstance(val, list):
            answer_type = "multi_select"
            cleaned_list = [str(x).strip() for x in val if str(x).strip()]
            if any(x.lower() in _UNKNOWN_MARKERS for x in cleaned_list) and len(cleaned_list) == 1:
                is_unknown = True
                answer_type = "unknown"
            else:
                normalized_vals = [x for x in cleaned_list if x.lower() not in _UNKNOWN_MARKERS]
        elif val is not None:
            v_str = str(val).strip()
            if not v_str:
                continue
            if v_str.lower() in _UNKNOWN_MARKERS:
                is_unknown = True
                answer_type = "unknown"
            else:
                normalized_vals = [v_str]

        # Never allow customer input to directly force an HSN code
        sanitized_vals: List[str] = []
        for nv in normalized_vals:
            cleaned_nv = _RAW_HSN_TOKEN_RE.sub("", nv).strip(" -:;,")
            if cleaned_nv:
                sanitized_vals.append(cleaned_nv)
        if not is_unknown and normalized_vals and not sanitized_vals:
            errors.append(
                f"Answer for '{attr}' contains only an HSN code; please describe the product attribute instead."
            )
            continue

        if is_unknown:
            if attr not in unknown_attrs:
                unknown_attrs.append(attr)
            confirmed.pop(attr, None)
            history.append({
                "round": round_number,
                "attribute": attr,
                "answer_type": "unknown",
                "raw_answer": raw_val,
                "normalized_values": [],
                "is_unknown": True,
            })
        elif sanitized_vals:
            if attr in unknown_attrs:
                unknown_attrs.remove(attr)
            confirmed[attr] = sanitized_vals if len(sanitized_vals) > 1 else sanitized_vals[0]
            history.append({
                "round": round_number,
                "attribute": attr,
                "answer_type": answer_type,
                "raw_answer": raw_val,
                "normalized_values": sanitized_vals,
                "is_unknown": False,
            })

    # Validate required attributes if specified
    for req_attr in (required_attributes or []):
        ra = str(req_attr).strip()
        if ra and ra not in confirmed and ra not in unknown_attrs:
            errors.append(f"Required clarification question '{ra}' must be answered or marked 'I don't know'.")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "confirmed_attributes": confirmed,
        "unknown_attributes": unknown_attrs,
        "evidence_history": history,
    }


def compute_candidate_reevaluation_diff(
    original_pool: Sequence[Dict[str, Any]],
    new_evidence_by_hsn: Dict[str, Dict[str, Any]],
    contradicted_reasons: Sequence[str],
    raw_records_by_id: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Identifies which candidates from the preserved Stage 2 pool are now
    SUPPORTED, CONTRADICTED, or STILL_UNRESOLVED after incorporating customer evidence.
    """
    supported: List[Dict[str, Any]] = []
    contradicted: List[Dict[str, Any]] = []
    still_unresolved: List[Dict[str, Any]] = []

    contra_map: Dict[str, str] = {}
    for reason in contradicted_reasons:
        m = re.match(r"HSN\s+(\d+)\s+CONTRADICTED:\s*(.+)$", str(reason))
        if m:
            contra_map[m.group(1)] = m.group(2)

    seen_hsn: Set[str] = set()
    for item in original_pool:
        hsn = str(item.get("hsn_code") or "").strip()
        if not hsn or hsn in seen_hsn:
            continue
        seen_hsn.add(hsn)
        ev = new_evidence_by_hsn.get(hsn, {})
        raw = raw_records_by_id.get(hsn, item)
        t_desc = str(raw.get("tariff_item_desc") or item.get("tariff_item_desc") or raw.get("statutory_description") or item.get("hsn_description") or "")
        st = ev.get("status", "")
        if st == "CONTRADICTED" or hsn in contra_map or ev.get("role_mismatch") in ("finished_article_vs_raw_form", "article_vs_machinery_or_accessory_object"):
            contradicted.append({
                "hsn_code": hsn,
                "tariff_item_desc": t_desc,
                "reasons": list(ev.get("contradictions") or ([contra_map[hsn]] if hsn in contra_map else [ev.get("role_mismatch", "Contradicted by new evidence")])),
            })
        elif st == "SUPPORTED":
            supported.append({
                "hsn_code": hsn,
                "tariff_item_desc": t_desc,
                "status": st,
                "compatibility_level": ev.get("compatibility_level", ""),
                "matching_attributes": list(ev.get("article_matches") or []) + list(ev.get("statutory_material_matches") or []),
            })
        else:
            still_unresolved.append({
                "hsn_code": hsn,
                "tariff_item_desc": t_desc,
                "status": st or "INSUFFICIENT_EVIDENCE",
                "missing_attributes": list(ev.get("missing_attributes") or []),
                "unconfirmed_qualifiers": list(ev.get("unconfirmed_statutory_qualifiers") or []),
            })

    return {
        "preserved_original_pool_count": len(seen_hsn),
        "supported": supported,
        "contradicted": contradicted,
        "still_unresolved": still_unresolved,
    }
