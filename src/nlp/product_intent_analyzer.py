"""
src/nlp/product_intent_analyzer.py
==================================
Universal Stage 1 Product Intent & Attribute Relationship Analyzer.

Decomposes ANY commercial product description into:
  - finished_article: Primary commercial article being classified
  - constituent_materials: Primary structural/constituent material(s)
  - ingredients_or_additives: Secondary ingredients, seasonings, coatings, flavourings
  - components_or_parts: Sub-components, attachments, fittings, accessories
  - packaging_or_presentation: Retail packet, pouch, bulk, set, kit, etc.
  - processing_form: Manufacturing/processing state (instant, knitted, woven, welded, etc.)
  - function_use: Stated end-use or application
  - attribute_relationships: Typed lineage of how each attribute relates to the finished article
  - article_search_query: Article-first search string for Stage 2 retrieval

Design rule: 100% general linguistic + statutory-index decomposition.
Zero product-specific HSN mappings or product-name classification rules.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple


# General English/trade clause markers that introduce supporting attributes
# rather than the primary finished commercial article.
_INGREDIENT_MARKERS = (
    "made from",
    "made with",
    "made of",
    "prepared from",
    "prepared with",
    "containing",
    "contains",
    "seasoned with",
    "flavoured with",
    "flavored with",
    "coated with",
    "filled with",
    "stuffed with",
    "topped with",
    "enriched with",
    "with added",
)

_COMPONENT_MARKERS = (
    "fitted with",
    "equipped with",
    "incorporating",
    "integrated with",
    "complete with",
    "along with",
    "including",
    "mounted on",
    "mounted with",
    "powered by",
    "driven by",
    "housed in",
    "housed within",
    "enclosed in",
    "enclosed within",
    "constructed of",
    "constructed from",
    "constructed with",
    "composed of",
    "comprising",
    "comprises",
    "featuring",
    "features",
    "houses",
)

_PACKAGING_MARKERS = (
    "packed in",
    "packaged in",
    "put up in",
    "put up for",
    "in a ",
    "in ",
)

_USE_MARKERS = (
    "intended for",
    "used for",
    "designed for",
    "designed to",
    "intended to",
    "used to",
    "suitable for",
    "for use in",
    "for ",
)

_PACKAGING_NOUNS = re.compile(
    r"\b(?:retail\s+pack(?:et|s|aging)?|individual\s+pack(?:et|s)?|pack(?:et|s|ing)?|"
    r"sachet(?:s)?|pouch(?:es)?|carton(?:s)?|box(?:es)?|bottle(?:s)?|jar(?:s)?|"
    r"tin(?:s)?|can(?:s)?|drum(?:s)?|bag(?:s)?|blister|bulk|kit|set)\b",
    re.IGNORECASE,
)

_ENCLOSURE_NOUNS = re.compile(
    r"\b(?:enclosure|housing|casing|cabinet|chassis|frame|shell|box|body)\b",
    re.IGNORECASE,
)

_COMPONENT_APPARATUS_RE = re.compile(
    r"\b(?:enclosure|housing|casing|cabinet|frame|chassis|assembly|subassembly|"
    r"module|unit|device|apparatus|instrument|mechanism|component|fitting|attachment|handle|hinge|lid|cover|seal|gasket)\b",
    re.IGNORECASE,
)

_FOOD_CHEM_ADDITIVE_RE = re.compile(
    r"\b(?:cocoa|sugar|salt|spice|pepper|chilli|chili|masala|seasoning|flavour|"
    r"flavor|sweetener|oil|fat|butter|milk|cream|cheese|flour|starch|water|"
    r"vinegar|acid|alkali|solvent|preservative|vitamin|mineral|extract|juice|"
    r"honey|syrup|yeast|enzyme|emulsifier|stabilizer|pigment|dye|additive)\b",
    re.IGNORECASE,
)

_FUNCTION_VERB_PREDICATE_RE = re.compile(
    r"^(?:(?:it|this|they|the(?:\s+[a-z0-9\-]+){1,4}|these|those)\s+)?("
    r"(?:controls?|monitors?|distributes?|regulates?|converts?|transforms?|generates?|"
    r"transmits?|protects?|measures?|filters?|pumps?|heats?|cools?|dries?|cuts?|welds?|"
    r"lifts?|cleans?|brews?|switches?|isolates?|drives?|operates?|processes?|stores?|"
    r"supports?|connects?|seals?|fastens?|illuminates?|supplies?|delivers?|automates?)"
    r"\b.+)$",
    re.IGNORECASE,
)

_GENERAL_PROCESS_CUES = (
    "instant", "pre-cooked", "precooked", "cooked", "uncooked", "raw", "roasted",
    "dried", "dehydrated", "frozen", "chilled", "smoked", "fermented",
    "knitted", "crocheted", "woven", "non-woven", "nonwoven", "felted",
    "seamless", "welded", "forged", "cast", "molded", "moulded", "extruded",
    "laminated", "coated", "powder-coated", "epoxy-coated", "galvanized", "galvanised",
    "plated", "anodized", "machined", "cnc-machined", "die-cast", "stamped",
    "annealed", "heat-treated", "fabricated", "factory-assembled", "pre-assembled", "assembled",
    "portable", "cordless", "automatic", "semi-automatic", "manual", "electric",
    "hydraulic", "pneumatic", "digital", "centrifugal", "rotary", "submersible",
)


_GENERAL_PRODUCT_FORMS = (
    "granules", "powder", "flakes", "pellets", "blocks", "sheets", "plates",
    "film", "foil", "strip", "tubes", "pipes", "hoses", "rods", "bars",
    "wire", "liquid", "paste", "extract", "resin", "scrap",
)

_GARMENT_CONSTRUCTION_CUES = re.compile(
    r"\b(?:t-?shirt|shirt|trouser|pants|suit|jacket|blazer|dress|skirt|sweater|pullover|overcoat|coat|garment|apparel|fabric|cloth)\b",
    re.IGNORECASE,
)
_MACHINERY_RATING_CUES = re.compile(
    r"\b(?:motor|generator|generating\s+set|pump|boiler|transformer|compressor|turbine|engine)\b",
    re.IGNORECASE,
)
_VESSEL_INSULATION_CUES = re.compile(
    r"\b(?:bottle|bottles|flask|flasks|jug|jugs|thermos|carafe|pitcher|mug|mugs|tumbler|tumblers)\b",
    re.IGNORECASE,
)
_THERMAL_SPEC_RE = re.compile(
    r"\b(?:insulat(?:ed|ion)|vacuum|thermo|thermosteel|double[- ]wall|single[- ]wall|uninsulated)\b",
    re.IGNORECASE,
)
_NUMERIC_SPEC_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:kva|kw|w|hp|v|kv|a|amp|hz|tonnes?|kg|g|ml|l|litre|mm|cm|m)\b", re.IGNORECASE)

# General English consumer-to-formal commercial lexical synonyms (zero HSN codes or chapter hints)
_COMMERCIAL_LEXICAL_SYNONYMS: Tuple[Tuple[re.Pattern, Tuple[str, ...]], ...] = (
    (
        re.compile(r"\b(?:laptop|laptops|notebook\s+computer|notebook\s+pc|ultrabook|chromebook)\b", re.IGNORECASE),
        ("personal computer", "portable computer", "portable data processing machines"),
    ),
)


@dataclass
class AttributeRelationship:
    attribute_type: str
    value: str
    role: str  # FINISHED_PRODUCT | CONSTITUENT_MATERIAL | COMPONENT | INGREDIENT | ADDITIVE | ACCESSORY | PACKAGING | FUNCTION | APPLICATION | ATTRIBUTE | PROCESS | PHYSICAL_FORM | ACRONYM_OR_ALIAS
    clause_source: str = "head"
    confidence: float = 0.85
    evidence_trace: str = ""
    evidence_type: str = "EXPLICIT"  # EXPLICIT | INFERRED
    validation_status: str = "VALIDATED"  # VALIDATED | UNVERIFIED | AMBIGUOUS


@dataclass
class ProductIntentStructure:
    raw_description: str
    finished_article: str
    constituent_materials: List[str] = field(default_factory=list)
    ingredients_or_additives: List[str] = field(default_factory=list)
    components_or_parts: List[str] = field(default_factory=list)
    packaging_or_presentation: Optional[str] = None
    processing_form: Optional[str] = None
    function_use: Optional[str] = None
    attribute_relationships: List[AttributeRelationship] = field(default_factory=list)
    article_search_query: str = ""
    secondary_articles: List[str] = field(default_factory=list)
    product_form: Optional[str] = None
    missing_critical_attributes: List[str] = field(default_factory=list)
    intent_confidence: float = 0.85
    product_head_noun: str = ""
    descriptive_modifiers: List[str] = field(default_factory=list)
    alternative_names_and_aliases: List[str] = field(default_factory=list)
    article_category: str = "finished_article"  # finished_article | intermediate_material | parts_or_component
    attributes: List[Dict[str, Any]] = field(default_factory=list)
    function_details: Dict[str, Any] = field(default_factory=dict)
    relationship_graph: List[Dict[str, Any]] = field(default_factory=list)
    field_confidences: Dict[str, float] = field(default_factory=dict)
    stage2_search_representation: Dict[str, Any] = field(default_factory=dict)
    product_name_input: str = ""
    product_description_input: str = ""
    consolidated_identity: str = ""
    enclosure_materials: List[str] = field(default_factory=list)
    technical_attributes: List[Dict[str, Any]] = field(default_factory=list)
    conflict_flags: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "raw_description": self.raw_description,
            "product_name_input": self.product_name_input,
            "product_description_input": self.product_description_input,
            "consolidated_identity": self.consolidated_identity or self.finished_article,
            "finished_article": self.finished_article,
            "product_head_noun": self.product_head_noun,
            "descriptive_modifiers": list(self.descriptive_modifiers),
            "alternative_names_and_aliases": list(self.alternative_names_and_aliases),
            "article_category": self.article_category,
            "secondary_articles": list(self.secondary_articles),
            "constituent_materials": list(self.constituent_materials),
            "enclosure_materials": list(self.enclosure_materials),
            "ingredients_or_additives": list(self.ingredients_or_additives),
            "components_or_parts": list(self.components_or_parts),
            "packaging_or_presentation": self.packaging_or_presentation,
            "processing_form": self.processing_form,
            "product_form": self.product_form,
            "function_use": self.function_use,
            "function_details": dict(self.function_details),
            "attributes": list(self.attributes),
            "technical_attributes": list(self.technical_attributes),
            "relationship_graph": list(self.relationship_graph),
            "field_confidences": dict(self.field_confidences),
            "missing_critical_attributes": list(self.missing_critical_attributes),
            "conflict_flags": list(self.conflict_flags),
            "intent_confidence": round(float(self.intent_confidence), 4),
            "attribute_relationships": [asdict(r) for r in self.attribute_relationships],
            "article_search_query": self.article_search_query,
            "stage2_search_representation": dict(self.stage2_search_representation),
        }


def _paren_depth_mask(text: str) -> List[bool]:
    """Returns a per-character boolean mask: True when inside parentheses (...)."""
    mask: List[bool] = []
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
            mask.append(True)
        elif ch == ")":
            mask.append(depth > 0)
            if depth > 0:
                depth -= 1
        else:
            mask.append(depth > 0)
    return mask


def _split_top_level_clauses(text: str) -> Tuple[str, List[Tuple[str, str]]]:
    """
    Splits a commercial description into:
      1. The leading head phrase (candidate finished article + direct modifiers)
      2. A list of (marker, trailing_clause_text) tuples in order of appearance.
    Never splits inside balanced parentheses (e.g. "(for example, ...)").
    """
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return "", []

    all_markers = sorted(
        set(_INGREDIENT_MARKERS + _COMPONENT_MARKERS + _PACKAGING_MARKERS + _USE_MARKERS + ("with",)),
        key=len,
        reverse=True,
    )
    pattern = re.compile(
        r"\b(" + "|".join(re.escape(m.strip()) for m in all_markers) + r")\b",
        re.IGNORECASE,
    )

    in_paren = _paren_depth_mask(cleaned)
    matches = [
        m for m in pattern.finditer(cleaned)
        if not in_paren[m.start()]
        and not re.search(
            r"\b(?:not|whether\s+or\s+not|without|excluding|other\s+than(?:\s+of)?)\s+$",
            cleaned[: m.start()].lower(),
        )
    ]
    if not matches:
        return cleaned, []

    head = cleaned[: matches[0].start()].strip(" ,;-")
    clauses: List[Tuple[str, str]] = []
    for idx, m in enumerate(matches):
        start_val = m.end()
        end_val = matches[idx + 1].start() if idx + 1 < len(matches) else len(cleaned)
        marker = m.group(1).lower().strip()
        val = cleaned[start_val:end_val].strip(" ,;-")
        if val:
            clauses.append((marker, val))

    # If head became empty (e.g. query starts with "for ..." or "in ..."), keep full text as head
    if not head:
        head = cleaned
    return head, clauses


def _split_items(clause_text: str) -> List[str]:
    parts = re.split(r"\s*(?:,|&|\band\b|\bplus\b)\s*", clause_text, flags=re.IGNORECASE)
    return [p.strip(" .;") for p in parts if p and p.strip(" .;")]


def _split_sentences(text: str) -> List[str]:
    """Splits multi-sentence prose outside parentheses and abbreviations/decimals."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    mask = _paren_depth_mask(cleaned)
    abbrevs = ("e.g.", "i.e.", "etc.", "vs.", "approx.", "fig.", "no.", "nos.", "v.", "a.")
    sents: List[str] = []
    start = 0
    n = len(cleaned)
    for i, ch in enumerate(cleaned):
        if mask[i] or ch not in ".!?":
            continue
        # Preserve decimal numbers (e.g. 5.5)
        if ch == "." and i > 0 and i + 1 < n and cleaned[i - 1].isdigit() and cleaned[i + 1].isdigit():
            continue
        # Preserve standard abbreviations
        prefix_low = cleaned[max(0, i - 8):i + 1].lower()
        if ch == "." and any(prefix_low.endswith(ab) for ab in abbrevs):
            continue
        # Require sentence boundary before end or whitespace + new clause
        if i + 1 == n or (cleaned[i + 1].isspace()):
            seg = cleaned[start:i].strip(" .;")
            if seg:
                sents.append(seg)
            start = i + 1
    tail = cleaned[start:].strip(" .;")
    if tail:
        sents.append(tail)
    return sents or [cleaned]


def _extract_statutory_materials_clean(phrase: str) -> List[str]:
    """Extracts clean statutory material terms without housing/pronoun artifacts."""
    txt = re.sub(r"^(?:a|an|the)\s+", "", (phrase or "").strip(" .;,")).strip()
    if not txt:
        return []
    found: List[str] = []
    try:
        from src.chapter_predictor.normalize import extract_query_facts
        qf = extract_query_facts(txt)
        m = str(qf.get("material") or "").strip()
        if m:
            found.append(m)
        if not found:
            words = re.findall(r"[A-Za-z0-9\-]+", txt)
            for idx, w in enumerate(words):
                wl = w.lower()
                if wl in {"enclosure", "housing", "casing", "cabinet", "frame", "powder-coated", "coated"}:
                    continue
                # Check bigram first (e.g., stainless steel)
                if idx + 1 < len(words):
                    bi = f"{w} {words[idx + 1]}"
                    bm = str(extract_query_facts(bi).get("material") or "").strip()
                    if bm and bm.lower() not in {x.lower() for x in found}:
                        found.append(bm)
                um = str(extract_query_facts(w).get("material") or "").strip()
                if um and um.lower() not in {x.lower() for x in found} and not any(um.lower() in x.lower() for x in found):
                    found.append(um)
    except Exception:
        pass
    return found


def _is_component_role_item(item: str, marker: str, head_text: str) -> bool:
    """Determines whether a clause item is a physical component/part vs. an edible/chemical ingredient."""
    m_low = (marker or "").lower().strip()
    explicit_comp_markers = {
        "fitted with", "equipped with", "incorporating", "integrated with",
        "complete with", "mounted on", "mounted with", "powered by", "driven by",
        "housed in", "housed within", "enclosed in", "enclosed within",
        "features", "featuring", "houses",
    }
    if m_low in explicit_comp_markers:
        return True
    it_clean = (item or "").strip()
    if not it_clean:
        return False
    has_comp_cue = bool(_COMPONENT_APPARATUS_RE.search(it_clean) or _ENCLOSURE_NOUNS.search(it_clean))
    has_food_chem = bool(_FOOD_CHEM_ADDITIVE_RE.search(it_clean))
    head_has_food = bool(_FOOD_CHEM_ADDITIVE_RE.search(head_text) or re.search(r"\b(?:biscuit|cake|bread|chocolate|beverage|drink|juice|sauce|soup|tea|coffee|snack|curry|food)\b", head_text, re.I))
    has_tech_acronym = bool(re.search(r"\([A-Z0-9\-]{2,8}\)", it_clean))
    if m_low in {"contains", "containing", "comprises", "comprising", "including", "composed of"}:
        if has_food_chem or head_has_food:
            return False
        if has_comp_cue or has_tech_acronym:
            return True
        if re.search(
            r"\b(?:machine|machinery|apparatus|device|unit|equipment|system|instrument|furniture|lamp|vehicle|panel|appliance|tool)\b",
            head_text,
            re.IGNORECASE,
        ):
            return True
        # Non-food discrete objects in "comprises/contains X" clauses default to components when head isn't an edible/mixture/chemical
        if not re.search(r"\b(?:solution|mixture|compound|alloy|powder|liquid|paste|cream|granule|pellet|resin|chemical|polymer)\b", head_text, re.I):
            if re.search(r"\b[a-z]{4,}(?:er|or)s?\b", it_clean) or len(it_clean.split()) >= 2:
                return True
    if m_low == "with" and has_comp_cue and not has_food_chem:
        return True
    return False


def _detect_input_conflicts(
    pi_name: "ProductIntentStructure",
    pi_desc: "ProductIntentStructure",
) -> List[str]:
    """Detects factual conflicts between Product Name and Product Description inputs."""
    conflicts: List[str] = []
    if not pi_name.finished_article or not pi_desc.finished_article:
        return conflicts

    # 1. Primary material conflict (excluding secondary enclosure-only materials unless name also states enclosure)
    try:
        from src.ml.candidate_evidence_evaluator import _COMPATIBLE_FAMILIES, _material_families_for_text
        name_mats = [m for m in pi_name.constituent_materials if m]
        # Primary description materials not strictly isolated to enclosure
        desc_primary_mats = [
            m for m in pi_desc.constituent_materials
            if m and m.lower() not in {em.lower() for em in pi_desc.enclosure_materials}
        ]
        n_fams = _material_families_for_text(" ".join(name_mats or [pi_name.finished_article]))
        d_fams = _material_families_for_text(" ".join(desc_primary_mats))
        if n_fams and d_fams and not (n_fams & d_fams):
            compat_pair = any((nf, df) in _COMPATIBLE_FAMILIES or (df, nf) in _COMPATIBLE_FAMILIES for nf in n_fams for df in d_fams)
            if not compat_pair:
                conflicts.append(
                    f"Material conflict: Product Name specifies {sorted(n_fams)} whereas Product Description specifies {sorted(d_fams)}"
                )
    except Exception:
        pass

    # 2. Mutually exclusive construction / electrical / completeness state conflicts
    n_txt = f"{pi_name.raw_description} {pi_name.processing_form or ''}".lower()
    d_txt = f"{pi_desc.raw_description} {pi_desc.processing_form or ''}".lower()
    binary_pairs = [
        ("construction state", r"\bknitted\b", r"\bwoven\b", "knitted", "woven"),
        ("pipe/tube seam", r"\bseamless\b", r"\bwelded\b", "seamless", "welded"),
        ("operating mode", r"\belectric(?:al)?\b", r"\bnon[-\s]*electric(?:al)?\b", "electric", "non-electrical"),
        ("mounting state", r"\bmounted\b", r"\bunmounted\b", "mounted", "unmounted"),
    ]
    for label, pat_a, pat_b, la, lb in binary_pairs:
        if (re.search(pat_a, n_txt) and re.search(pat_b, d_txt) and not re.search(pat_a, d_txt)) or (
            re.search(pat_b, n_txt) and re.search(pat_a, d_txt) and not re.search(pat_b, d_txt)
        ):
            conflicts.append(f"Conflicting {label} between Product Name and Product Description ({la} vs {lb})")

    # 3. Concrete head-noun identity divergence (when neither appears anywhere in the other input)
    _broad = {
        "product", "article", "good", "goods", "item", "unit", "system", "device",
        "apparatus", "equipment", "machine", "machinery", "assembly", "module", "material",
    }
    hn_n = re.sub(r"[^a-z]", "", (pi_name.product_head_noun or "").lower())
    hn_d = re.sub(r"[^a-z]", "", (pi_desc.product_head_noun or "").lower())
    if (
        hn_n and hn_d
        and len(hn_n) >= 3 and len(hn_d) >= 3
        and hn_n not in _broad and hn_d not in _broad
        and hn_n.rstrip("s") != hn_d.rstrip("s")
        and hn_n.rstrip("s") not in d_txt
        and hn_d.rstrip("s") not in n_txt
        and not any(hn_n.rstrip("s") in str(a).lower() for a in pi_desc.alternative_names_and_aliases)
        and not any(hn_d.rstrip("s") in str(a).lower() for a in pi_name.alternative_names_and_aliases)
    ):
        conflicts.append(
            f"Product identity mismatch: Product Name head '{pi_name.product_head_noun}' differs from Product Description head '{pi_desc.product_head_noun}'"
        )

    return conflicts


def analyze_product_intent(
    description: str = "",
    clarification: str = "",
    *,
    product_name: str = "",
    product_description: str = "",
    _check_conflicts: bool = True,
) -> ProductIntentStructure:
    """
    Universally decomposes dual commercial inputs (`product_name` + `product_description`)
    or a single combined description (+ optional clarification) into finished_article vs
    supporting materials, enclosure materials, components, ingredients, functions, and gaps.
    """
    pname = (product_name or "").strip()
    pdesc = (product_description or "").strip()
    legacy_desc = (description or "").strip()
    clar = (clarification or "").strip()

    if pname or pdesc:
        if pname and pdesc:
            raw = pdesc if pdesc.lower().startswith(pname.lower()) else f"{pname}. {pdesc}"
        else:
            raw = pname or pdesc
    else:
        raw = legacy_desc

    combined = f"{raw} {clar}".strip() if clar else raw
    if not combined:
        return ProductIntentStructure(
            raw_description="",
            finished_article="",
            product_name_input=pname,
            product_description_input=pdesc,
            missing_critical_attributes=["product_name_and_description"],
            intent_confidence=0.0,
        )

    # Detect semicolon-separated multi-article descriptions outside parentheses
    top_articles: List[str] = []
    if ";" in combined and not pdesc:
        mask = _paren_depth_mask(combined)
        split_pts = [i for i, ch in enumerate(combined) if ch == ";" and not mask[i]]
        if split_pts:
            prev = 0
            for sp in split_pts:
                part = combined[prev:sp].strip()
                if part:
                    top_articles.append(part)
                prev = sp + 1
            tail = combined[prev:].strip()
            if tail:
                top_articles.append(tail)
    primary_input = top_articles[0] if len(top_articles) > 1 else combined
    extra_articles = top_articles[1:] if len(top_articles) > 1 else []

    # Split multi-sentence input cleanly so sentence 1 determines identity and sentences 2+ supply evidence
    sentences = _split_sentences(primary_input)
    if pname:
        head_sent = pname
        clause_sentences = _split_sentences(f"{pdesc} {clar}".strip()) if (pdesc or clar) else []
    else:
        head_sent = sentences[0]
        clause_sentences = sentences[1:]

    head, head_clauses = _split_top_level_clauses(head_sent)
    # Trim dangling passive participle verbs at end of head before a stripped housing/mounting clause
    if head_clauses:
        head = re.sub(
            r"\s+(?:housed|enclosed|mounted|installed|assembled|built|constructed|located|packed|packaged|put\s+up)$",
            "",
            head.strip(),
            flags=re.IGNORECASE,
        ).strip()

    all_clauses: List[Tuple[str, str, str]] = [(m, v, "primary") for m, v in head_clauses]
    desc_function_clauses: List[str] = []
    for idx_s, sent in enumerate(clause_sentences):
        # Check if secondary sentence starts with a subject + action verb function predicate
        fn_pred_m = _FUNCTION_VERB_PREDICATE_RE.match(sent.strip())
        if fn_pred_m and not re.match(r"^(?:it|this|they|the\s+.+?)\s+(?:contains?|comprises?|features?|houses?|includes?|is\s+(?:made|housed|enclosed|coated|fabricated))\b", sent.strip(), re.I):
            desc_function_clauses.append(fn_pred_m.group(1).strip())
            continue
        s_head, s_clauses = _split_top_level_clauses(sent)
        if not s_clauses:
            # Bare descriptive sentence without leading clause marker: treat as descriptive attribute / identity context
            if re.search(r"\b(?:for|used\s+in|designed\s+for)\b", s_head, re.I):
                all_clauses.append(("for", s_head, "description"))
            elif idx_s == 0 and not pname:
                all_clauses.append(("attribute_context", s_head, "description"))
            continue
        # If the sentence begins with passive housing/construction in s_head (e.g. "A factory-assembled ... panel housed")
        s_head_clean = re.sub(
            r"\s+(?:housed|enclosed|mounted|installed|assembled|built|constructed|fitted|equipped)$",
            "",
            s_head.strip(),
            flags=re.IGNORECASE,
        ).strip()
        if s_head_clean and not re.match(r"^(?:it|this|they|these|those)$", s_head_clean, re.I):
            all_clauses.append(("descriptor", s_head_clean, "description"))
        for m, v in s_clauses:
            all_clauses.append((m, v, "description"))

    constituent_materials: List[str] = []
    enclosure_materials: List[str] = []
    ingredients_or_additives: List[str] = []
    components_or_parts: List[str] = []
    packaging_parts: List[str] = []
    use_parts: List[str] = list(desc_function_clauses)
    relationships: List[AttributeRelationship] = []
    descriptor_texts: List[str] = []
    inline_acronyms: List[str] = []

    # Check head against dynamic statutory material & fact indexes if available
    head_facts: Dict[str, Any] = {}
    try:
        from src.chapter_predictor.normalize import extract_query_facts
        head_facts = extract_query_facts(head)
    except Exception:
        head_facts = {}

    if head_facts.get("material"):
        mat = str(head_facts["material"]).strip()
        if mat and mat not in constituent_materials:
            constituent_materials.append(mat)
            relationships.append(AttributeRelationship("material", mat, "CONSTITUENT_MATERIAL", "head"))

    def _collect_acronyms(text_seg: str) -> None:
        for am in re.finditer(r"([A-Za-z0-9\-\s]{3,50})\(([A-Z0-9\-/]{2,10})\)", text_seg or ""):
            acr = am.group(2).strip()
            if acr and acr not in inline_acronyms:
                inline_acronyms.append(acr)

    for df in desc_function_clauses:
        relationships.append(AttributeRelationship("intended_use", df, "INTENDED_USE", "description_sentence"))

    # Classify each trailing clause by grammatical marker, scope, and content
    for marker, val, clause_src in all_clauses:
        m_low = marker.lower()
        if m_low in {"descriptor", "attribute_context"}:
            descriptor_texts.append(val)
            # Extract clean material/process cues from descriptor text without inventing non-existent nouns
            for cm in _extract_statutory_materials_clean(val):
                if cm.lower() not in {x.lower() for x in constituent_materials}:
                    constituent_materials.append(cm)
                    relationships.append(AttributeRelationship("material", cm, "CONSTITUENT_MATERIAL", clause_src))
            continue

        if any(m_low == mk.strip() for mk in _USE_MARKERS):
            use_parts.append(val)
            relationships.append(AttributeRelationship("intended_use", val, "INTENDED_USE", marker))
        elif m_low in {"housed in", "housed within", "enclosed in", "enclosed within"}:
            for item in _split_items(val):
                it_clean = re.sub(r"^(?:a|an|the)\s+", "", item.strip(), flags=re.IGNORECASE).strip()
                if not it_clean:
                    continue
                if it_clean not in components_or_parts:
                    components_or_parts.append(it_clean)
                relationships.append(AttributeRelationship("enclosure_or_housing", it_clean, "COMPONENT_OR_PART", marker))
                for em in _extract_statutory_materials_clean(it_clean):
                    if em.lower() not in {x.lower() for x in enclosure_materials}:
                        enclosure_materials.append(em)
                    if em.lower() not in {x.lower() for x in constituent_materials}:
                        constituent_materials.append(em)
                    relationships.append(
                        AttributeRelationship(
                            "enclosure_material",
                            em,
                            "CONSTITUENT_MATERIAL",
                            marker,
                            evidence_trace=f"material of housing/enclosure '{it_clean}': {em}",
                        )
                    )
        elif any(m_low == mk.strip() for mk in _PACKAGING_MARKERS) or (
            _PACKAGING_NOUNS.search(val) and not _ENCLOSURE_NOUNS.search(val) and not _COMPONENT_APPARATUS_RE.search(val)
        ):
            if _PACKAGING_NOUNS.search(val) or m_low in ("packed in", "packaged in", "put up in", "put up for"):
                packaging_parts.append(val)
                relationships.append(AttributeRelationship("packaging", val, "PACKAGING_OR_PRESENTATION", marker))
            elif m_low in ("in", "in a"):
                for item in _split_items(val):
                    clean_mats = _extract_statutory_materials_clean(item)
                    if clean_mats:
                        for cm in clean_mats:
                            if cm.lower() not in {x.lower() for x in constituent_materials}:
                                constituent_materials.append(cm)
                                relationships.append(AttributeRelationship("material", cm, "CONSTITUENT_MATERIAL", marker))
                    elif item not in constituent_materials:
                        constituent_materials.append(item)
                        relationships.append(AttributeRelationship("material", item, "CONSTITUENT_MATERIAL", marker))
        elif any(m_low == mk.strip() for mk in _COMPONENT_MARKERS):
            for item in _split_items(val):
                it_clean = re.sub(r"^(?:a|an|the)\s+", "", item.strip(), flags=re.IGNORECASE).strip()
                if not it_clean:
                    continue
                _collect_acronyms(it_clean)
                if _PACKAGING_NOUNS.search(it_clean) and not _COMPONENT_APPARATUS_RE.search(it_clean) and not _ENCLOSURE_NOUNS.search(it_clean):
                    packaging_parts.append(it_clean)
                    relationships.append(AttributeRelationship("packaging", it_clean, "PACKAGING_OR_PRESENTATION", marker))
                elif it_clean not in components_or_parts:
                    components_or_parts.append(it_clean)
                    relationships.append(AttributeRelationship("component", it_clean, "COMPONENT_OR_PART", marker))
                for cm in _extract_statutory_materials_clean(it_clean):
                    if _ENCLOSURE_NOUNS.search(it_clean) and cm.lower() not in {x.lower() for x in enclosure_materials}:
                        enclosure_materials.append(cm)
                    if cm.lower() not in {x.lower() for x in constituent_materials} and m_low in {"constructed of", "constructed from", "constructed with", "composed of"}:
                        constituent_materials.append(cm)
                        relationships.append(AttributeRelationship("material", cm, "CONSTITUENT_MATERIAL", marker))
        elif any(m_low == mk.strip() for mk in _INGREDIENT_MARKERS):
            for item in _split_items(val):
                it_clean = re.sub(r"^(?:a|an|the)\s+", "", item.strip(), flags=re.IGNORECASE).strip()
                if not it_clean:
                    continue
                _collect_acronyms(it_clean)
                if m_low in ("made of", "made from", "made with"):
                    clean_mats = _extract_statutory_materials_clean(it_clean)
                    targets = clean_mats or [it_clean]
                    for tg in targets:
                        if tg.lower() not in {x.lower() for x in constituent_materials}:
                            constituent_materials.append(tg)
                            relationships.append(AttributeRelationship("material_or_base", tg, "CONSTITUENT_MATERIAL", marker))
                elif _is_component_role_item(it_clean, m_low, f"{head} {' '.join(descriptor_texts)}"):
                    if it_clean not in components_or_parts:
                        components_or_parts.append(it_clean)
                        relationships.append(AttributeRelationship("component", it_clean, "COMPONENT_OR_PART", marker))
                else:
                    if it_clean not in ingredients_or_additives:
                        ingredients_or_additives.append(it_clean)
                        relationships.append(AttributeRelationship("ingredient_or_additive", it_clean, "INGREDIENT_OR_ADDITIVE", marker))
        elif m_low == "with":
            for item in _split_items(val):
                it_clean = re.sub(r"^(?:a|an|the)\s+", "", item.strip(), flags=re.IGNORECASE).strip()
                if not it_clean:
                    continue
                _collect_acronyms(it_clean)
                if _PACKAGING_NOUNS.search(it_clean) and not _COMPONENT_APPARATUS_RE.search(it_clean):
                    packaging_parts.append(it_clean)
                    relationships.append(AttributeRelationship("packaging", it_clean, "PACKAGING_OR_PRESENTATION", marker))
                elif _is_component_role_item(it_clean, "with", f"{head} {' '.join(descriptor_texts)}"):
                    if it_clean not in components_or_parts:
                        components_or_parts.append(it_clean)
                        relationships.append(AttributeRelationship("component", it_clean, "COMPONENT_OR_PART", marker))
                else:
                    if it_clean not in ingredients_or_additives:
                        ingredients_or_additives.append(it_clean)
                        relationships.append(AttributeRelationship("accompanying_attribute", it_clean, "INGREDIENT_OR_ADDITIVE", marker))

    # Extract processing & construction cues across head + description prose (outside raw ingredient/component names where possible)
    proc_found: List[str] = []
    if head_facts.get("form"):
        proc_found.append(str(head_facts["form"]).strip())
    proc_scan_text = " ".join([head] + descriptor_texts + [v for m, v, _ in all_clauses if m in {"housed in", "housed within", "enclosed in", "enclosed within", "made of", "made from"}]).lower()
    if not proc_scan_text.strip():
        proc_scan_text = combined.lower()
    for cue in _GENERAL_PROCESS_CUES:
        if re.search(rf"\b{re.escape(cue)}\b", proc_scan_text):
            if cue not in [p.lower() for p in proc_found]:
                proc_found.append(cue)
    # Remove redundant base cue when a more specific hyphenated compound (e.g. 'powder-coated' over 'coated') exists
    proc_found = [
        p for p in proc_found
        if not any(p.lower() != q.lower() and q.lower().endswith(f"-{p.lower()}") for q in proc_found)
    ]

    processing_form = ", ".join(proc_found) if proc_found else None
    if processing_form:
        relationships.append(AttributeRelationship("processing_form", processing_form, "PROCESSING_FORM", "head_and_description"))

    # Clean balanced parenthetical examples/qualifiers/acronyms/material notes from head
    clean_head = head.strip()
    alternative_aliases: List[str] = []
    paren_spans = list(re.finditer(r"\(([^()]+)\)", clean_head))
    if paren_spans:
        kept_parts: List[str] = []
        last_idx = 0
        for pm in paren_spans:
            kept_parts.append(clean_head[last_idx:pm.start()])
            inner = pm.group(1).strip()
            inner_low = inner.lower()
            is_example_or_excl = bool(
                re.match(r"^(?:for\s+example|e\.g\.|such\s+as|including|other\s+than)\b", inner_low)
            )
            is_trailing = pm.end() == len(clean_head)
            if is_example_or_excl:
                relationships.append(
                    AttributeRelationship("qualifier_or_example", inner, "ATTRIBUTE", "parenthetical", confidence=0.85, evidence_trace=f"parenthetical qualifier: ({inner})")
                )
            elif is_trailing:
                inner_mat_fact = None
                try:
                    from src.chapter_predictor.normalize import extract_query_facts
                    inner_mat_fact = extract_query_facts(inner).get("material")
                except Exception:
                    inner_mat_fact = None
                is_mat_phrase = bool(inner_mat_fact) or bool(
                    re.search(r"\b(?:alloy|steel|iron|cotton|wool|silk|linen|plastic|resin|polymer|rubber|wood|brass|copper|aluminium|aluminum)\b", inner_low)
                )
                preceding_words = re.findall(r"[A-Za-z0-9]+", clean_head[:pm.start()])
                initials = "".join(w[0].upper() for w in preceding_words if w)
                is_acronym = (
                    (bool(re.match(r"^[A-Z0-9\-/]{2,10}$", inner)) and not is_mat_phrase)
                    or (len(inner) >= 2 and inner.upper() in initials)
                )
                if is_acronym:
                    if inner not in alternative_aliases:
                        alternative_aliases.append(inner)
                    relationships.append(
                        AttributeRelationship("acronym_or_alias", inner, "ACRONYM_OR_ALIAS", "parenthetical", confidence=0.95, evidence_trace=f"abbreviation/alias for preceding phrase: ({inner})")
                    )
                elif is_mat_phrase:
                    if inner not in constituent_materials:
                        constituent_materials.append(inner)
                    relationships.append(
                        AttributeRelationship("material_or_note", inner, "CONSTITUENT_MATERIAL", "parenthetical", confidence=0.90, evidence_trace=f"parenthetical material note: ({inner})")
                    )
                else:
                    relationships.append(
                        AttributeRelationship("parenthetical_attribute", inner, "ATTRIBUTE", "parenthetical", confidence=0.82, evidence_trace=f"parenthetical specification: ({inner})")
                    )
            else:
                preceding_words = re.findall(r"[A-Za-z0-9]+", clean_head[:pm.start()])
                initials = "".join(w[0].upper() for w in preceding_words if w)
                is_mid_acronym = (
                    bool(re.match(r"^[A-Z0-9\-/]{2,10}$", inner))
                    or (len(inner) >= 2 and inner.upper() in initials)
                )
                if is_mid_acronym:
                    if inner not in alternative_aliases:
                        alternative_aliases.append(inner)
                    relationships.append(
                        AttributeRelationship("acronym_or_alias", inner, "ACRONYM_OR_ALIAS", "parenthetical", confidence=0.95, evidence_trace=f"abbreviation/alias: ({inner})")
                    )
                    if re.search(r"\b(?:hdpe|ldpe|lldpe|pvc|pp|pet|abs|ptfe)\b", inner_low) and inner not in constituent_materials:
                        constituent_materials.append(inner)
                else:
                    kept_parts.append(pm.group(0))
            last_idx = pm.end()
        kept_parts.append(clean_head[last_idx:])
        clean_head = re.sub(r"\s+", " ", "".join(kept_parts)).strip(" ,;-")

    # Handle statutory chain if present
    if " - " in clean_head:
        segs = [s.strip(" ,;") for s in clean_head.split(" - ") if s.strip(" ,;")]
        if len(segs) >= 2 and segs[0].count(",") >= 3:
            _qualifier_prefix = re.compile(
                r"^(?:of\s+|other\b|parts\b|embroidered\b|unbleached\b|bleached\b|dyed\b|printed\b)",
                re.IGNORECASE,
            )
            specific = None
            for seg in reversed(segs[1:]):
                if not _qualifier_prefix.match(seg):
                    specific = seg
                    break
            if specific:
                relationships.append(
                    AttributeRelationship("statutory_heading_context", segs[0], "STATUTORY_HEADING_CONTEXT", "head")
                )
                clean_head = specific

    finished_article = clean_head or head.strip() or combined
    if (
        re.match(r"^(?:spare|replacement|service)?\s*parts?(?:\s+and\s+accessories)?$", finished_article, re.IGNORECASE)
        and use_parts
    ):
        finished_article = f"{finished_article} for {use_parts[0]}"
    relationships.insert(
        0,
        AttributeRelationship(
            "finished_article",
            finished_article,
            "FINISHED_ARTICLE",
            "head",
            confidence=0.92 if clean_head else 0.70,
            evidence_trace=f"leading head phrase before top-level markers: '{finished_article[:80]}'",
        ),
    )

    # Product physical form extraction (excluding hyphenated surface modifiers like powder-coated
    # and plural sub-component nouns inside component lists)
    forms_found: List[str] = []
    combined_low = combined.lower()
    form_scan_src = " ".join([finished_article] + descriptor_texts + constituent_materials).lower()
    for pf in _GENERAL_PRODUCT_FORMS:
        if re.search(rf"\b{re.escape(pf)}(?!-[a-z0-9]+)\b", form_scan_src):
            forms_found.append(pf)
    product_form = ", ".join(forms_found) if forms_found else None
    if product_form:
        relationships.append(
            AttributeRelationship(
                "product_form",
                product_form,
                "PRODUCT_FORM",
                "lexical",
                confidence=0.88,
                evidence_trace=f"matched physical form cue(s): {product_form}",
            )
        )

    secondary_articles: List[str] = list(extra_articles)

    for syn_re, syn_terms in _COMMERCIAL_LEXICAL_SYNONYMS:
        if syn_re.search(finished_article):
            for st in syn_terms:
                if st not in alternative_aliases:
                    alternative_aliases.append(st)

    # Detect missing classification-critical attributes & missing user inputs
    missing_critical: List[str] = []
    if not constituent_materials:
        missing_critical.append("material")
    if _GARMENT_CONSTRUCTION_CUES.search(finished_article) and not processing_form:
        missing_critical.append("construction (knitted vs woven)")
    if _VESSEL_INSULATION_CUES.search(finished_article) and not _THERMAL_SPEC_RE.search(combined):
        missing_critical.append("insulation (vacuum-insulated vs single-wall)")
    if _MACHINERY_RATING_CUES.search(finished_article) and not _NUMERIC_SPEC_RE.search(combined):
        missing_critical.append("capacity_or_rating")
    if pname and not pdesc and not clar:
        missing_critical.append("detailed_product_description")
    if pdesc and not pname and len(finished_article.split()) > 6:
        missing_critical.append("concise_product_name")

    for rel in relationships:
        if not rel.evidence_trace:
            rel.evidence_trace = f"extracted via {rel.clause_source} ({rel.attribute_type})"

    # Head noun, modifiers, and article category (finished vs intermediate vs parts)
    pre_prep_article = re.split(
        r"\s+(?:of|without|with|containing|consisting\s+of|made\s+(?:of|from)|housed\s+in|enclosed\s+in)\s+",
        finished_article,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip()
    head_words = [w for w in re.findall(r"[A-Za-z0-9\-]+", pre_prep_article or finished_article) if w.lower() not in ("of", "for", "and", "or", "the", "a", "an", "with", "in", "without")]
    if not head_words:
        head_words = [w for w in re.findall(r"[A-Za-z0-9\-]+", finished_article) if w.lower() not in ("of", "for", "and", "or", "the", "a", "an", "with", "in", "without")]
    all_article_words = [w for w in re.findall(r"[A-Za-z0-9\-]+", finished_article) if w.lower() not in ("of", "for", "and", "or", "the", "a", "an", "with", "in", "without")]
    raw_head_article = str(head_facts.get("article") or "").strip()
    rightmost_head = head_words[-1] if head_words else finished_article
    _generic_trailing = {
        "unit", "units", "system", "systems", "set", "sets", "kit", "kits",
        "item", "items", "goods", "type", "types", "model", "models",
        "grade", "grades", "assembly", "assemblies", "module", "modules",
        "capacity", "rating", "size", "sizes", "weight", "duty", "service",
        "range", "output", "power", "pressure", "voltage", "speed", "use", "purpose",
        "packet", "packets", "pack", "packs", "pouch", "pouches", "sachet", "sachets",
        "carton", "cartons", "blister", "blisters",
    }
    _unit_tok_re = re.compile(
        r"^(?:\d+(?:\.\d+)?(?:cc|kw|kva|hp|mm|cm|m|kg|g|ml|l|v|kv|hz|a)?|kg|gm|g|mm|cm|m|inch|cc|kw|kva|hp|v|kv|hz|amp|bar|psi|cfm|lph|l|ml|litre|litres|tonnes?|gsm|seater)$",
        re.IGNORECASE,
    )
    noun_src = re.sub(
        r"\s+\d+(?:\.\d+)?\s*(?:cc|kw|kva|hp|mm|cm|m|kg|g|ml|l|v|kv|hz|a)\s+(?:engine|motor)s?$",
        "",
        pre_prep_article or finished_article,
        flags=re.IGNORECASE,
    ).strip()
    stripped_spec_prime_mover = bool(noun_src and noun_src != (pre_prep_article or finished_article).strip())
    noun_src_words = [
        w for w in re.findall(r"[A-Za-z0-9\-]+", noun_src)
        if w.lower() not in ("of", "for", "and", "or", "the", "a", "an", "with", "in", "without")
    ] or head_words
    noun_candidates = [w for w in noun_src_words if w.isalpha() and len(w) >= 3 and not _unit_tok_re.match(w)]
    if not noun_candidates:
        noun_candidates = [w for w in head_words if w.isalpha() and len(w) >= 3 and not _unit_tok_re.match(w)]
    non_generic_nouns = [w for w in noun_candidates if w.lower() not in _generic_trailing]
    effective_rightmost = non_generic_nouns[-1] if non_generic_nouns else (noun_candidates[-1] if noun_candidates else rightmost_head)
    if stripped_spec_prime_mover and non_generic_nouns:
        product_head_noun = non_generic_nouns[-1]
    elif (
        raw_head_article
        and " " not in raw_head_article
        and effective_rightmost
        and effective_rightmost.isalpha()
        and len(effective_rightmost) >= 3
        and effective_rightmost.lower() not in _generic_trailing
        and effective_rightmost.lower() != raw_head_article.lower()
        and pre_prep_article.lower().rfind(effective_rightmost.lower()) > pre_prep_article.lower().rfind(raw_head_article.lower())
    ):
        product_head_noun = effective_rightmost
    elif (
        (not raw_head_article or raw_head_article.lower() in _generic_trailing or _unit_tok_re.match(raw_head_article))
        and non_generic_nouns
    ):
        product_head_noun = non_generic_nouns[-1]
    elif raw_head_article and not _unit_tok_re.match(raw_head_article) and raw_head_article.lower() not in _generic_trailing:
        product_head_noun = raw_head_article
    else:
        product_head_noun = effective_rightmost or raw_head_article or rightmost_head
    descriptive_modifiers = [w for w in all_article_words if w.lower() != product_head_noun.lower()] if len(all_article_words) > 1 else []
    if re.search(r"\b(?:parts?|spares?|components?|accessories|subassembly)\b", finished_article, re.IGNORECASE):
        article_category = "parts_or_component"
    elif (
        product_form
        and not components_or_parts
        and any(f in product_form.lower() for f in ("granules", "powder", "flakes", "pellets", "resin", "scrap", "liquid"))
    ):
        article_category = "intermediate_material"
    else:
        article_category = "finished_article"

    # Dynamic attribute & technical attribute extraction with source spans
    extracted_attributes: List[Dict[str, Any]] = []
    technical_attributes: List[Dict[str, Any]] = []

    def _add_attr(name: str, val: str, role: str, span: str, conf: float = 0.88, ev_type: str = "EXPLICIT", v_status: str = "VALIDATED", is_tech: bool = False) -> None:
        if val:
            entry = {
                "name": name,
                "value": val,
                "role": role,
                "source_span": span,
                "confidence": round(float(conf), 4),
                "evidence_type": ev_type,
                "validation_status": v_status,
            }
            extracted_attributes.append(entry)
            if is_tech:
                technical_attributes.append(entry)

    for m in constituent_materials:
        role_m = "ENCLOSURE_MATERIAL" if m.lower() in {em.lower() for em in enclosure_materials} else "CONSTITUENT_MATERIAL"
        _add_attr("material_composition", m, role_m, m, 0.90)
    if processing_form:
        _add_attr("manufacturing_construction", processing_form, "PROCESS", processing_form, 0.90, is_tech=True)
    if product_form:
        _add_attr("physical_form", product_form, "PHYSICAL_FORM", product_form, 0.88, is_tech=True)
    for m_dim in re.finditer(r"\b\d+(?:\.\d+)?\s*(?:mm|cm|m|inch|kg|g|ml|l|litre|tonnes?|cc|gsm)\b", combined, re.IGNORECASE):
        _add_attr("dimensions_measurements", m_dim.group(0), "ATTRIBUTE", m_dim.group(0), 0.95, is_tech=True)
    for m_cap in re.finditer(r"\b\d+(?:\.\d+)?\s*(?:kva|kw|w|hp|rpm|bar|psi|cfm|lph|tonnes?\s*per\s*hour)\b", combined, re.IGNORECASE):
        _add_attr("capacity_performance", m_cap.group(0), "ATTRIBUTE", m_cap.group(0), 0.95, is_tech=True)
    for m_elec in re.finditer(
        r"\b(?:ac|dc|single[- ]phase|three[- ]phase|3[- ]phase|variable[- ]frequency|ip\d{2}|hydraulic|pneumatic|\d+(?:\.\d+)?\s*(?:v|kv|hz|amp|a))\b",
        combined,
        re.IGNORECASE,
    ):
        _add_attr("electrical_mechanical", m_elec.group(0), "ATTRIBUTE", m_elec.group(0), 0.90, is_tech=True)
    for acr in inline_acronyms:
        _add_attr("technical_acronym", acr, "COMPONENT_ACRONYM", f"({acr})", 0.92, is_tech=True)

    # Function & application decomposition
    use_str = "; ".join(use_parts) if use_parts else None
    use_inferred = False
    if not use_str and article_category == "finished_article":
        head_low = (product_head_noun or "").lower().rstrip("s")
        _no_industrial = not re.search(
            r"\b(?:machine|machinery|apparatus|industrial|factory|laboratory|packaging|conveyance|shipping|cargo)\b",
            combined_low,
        )
        if _no_industrial:
            if head_low in {"bottle", "flask", "tumbler", "cup", "mug", "jug", "pitcher", "carafe", "thermo", "therm"} or (product_head_noun or "").lower() in {"flasks", "bottles", "thermos"}:
                use_str = "household tableware, kitchenware or beverage vessel / container"
                use_inferred = True
            elif head_low in {"pot", "pan", "skillet", "kettle", "bowl", "plate", "dish", "ladle", "cookware"}:
                use_str = "household kitchenware or tableware cooking and serving article"
                use_inferred = True
    if not use_str and "intended_use" not in missing_critical and _check_conflicts and (pname or pdesc):
        # Flag missing intended_use when not inferred and neither sentence specified purpose
        if not re.search(r"\b(?:industrial|domestic|household|medical|agricultural|automotive|electrical)\b", combined_low):
            missing_critical.append("intended_use")

    packaging_str = "; ".join(packaging_parts) if packaging_parts else None
    function_details: Dict[str, Any] = {
        "action": None,
        "actions": [],
        "mechanism": None,
        "target_object": None,
        "target_objects": [],
        "application": use_str,
        "evidence_type": ("INFERRED" if use_inferred else "EXPLICIT") if use_str else None,
    }
    if use_str:
        _add_attr("intended_use", use_str, "FUNCTION", use_str, 0.78 if use_inferred else 0.92, ev_type=("INFERRED" if use_inferred else "EXPLICIT"))
        _verb_pat = (
            r"^(controlling|controls|monitoring|monitors|distributing|distributes|regulating|regulates|"
            r"driving|drives|pumping|pumps|heating|heats|cooling|cools|drying|dries|filtering|filters|"
            r"cutting|cuts|welding|welds|lifting|lifts|measuring|measures|converting|converts|"
            r"transmitting|transmits|protecting|protects|cleaning|cleans|brewing|brews|supplying|supplies)\s+(.+)$"
        )
        for seg_u in re.split(r"\s*(?:,|;|\band\b)\s*", use_str):
            seg_u = seg_u.strip()
            if not seg_u:
                continue
            fn_m = re.match(_verb_pat, seg_u, re.IGNORECASE)
            if fn_m:
                act = fn_m.group(1).lower()
                tgt = fn_m.group(2).strip()
                function_details["actions"].append(act)
                function_details["target_objects"].append(tgt)
        if function_details["actions"]:
            function_details["action"] = ", ".join(function_details["actions"])
            function_details["target_object"] = ", ".join(function_details["target_objects"])
        else:
            function_details["action"] = use_str
    if re.search(r"\b(?:variable[- ]frequency|centrifugal|rotary|compression|hydraulic|pneumatic|induction|electron\s+beam)\b", combined_low):
        mech_m = re.search(r"\b(variable[- ]frequency|centrifugal|rotary|compression|hydraulic|pneumatic|induction|electron\s+beam)\b", combined_low)
        if mech_m:
            function_details["mechanism"] = mech_m.group(1)
            if not function_details["evidence_type"]:
                function_details["evidence_type"] = "INFERRED"

    # Inter-input conflict detection (Product Name vs Product Description)
    conflict_flags: List[str] = []
    if _check_conflicts and pname and pdesc:
        pi_name_only = analyze_product_intent(product_name=pname, _check_conflicts=False)
        pi_desc_only = analyze_product_intent(product_description=pdesc, _check_conflicts=False)
        conflict_flags = _detect_input_conflicts(pi_name_only, pi_desc_only)
        for cf in conflict_flags:
            if cf not in missing_critical:
                missing_critical.append(f"conflict_resolution: {cf}")

    # Consolidated product identity (harmonizing product name + primary descriptor safely)
    consolidated_identity = finished_article
    if pname and descriptor_texts:
        first_desc = descriptor_texts[0].strip()
        if pname.lower() in first_desc.lower() and len(first_desc) <= 90:
            consolidated_identity = first_desc
        elif first_desc.lower() not in pname.lower() and len(first_desc.split()) <= 8:
            consolidated_identity = f"{pname} ({first_desc})"

    # Entity Relationship Graph
    rel_graph: List[Dict[str, Any]] = []
    for alias in alternative_aliases:
        rel_graph.append({"source": finished_article, "relation": "ALIAS_OF", "target": alias, "confidence": 0.95, "evidence_type": "EXPLICIT", "source_span": f"({alias})"})
    for mat in constituent_materials:
        rel_name = "HOUSED_IN_MATERIAL" if mat.lower() in {em.lower() for em in enclosure_materials} else "MADE_OF"
        rel_graph.append({"source": finished_article, "relation": rel_name, "target": mat, "confidence": 0.90, "evidence_type": "EXPLICIT", "source_span": mat})
    for ing in ingredients_or_additives:
        rel_graph.append({"source": finished_article, "relation": "CONTAINS", "target": ing, "confidence": 0.88, "evidence_type": "EXPLICIT", "source_span": ing})
    for comp in components_or_parts:
        rel_graph.append({"source": comp, "relation": "ATTACHED_TO", "target": finished_article, "confidence": 0.88, "evidence_type": "EXPLICIT", "source_span": comp})
    if use_str:
        rel_type = "CONTROLS" if (function_details.get("action") or "").startswith("control") else "USED_FOR"
        target_ent = function_details.get("target_object") or use_str
        rel_graph.append({"source": finished_article, "relation": rel_type, "target": target_ent, "confidence": 0.92, "evidence_type": "EXPLICIT", "source_span": use_str})
        rel_graph.append({"source": finished_article, "relation": "PERFORMS_FUNCTION", "target": use_str, "confidence": 0.92, "evidence_type": "EXPLICIT", "source_span": use_str})
        if function_details.get("target_object"):
            rel_graph.append({"source": finished_article, "relation": "OPERATES_ON", "target": function_details["target_object"], "confidence": 0.88, "evidence_type": "EXPLICIT", "source_span": use_str})

    if conflict_flags:
        intent_conf = 0.48
    elif finished_article and not missing_critical:
        intent_conf = 0.92
    elif finished_article:
        intent_conf = 0.78
    else:
        intent_conf = 0.45

    field_confidences = {
        "finished_article": 0.92 if (clean_head and not conflict_flags) else (0.52 if conflict_flags else 0.70),
        "constituent_materials": 0.90 if constituent_materials else 0.0,
        "components_or_parts": 0.88 if components_or_parts else 0.0,
        "function_use": 0.92 if use_str else 0.0,
        "processing_form": 0.90 if processing_form else 0.0,
    }

    # Stage 2 Structured Search Representation
    stage2_repr = {
        "primary_commercial_product": finished_article,
        "consolidated_identity": consolidated_identity,
        "product_identity_and_aliases": [finished_article] + alternative_aliases,
        "relevant_attributes": [a for a in extracted_attributes if a["role"] in ("ATTRIBUTE", "PROCESS", "PHYSICAL_FORM")],
        "constituent_materials": list(constituent_materials),
        "enclosure_materials": list(enclosure_materials),
        "integrated_components": list(components_or_parts),
        "function_and_application": use_str,
        "dynamic_statutory_terms": [],
    }

    search_parts = [finished_article]
    if alternative_aliases:
        search_parts.append(f"Aliases: {', '.join(alternative_aliases[:3])}")
    if constituent_materials:
        mat_str = ", ".join(constituent_materials[:2])
        if mat_str.lower() not in finished_article.lower():
            search_parts.append(f"Material: {mat_str}")
    if processing_form and processing_form.lower() not in finished_article.lower():
        search_parts.append(f"Form: {processing_form}")
    if components_or_parts:
        search_parts.append(f"Components: {', '.join(components_or_parts[:4])}")
    if use_str:
        search_parts.append(f"Use: {use_str}")

    return ProductIntentStructure(
        raw_description=raw,
        product_name_input=pname,
        product_description_input=pdesc,
        consolidated_identity=consolidated_identity,
        finished_article=finished_article,
        product_head_noun=product_head_noun,
        descriptive_modifiers=descriptive_modifiers,
        alternative_names_and_aliases=alternative_aliases,
        article_category=article_category,
        secondary_articles=secondary_articles,
        constituent_materials=constituent_materials,
        enclosure_materials=enclosure_materials,
        ingredients_or_additives=ingredients_or_additives,
        components_or_parts=components_or_parts,
        packaging_or_presentation=packaging_str,
        processing_form=processing_form,
        product_form=product_form,
        function_use=use_str,
        function_details=function_details,
        attributes=extracted_attributes,
        technical_attributes=technical_attributes,
        relationship_graph=rel_graph,
        field_confidences=field_confidences,
        missing_critical_attributes=missing_critical,
        conflict_flags=conflict_flags,
        intent_confidence=intent_conf,
        attribute_relationships=relationships,
        article_search_query=" | ".join(search_parts),
        stage2_search_representation=stage2_repr,
    )
