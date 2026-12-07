"""
src/ml/candidate_evidence_evaluator.py
======================================
Dataset-Driven Universal HSN Candidate Profile & Evidence Evaluator.

Uses the actual `data/enriched_master_hsn.parquet` schema:
  - hsn_code, code_length, chapter_code, chapter_title
  - heading_4digit, heading_4digit_desc
  - subheading_6digit, subheading_6digit_desc
  - tariff_item_8digit, tariff_item_desc, statutory_description
  - consumer_synonyms, article_keywords, material_keywords

Evaluates every retrieved candidate against Stage 1 `ProductIntentStructure`
with traceable, evidence-based outcomes:
  - SUPPORTED
  - POSSIBLY_SUPPORTED
  - CONTRADICTED
  - INSUFFICIENT_EVIDENCE

Design rules:
  - 100% general across all 9 active chapters (no product-specific HSN rules).
  - Never reject a candidate merely because a material/attribute was unstated.
  - Distinguish missing attributes from explicit statutory contradictions.
  - Consolidate duplicate rows without merging distinct 8-digit HSN codes.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from src.ml.hierarchy_intelligence import (
    extract_statutory_exclusions,
    get_hierarchy_intelligence,
)
from src.nlp.product_intent_analyzer import ProductIntentStructure

SUPPORTED = "SUPPORTED"
POSSIBLY_SUPPORTED = "POSSIBLY_SUPPORTED"
CONTRADICTED = "CONTRADICTED"
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"

_STOPWORDS = {
    "a", "an", "the", "and", "or", "of", "for", "with", "in", "on", "at", "to",
    "from", "by", "is", "are", "was", "were", "be", "been", "as", "other",
    "not", "no", "including", "excluding", "nes", "elsewhere", "specified",
    "included", "thereof", "parts", "articles", "goods", "products", "made",
}

# Generic qualifiers/demographics/modifiers that must NOT serve as standalone article identity proof
_GENERIC_MODIFIERS = {
    "women", "woman", "men", "man", "girl", "boy", "infant", "child", "children",
    "household", "kitchen", "table", "industrial", "commercial", "domestic",
    "electric", "electrical", "manual", "automatic", "portable", "general",
    "type", "kind", "size", "shape", "new", "used", "suitable", "similar",
    "item", "items", "fitting", "fittings", "accessory", "accessories",
    "material", "non", "less", "more", "weight", "containing", "whether", "exceeding",
    "retail", "pack", "packet", "prepared", "preparation", "preparations",
    "knitted", "crocheted", "knit", "woven", "seamless", "welded", "forged",
    "cast", "molded", "moulded", "extruded", "roasted", "unroasted", "instant",
    "dried", "dehydrated", "frozen", "chilled", "laminated", "coated", "plated",
}

# Broad superordinate nouns that alone are weaker than specific commercial article nouns
_BROAD_SUPERORDINATES = {
    "container", "equipment", "device", "machine", "machinery", "system",
    "unit", "ware", "product", "accessory", "appliance", "apparatus", "tool",
}

# General WCO tariff qualifier words and prepositional clause starters that qualify a parent heading
# rather than naming a distinct article at the subheading/leaf level.
_LEAF_QUALIFIER_TOKENS = _GENERIC_MODIFIERS | {
    "flexible", "rigid", "plain", "cellular", "unreinforced", "reinforced",
    "galvanised", "galvanized", "polished", "unworked", "capacity", "cylinder",
    "cc", "kw", "kva", "hp", "volt", "volts", "watt", "watts", "ampere",
    "kg", "gram", "grams", "mm", "cm", "inch", "litres", "liter", "between",
    "upto", "below", "above", "minimum", "maximum", "thickness", "width",
    "length", "diameter", "power", "rating", "speed", "pressure", "temperature",
    "phase", "single", "three", "ac", "dc", "but", "having", "fitted",
}
_LEAF_QUALIFIER_PREFIX_RE = re.compile(
    r"^\s*(?:of|for|with|without|containing|exceeding|not\s+exceeding|other\s+than|whether|in|on|by|having|fitted|powered|operated|designed|used|made|from)\b",
    re.IGNORECASE,
)

_HOUSEHOLD_ROLE_RE = re.compile(
    r"\b(?:household|kitchenware|tableware|kitchen|domestic|toilet\s+articles|food\s+storage|lunch\s+box|storage\s+container)\b",
    re.IGNORECASE,
)
_CONVEYANCE_ROLE_RE = re.compile(
    r"\b(?:conveyance\s+or\s+packing\s+of\s+goods|packing\s+of\s+goods|shipping|cargo|freight|industrial\s+packaging)\b",
    re.IGNORECASE,
)
_QUERY_PARTS_CUES_RE = re.compile(
    r"\b(?:part|parts|spare|spares|component|components|accessory|accessories|"
    r"subassembly|impeller|casing|rotor|stator|seal|gasket|valve|blade|nozzle|"
    r"pad|pads|lining|inflator|radiator|clutch|piston|ring|rings|bearing|shaft|gear|housing|bracket|filter)\b",
    re.IGNORECASE,
)
_CAND_PARTS_SUB6_RE = re.compile(r"^\s*parts(?:\s+and\s+accessories|\s+of\b|\s+suitable\b|$)", re.IGNORECASE)
_CAND_PARTS_DESC_RE = re.compile(r"^\s*(?:parts\s+(?:of|for|and\s+accessories|suitable\s+for)|parts\s*$)", re.IGNORECASE)
_CAND_PARTS_STAT_RE = re.compile(r"(?:^|-\s*)parts\b(?:\s*:|\s*-|\s+of\b|\s+for\b|\s+and\s+accessories)", re.IGNORECASE)
_CAND_OF_MACHINE_RE = re.compile(r"^\s*of\s+[a-z]", re.IGNORECASE)

# Broad mutually-exclusive material families derived from WCO tariff structure
_MATERIAL_FAMILIES: Dict[str, Set[str]] = {
    "plastics": {"plastic", "plastics", "polymer", "polymers", "pvc", "hdpe", "ldpe", "polyethylene", "polypropylene", "polystyrene", "polycarbonate", "abs", "acrylic", "vinyl", "nylon", "resin"},
    "iron_steel": {"iron", "steel", "stainless", "cast iron", "wrought iron", "alloy steel", "carbon steel", "mild steel", "ferro"},
    "aluminium": {"aluminium", "aluminum"},
    "copper_brass": {"copper", "brass", "bronze"},
    "base_metal": {
        "base metal", "nickel", "lead", "zinc", "tin", "tungsten", "molybdenum",
        "tantalum", "magnesium", "cobalt", "bismuth", "cadmium", "titanium",
        "zirconium", "antimony", "manganese", "beryllium", "chromium",
        "germanium", "vanadium", "cermet", "cermets",
    },
    "cotton": {"cotton"},
    "wool": {"wool", "woollen", "woolen", "cashmere", "merino", "animal hair"},
    "silk": {"silk"},
    "synthetic_textile": {
        "synthetic", "man-made", "man-made fibre", "man-made fibres",
        "artificial fibre", "artificial fibres", "synthetic fibre", "synthetic fibres",
        "polyester", "viscose", "rayon", "spandex", "elastane",
    },
    "vegetable_textile": {"linen", "flax", "ramie", "hemp", "jute", "coir", "sisal"},
    "wood": {"wood", "wooden", "timber", "plywood", "bamboo"},
    "rubber": {"rubber", "latex", "elastomer", "vulcanised", "vulcanized"},
    "glass_ceramic": {"glass", "glassware", "ceramic", "ceramicware", "porcelain", "chinaware", "stoneware", "earthenware"},
    "leather": {"leather", "raw hide", "raw hides", "raw skin", "raw skins", "furskin", "furskins", "composition leather", "suede"},
    "paper": {"paper", "paperboard", "cardboard"},
    "protein": {"protein", "casein", "gelatin", "gelatine", "collagen", "albumin"},
    "cellulosic": {"cellulose", "cellulosic", "cellophane", "nitrocellulose", "cellulose acetate"},
    "feathers_down": {"feather", "feathers"},
}

# Mutually exclusive specific synthetic/modified polymer families within Ch 39.
# Only evaluated when BOTH query and candidate subheading/leaf explicitly name a specific polymer.
_SPECIFIC_POLYMER_PATTERNS: Dict[str, str] = {
    "polyamide": r"\b(?:polyamides?|nylons?)\b",
    "polyurethane": r"\bpolyurethanes?\b",
    "polyacetal": r"\b(?:polyacetals?|polyoxymethylenes?|pom)\b",
    "polyether": r"\bpolyethers?\b",
    "alkyd": r"\balkyd\s+resins?\b",
    "polyallylester": r"\bpolyallylesters?\b",
    "phenoplast": r"\b(?:phenoplasts?|phenolic\s+resins?)\b",
    "aminoplast": r"\b(?:aminoplasts?|urea\s+resins?|melamine\s+resins?)\b",
    "polyethylene": r"\b(?:polyethylene|polymers?\s+of\s+ethylene|hdpe|ldpe|lldpe)\b",
    "polypropylene": r"\b(?:polypropylene|polymers?\s+of\s+propylene)\b",
    "polystyrene": r"\b(?:polystyrene|polymers?\s+of\s+styrene)\b",
    "pvc": r"\b(?:polyvinyl\s+chloride|vinyl\s+chloride|pvc|upvc|cpvc)\b",
    "vinyl_acetate": r"\b(?:poly\s*\(?vinyl\s+acetate\)?|vinyl\s+acetate)\b",
    "vinyl_alcohol": r"\bpoly\s*\(?vinyl\s+alcohol\)?|\bpolyvinyl\s+alcohol\b",
    "acrylic": r"\b(?:acrylic\s+polymers?|polymethyl\s+methacrylate|pmma)\b",
    "polyester": r"\b(?:polyesters?|poly\s*\(?\s*ethylene\s+terep[h]?thalate\s*\)?|poly\s*\(?\s*butylene\s+terep[h]?thalate\s*\)?|poly\s*\(?\s*lactic\s+acid\s*\)?|polylactic\s+acid|polybutylene\s+succinate|pbt|pbs|pla|pet(?!\s+(?:animal|food|dog|cat|bowl)))\b",
    "polycarbonate": r"\bpolycarbonates?\b",
    "cellulose_acetate": r"\bcellulose\s+acetat[ec]s?\b",
    "cellulose_acetobutyrate": r"\bcellulose\s+acetobutyrates?\b",
    "cellulose_nitrate": r"\bcellulose\s+nitrates?\b",
    "regenerated_cellulose": r"\bregenerated\s+cellulose\b",
    "epoxide": r"\b(?:epoxide(?:\s*-\s*|\s+)resins?|epoxy(?:\s*-\s*|\s+)resins?)\b",
    "silicone": r"\bsilicones?\b",
    "ptfe": r"\b(?:ptfe|polytetrafluoroethylene)\b",
    "polysulphone": r"\b(?:polysulphones?|polyethersulphones?|polyphenylene\s+sulphones?|pesu|ppsu)\b",
    "polysulphide": r"\bpolysulphides?\b",
    "polyterpene": r"\bpolyterpenes?\b",
    "petroleum_resin": r"\b(?:petroleum\s+resins?|coumarone\s*-?\s*indene\s+resins?)\b",
}

# Compatible material pairs (e.g. synthetic_textile vs plastics share nylon/polyester terms)
_COMPATIBLE_FAMILIES: Set[frozenset] = {
    frozenset({"plastics", "synthetic_textile"}),
    frozenset({"iron_steel", "aluminium"}),  # multi-metal assemblies can appear together unless exclusive
    frozenset({"base_metal", "iron_steel"}),
    frozenset({"base_metal", "aluminium"}),
    frozenset({"base_metal", "copper_brass"}),
}


@lru_cache(maxsize=16384)
def _stem(tok: str) -> str:
    t = tok.lower().strip()
    if len(t) > 6 and re.search(r"[aeiouy][bcdfghjklmnpqrstvwxz]elling$", t):
        return t[:-4]
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    if len(t) > 4 and t.endswith(("sses", "shes", "ches", "xes", "zes")):
        return t[:-2]
    if len(t) > 3 and t.endswith("s") and not t.endswith(("ss", "us", "is", "os", "as")):
        return t[:-1]
    return t


_PACKAGING_TAIL_RE = re.compile(
    r"\b(?:put\s+up\s+)?in\s+(?:tablets|tubes|jars|bottles|flasks|ampoules|cans|boxes|bags|packets|containers|cartons|packs|packings|sachets|similar\s+forms(?:\s+or\s+packings)?)\b[^;\.]*",
    re.IGNORECASE,
)
_MACHINERY_ACTION_TAIL_RE = re.compile(
    r"\b(machinery|machine|machines|apparatus|appliances?|equipment|tools?|moulds?|molds?|instruments?|preparations?|brushes?)\b([^;]*?)\bfor\s+(?:[a-z]{3,}ing\b|the\s+[a-z]+\s+of\b)[^;\.]*",
    re.IGNORECASE,
)
_CLOSURE_ACCESSORY_TAIL_RE = re.compile(
    r"\b(stoppers|caps|lids|corks|closures|capsules|bungs|seals|covers|fittings|taps|cocks|valves)\b(?:\s*,\s*|\s+)(?:[^;]*?\s+)?\bfor\s+[^;\.]+",
    re.IGNORECASE,
)


def extract_statutory_subject_text(text: str) -> str:
    """
    Extracts primary commodity subject phrases from a WCO statutory description,
    stripping action-object tails on machinery/preparations ('MACHINERY FOR CLEANING BOTTLES'),
    retail packaging clauses ('IN TABLETS, TUBES, JARS, BOTTLES'), and closure/accessory target
    phrases ('CAPSULES FOR BOTTLES') so object/container nouns are not mistaken for the good itself.
    """
    if not text:
        return ""
    clauses_out: List[str] = []
    for raw_clause in re.split(r";", text):
        c = raw_clause.strip()
        if not c:
            continue
        c = _PACKAGING_TAIL_RE.sub(" ", c)
        c = _MACHINERY_ACTION_TAIL_RE.sub(r"\1 \2", c)
        c = _CLOSURE_ACCESSORY_TAIL_RE.sub(r"\1", c)
        c = re.sub(r"\s+", " ", c).strip()
        if c:
            clauses_out.append(c)
    return " ; ".join(clauses_out)


@lru_cache(maxsize=1)
def _load_vocab_article_families() -> Tuple[Set[str], Set[str]]:
    """Loads finished container nouns and raw/worked metal form nouns dynamically from article_form_vocabulary.json."""
    vocab_path = Path(__file__).resolve().parent.parent.parent / "data" / "article_form_vocabulary.json"
    containers: Set[str] = set()
    raw_metals: Set[str] = set()
    if vocab_path.exists():
        try:
            entries = json.loads(vocab_path.read_text(encoding="utf-8"))
            for item in entries:
                if not isinstance(item, dict):
                    continue
                term = str(item.get("term") or "").strip().lower()
                fam = str(item.get("family") or "").strip().lower()
                if not term or " " in term:
                    continue
                stemmed = _stem(term)
                if fam == "containers":
                    containers.add(stemmed)
                elif fam == "raw_metals_and_minerals":
                    raw_metals.add(stemmed)
        except Exception:
            pass
    return containers, raw_metals


_VESSEL_CONSUMER_NOUNS = {
    "bottle", "flask", "tumbler", "cup", "mug", "jug", "pitcher", "carafe",
    "thermos", "jar", "canister", "utensil", "pot", "pan", "skillet", "kettle",
    "bowl", "plate", "dish", "tray", "ladle", "cookware", "tableware", "kitchenware",
}
_STATUTORY_HOUSEHOLD_SUPERORDINATE_RE = re.compile(
    r"\b(?:tableware|kitchenware|household\s+articles|table\s*,\s*kitchen\s+or\s+other\s+household\s+articles|"
    r"drinking\s+glasses|vacuum\s+flasks|vacuum\s+vessels)\b",
    re.IGNORECASE,
)


def _tokenize_content(text: str) -> Set[str]:
    if not text:
        return set()
    norm = re.sub(r"\bvaccum\b", "vacuum", re.sub(r"\bstailess\b", "stainless", text.lower()))
    raw = re.findall(r"\b[a-z0-9]{2,}\b", norm)
    return {_stem(w) for w in raw if w not in _STOPWORDS}


def _split_kw_list(raw: str) -> List[str]:
    if not raw or str(raw).lower() == "nan":
        return []
    return [p.strip().lower() for p in re.split(r"[,;|]+", str(raw)) if p.strip()]


def _detect_material_families(tokens: Set[str], raw_text: str = "") -> Set[str]:
    low = (raw_text or "").lower()
    found: Set[str] = set()
    for fam, cues in _MATERIAL_FAMILIES.items():
        for cue in cues:
            if " " in cue or "-" in cue:
                if cue in low:
                    found.add(fam)
                    break
            elif _stem(cue) in tokens or cue in tokens:
                found.add(fam)
                break
    if "feathers_down" not in found and re.search(r"\b(?:filled|stuffed)\s+with\s+(?:feathers?|down)\b|\bfeathers?\s+or\s+down\b", low):
        found.add("feathers_down")
    return found


@dataclass
class CandidateProfile:
    hsn_code: str
    code_length: int
    chapter_code: str
    chapter_title: str
    statutory_description: str
    tariff_item_desc: str
    subheading_6digit_desc: str
    heading_4digit_desc: str
    article_keywords: List[str] = field(default_factory=list)
    material_keywords: List[str] = field(default_factory=list)
    consumer_synonyms: List[str] = field(default_factory=list)
    article_tokens: Set[str] = field(default_factory=set)
    leaf_article_tokens: Set[str] = field(default_factory=set)
    parent_heading_tokens: Set[str] = field(default_factory=set)
    functional_tokens: Set[str] = field(default_factory=set)
    material_tokens: Set[str] = field(default_factory=set)
    statutory_material_tokens: Set[str] = field(default_factory=set)
    chapter_tokens: Set[str] = field(default_factory=set)
    material_families: Set[str] = field(default_factory=set)
    statutory_material_families: Set[str] = field(default_factory=set)
    is_qualifying_only_leaf: bool = False
    qualifying_reason: str = ""
    inherited_parent_articles: Set[str] = field(default_factory=set)
    explicit_exclusions: Set[str] = field(default_factory=set)
    contradictory_sibling_articles: Set[str] = field(default_factory=set)
    sibling_shared_tokens: Set[str] = field(default_factory=set)
    sibling_distinguishing_tokens: Set[str] = field(default_factory=set)


@dataclass
class CandidateEvidenceResult:
    status: str  # SUPPORTED | POSSIBLY_SUPPORTED | CONTRADICTED | INSUFFICIENT_EVIDENCE
    compatibility_level: str = "INSUFFICIENT_EVIDENCE"  # DIRECT_COMPATIBILITY | PARTIAL_COMPATIBILITY | RELATED_DIFFERENT_ARTICLE | EXPLICIT_CONTRADICTION | INSUFFICIENT_EVIDENCE
    primary_article_matched: bool = False
    article_matches: List[str] = field(default_factory=list)
    statutory_article_matches: List[str] = field(default_factory=list)
    material_matches: List[str] = field(default_factory=list)
    statutory_material_matches: List[str] = field(default_factory=list)
    chapter_compatible: bool = False
    heading_compatible: bool = False
    role_mismatch: str = ""
    contradictions: List[str] = field(default_factory=list)
    missing_attributes: List[str] = field(default_factory=list)
    evidence_score: float = 0.0
    trace_summary: str = ""
    hierarchy_intelligence: Dict[str, Any] = field(default_factory=dict)
    shared_product_words: List[str] = field(default_factory=list)
    identity_alignment: str = "INSUFFICIENT_EVIDENCE"
    intended_use_alignment: str = "NOT_APPLICABLE"
    physical_characteristics_alignment: str = "NOT_APPLICABLE"
    material_alignment: str = "NOT_APPLICABLE"
    functional_alignment: str = "NOT_APPLICABLE"
    statutory_scope_alignment: str = "CONDITIONAL_SCOPE"
    unconfirmed_statutory_qualifiers: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "compatibility_level": self.compatibility_level,
            "primary_article_matched": self.primary_article_matched,
            "article_matches": list(self.article_matches),
            "statutory_article_matches": list(self.statutory_article_matches),
            "material_matches": list(self.material_matches),
            "statutory_material_matches": list(self.statutory_material_matches),
            "chapter_compatible": self.chapter_compatible,
            "heading_compatible": self.heading_compatible,
            "role_mismatch": self.role_mismatch,
            "contradictions": list(self.contradictions),
            "missing_attributes": list(self.missing_attributes),
            "evidence_score": round(float(self.evidence_score), 4),
            "trace_summary": self.trace_summary,
            "hierarchy_intelligence": dict(self.hierarchy_intelligence),
            "shared_product_words": list(self.shared_product_words),
            "identity_alignment": self.identity_alignment,
            "intended_use_alignment": self.intended_use_alignment,
            "physical_characteristics_alignment": self.physical_characteristics_alignment,
            "material_alignment": self.material_alignment,
            "functional_alignment": self.functional_alignment,
            "statutory_scope_alignment": self.statutory_scope_alignment,
            "unconfirmed_statutory_qualifiers": list(self.unconfirmed_statutory_qualifiers),
        }


_PROFILE_CACHE: Dict[Tuple[str, str, str, str, str], CandidateProfile] = {}


def build_candidate_profile(raw_rec: Optional[Dict[str, Any]], candidate: Any) -> CandidateProfile:
    """
    Normalizes and caches a candidate profile from `enriched_master_hsn.parquet` fields,
    separating leaf-level article identity, parent-heading scope, and functional/material limitations.
    """
    rec = raw_rec or {}
    hsn = str(getattr(candidate, "hsn_code", None) or rec.get("hsn_code") or "").strip()
    code_len = int(rec.get("code_length") or len(hsn) or 8)
    chap_code = str(getattr(candidate, "chapter_code", None) or rec.get("chapter_code") or hsn[:2]).strip().zfill(2)
    chap_title = str(getattr(candidate, "chapter_title", None) or rec.get("chapter_title") or "").strip()
    stat_desc = str(getattr(candidate, "description", None) or rec.get("statutory_description") or "").strip()
    item_desc = str(getattr(candidate, "tariff_item_desc", None) or rec.get("tariff_item_desc") or stat_desc).strip()
    sub6_desc = str(getattr(candidate, "subheading_6digit_desc", None) or rec.get("subheading_6digit_desc") or "").strip()
    hd4_desc = str(getattr(candidate, "heading_4digit_desc", None) or rec.get("heading_4digit_desc") or "").strip()

    art_kws = _split_kw_list(getattr(candidate, "article_keywords", None) or rec.get("article_keywords") or "")
    mat_kws = _split_kw_list(getattr(candidate, "material_keywords", None) or rec.get("material_keywords") or "")
    cons_syns = _split_kw_list(rec.get("consumer_synonyms") or "")

    cache_key = (hsn, stat_desc, item_desc, sub6_desc, hd4_desc)
    cached = _PROFILE_CACHE.get(cache_key)
    if cached is not None and not art_kws and not mat_kws and not cons_syns:
        return cached

    hi = get_hierarchy_intelligence()
    h_intel = hi.analyze_record({
        "hsn_code": hsn,
        "chapter_code": chap_code,
        "heading_4digit": hsn[:4] if len(hsn) >= 4 else "",
        "subheading_6digit": hsn[:6] if len(hsn) >= 6 else "",
        "heading_4digit_desc": hd4_desc,
        "subheading_6digit_desc": sub6_desc,
        "tariff_item_desc": item_desc,
        "statutory_description": stat_desc,
        "is_residual": bool(rec.get("is_residual", False)),
    })

    # Strip explicit exclusion clauses before extracting positive statutory article tokens
    pos_item, _, _, _ = extract_statutory_exclusions(item_desc)
    pos_stat, _, _, _ = extract_statutory_exclusions(stat_desc)
    pos_sub6, _, _, _ = extract_statutory_exclusions(sub6_desc)
    pos_hd4, _, _, _ = extract_statutory_exclusions(hd4_desc)

    art_text = " ".join([pos_item or item_desc, pos_stat or stat_desc, pos_sub6 or sub6_desc, pos_hd4 or hd4_desc, " ".join(art_kws), " ".join(cons_syns)])
    mat_text = " ".join([" ".join(mat_kws), pos_item or item_desc, pos_stat or stat_desc, pos_sub6 or sub6_desc, pos_hd4 or hd4_desc])

    leaf_art_tokens = _tokenize_content(f"{pos_item or item_desc} {pos_sub6 or sub6_desc}")
    raw_art_tokens = _tokenize_content(art_text)
    # Remove explicit exclusions and contradictory sibling-exclusive nouns unless owned at leaf/sub6 level
    art_tokens = (
        (raw_art_tokens - h_intel.explicit_exclusions - h_intel.contradictory_sibling_articles)
        | leaf_art_tokens
        | h_intel.inherited_parent_articles
    )
    parent_hd_tokens = _tokenize_content(pos_hd4 or hd4_desc) - h_intel.explicit_exclusions
    func_clauses = re.findall(r"\b(?:for|used\s+in|designed\s+(?:for|to))\s+([a-z0-9\s]{3,40}?)(?:[,;]|$)", f"{item_desc} {sub6_desc} {hd4_desc}".lower())
    functional_tokens = _tokenize_content(" ".join(func_clauses))
    dynamic_mat_cues = {
        _stem(c) for cues in _MATERIAL_FAMILIES.values() for c in cues if " " not in c
    } | hi.corpus_material_tokens
    mat_tokens = _tokenize_content(" ".join(mat_kws)) | (_tokenize_content(item_desc) & dynamic_mat_cues) | h_intel.statutory_materials
    chap_tokens = _tokenize_content(chap_title)
    mat_fams = _detect_material_families(_tokenize_content(mat_text), mat_text)
    stat_mat_raw = " ".join([pos_item or item_desc, pos_stat or stat_desc, pos_sub6 or sub6_desc, pos_hd4 or hd4_desc])
    stat_mat_text = re.sub(r"\(\s*for\s+example[^)]*\)", " ", stat_mat_raw, flags=re.IGNORECASE)
    stat_mat_text = re.sub(r"\bwhether\s+or\s+not\b[^,;)]*", " ", stat_mat_text, flags=re.IGNORECASE)
    stat_mat_fams = _detect_material_families(_tokenize_content(stat_mat_text), stat_mat_text)
    stat_mat_tokens = (_tokenize_content(stat_mat_text) & dynamic_mat_cues) | h_intel.statutory_materials

    prof = CandidateProfile(
        hsn_code=hsn,
        code_length=code_len,
        chapter_code=chap_code,
        chapter_title=chap_title,
        statutory_description=stat_desc,
        tariff_item_desc=item_desc,
        subheading_6digit_desc=sub6_desc,
        heading_4digit_desc=hd4_desc,
        article_keywords=art_kws,
        material_keywords=mat_kws,
        consumer_synonyms=cons_syns,
        article_tokens=art_tokens,
        leaf_article_tokens=leaf_art_tokens,
        parent_heading_tokens=parent_hd_tokens,
        functional_tokens=functional_tokens,
        material_tokens=mat_tokens,
        statutory_material_tokens=stat_mat_tokens,
        chapter_tokens=chap_tokens,
        material_families=mat_fams,
        statutory_material_families=stat_mat_fams,
        is_qualifying_only_leaf=h_intel.is_qualifying_only_leaf,
        qualifying_reason=h_intel.qualifying_reason,
        inherited_parent_articles=set(h_intel.inherited_parent_articles),
        explicit_exclusions=set(h_intel.explicit_exclusions),
        contradictory_sibling_articles=set(h_intel.contradictory_sibling_articles),
        sibling_shared_tokens=set(h_intel.sibling_shared_tokens),
        sibling_distinguishing_tokens=set(h_intel.sibling_distinguishing_tokens),
    )
    if len(_PROFILE_CACHE) < 10000 and not art_kws and not mat_kws and not cons_syns:
        _PROFILE_CACHE[cache_key] = prof
    return prof


_DEMOGRAPHIC_TOKENS = {
    "men", "man", "women", "woman", "boy", "boys", "girl", "girls",
    "child", "children", "infant", "infants", "baby", "babies",
}
_QUAL_NEUTRAL_TOKENS = (
    _STOPWORDS
    | _DEMOGRAPHIC_TOKENS
    | {
        "like", "similar", "kind", "type", "types", "sort", "form", "forms",
        "use", "used", "using", "purpose", "purposes", "designed", "suitable",
        "primarily", "mainly", "principally", "source", "sources", "fitting",
        "fittings", "complete", "handle", "handling", "liquid", "liquids",
        "new", "general", "item", "items", "whether", "having", "fitted",
        "equipped", "incorporating", "therefor", "herein", "only", "solely",
        "not", "elsewhere", "specified", "included",
    }
)


def _split_disjunctive_parts(clause: str) -> List[str]:
    """Splits a statutory clause by top-level ',', ';', 'or', or 'and' outside parentheses."""
    if not clause:
        return []
    parts: List[str] = []
    buf: List[str] = []
    depth = 0
    low = clause.lower()
    i = 0
    n = len(clause)
    while i < n:
        ch = clause[i]
        if ch == "(":
            depth += 1
            buf.append(ch)
            i += 1
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
            i += 1
        elif depth == 0 and ch in {",", ";"}:
            part = "".join(buf).strip()
            if part:
                parts.append(part)
            buf = []
            i += 1
        elif depth == 0 and low[i:i + 4] == " or ":
            part = "".join(buf).strip()
            if part:
                parts.append(part)
            buf = []
            i += 4
        elif depth == 0 and low[i:i + 5] == " and ":
            part = "".join(buf).strip()
            if part:
                parts.append(part)
            buf = []
            i += 5
        else:
            buf.append(ch)
            i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _evaluate_statutory_qualifiers(
    product_intent: ProductIntentStructure,
    profile: CandidateProfile,
    primary_id_tokens: Set[str],
    dynamic_mat_cues: Set[str],
    query_all_toks: Set[str],
    query_subtype_mods: Set[str],
    statutory_all_tokens: Set[str],
    leaf_clauses_are_qualifiers: bool,
) -> Tuple[List[str], bool]:
    """
    Generic, zero-hardcoding check of statutory subheading/tariff-item qualifiers.
    Returns:
      - unconfirmed_qualifiers: statutory qualifiers required by the candidate's
        active subheading/leaf clause that are absent from the query.
      - specialized_subtype_mismatch: True when the leaf names a specialized
        modified subtype whose restrictive modifiers
        are absent from the query while the query states a different subtype modifier.
    """
    pos_item, _, _, _ = extract_statutory_exclusions(profile.tariff_item_desc or "")
    pos_sub6, _, _, _ = extract_statutory_exclusions(profile.subheading_6digit_desc or "")
    # Ignore truncated subheading stubs (e.g. 'DES' for 'DESIGNED FOR...')
    if pos_sub6 and len(pos_sub6.strip()) <= 4 and pos_item and pos_item.upper().startswith(pos_sub6.strip().upper()):
        pos_sub6 = ""

    # Recover compound hyphenated tokens in query (e.g. non-electrical -> nonelectrical)
    q_raw_low = f"{product_intent.raw_description or ''} {product_intent.finished_article or ''} {product_intent.processing_form or ''} {product_intent.function_use or ''}".lower()
    q_expanded_toks = set(query_all_toks)
    for hy in re.findall(r"\b[a-z0-9]+-[a-z0-9]+\b", q_raw_low):
        q_expanded_toks.add(_stem(hy.replace("-", "")))
    if "led" in q_expanded_toks:
        q_expanded_toks.update({"light", "emitting", "diode"})
    if "light" in q_expanded_toks and "emitting" in q_expanded_toks and "diode" in q_expanded_toks:
        q_expanded_toks.add("led")

    unconfirmed: List[str] = []
    seen_unconf: Set[str] = set()
    leaf_restrictive_unconf: Set[str] = set()
    leaf_has_head = False

    _FUNCTIONAL_SCOPE_CLAUSE_RE = re.compile(
        r"\b(?:designed\s+for|solely\s+(?:for|with)|principally\s+(?:for|with)|suitable\s+for|of\s+a\s+kind\s+used|powered\s+by|operated\s+by)\b",
        re.IGNORECASE,
    )

    def _inspect_clause(clause_text: str, is_leaf: bool) -> None:
        nonlocal leaf_has_head
        clean = (clause_text or "").strip()
        if not clean or clean.upper() in {"OTHER", "OTHERS"}:
            return
        clean_toks = _tokenize_content(clean)
        clause_names_head = bool(clean_toks & primary_id_tokens)
        clause_is_functional_scope = bool(_FUNCTIONAL_SCOPE_CLAUSE_RE.search(clean))
        if not clause_names_head and not clause_is_functional_scope:
            return
        # Preserve negative compound cues like 'non-electrical' as single identifiable qualifier strings
        neg_compounds = [m.lower() for m in re.findall(r"\bnon-[a-z0-9-]{3,}\b", clean, re.IGNORECASE)]
        for nc in neg_compounds:
            nc_flat = _stem(nc.replace("-", ""))
            if nc_flat not in q_expanded_toks and nc not in q_raw_low:
                if nc not in seen_unconf:
                    seen_unconf.add(nc)
                    unconfirmed.append(nc)
                    if is_leaf:
                        leaf_restrictive_unconf.add(nc)

        parts = _split_disjunctive_parts(clean)
        if not parts:
            return
        # Check if parts form an enumeration of article alternatives where one part matched
        part_toks_list = [_tokenize_content(p) for p in parts]
        matched_parts = [
            idx for idx, ptoks in enumerate(part_toks_list)
            if ((ptoks - primary_id_tokens) & q_expanded_toks) and not (ptoks <= _QUAL_NEUTRAL_TOKENS)
        ]
        if not matched_parts:
            matched_parts = [
                idx for idx, ptoks in enumerate(part_toks_list)
                if (ptoks & q_expanded_toks) and not (ptoks <= _QUAL_NEUTRAL_TOKENS)
            ]
        # If multiple disjunctive parts exist and at least one matched, inspect ONLY matched parts
        # plus any pre-list modifier in part 0 (e.g., "ELECTRIC TABLE, DESK...").
        # If no part matched (e.g. pure qualifier clause or unconfirmed specialized leaf), inspect part 0 / all non-alt tokens.
        if len(parts) > 1 and matched_parts:
            inspect_indices = sorted(set(matched_parts) | {0})
        elif len(parts) > 1:
            # Disjunctive list with no part matched: inspect shared/leading modifiers in part 0 only
            inspect_indices = [0]
        else:
            inspect_indices = [0]

        for idx in inspect_indices:
            ptoks = part_toks_list[idx]
            if is_leaf and (ptoks & primary_id_tokens):
                leaf_has_head = True
            for tok in sorted(ptoks):
                if (
                    tok in q_expanded_toks
                    or tok in primary_id_tokens
                    or tok in dynamic_mat_cues
                    or tok in _QUAL_NEUTRAL_TOKENS
                    or tok.isdigit()
                    or len(tok) < 3
                ):
                    continue
                # Skip tokens inside already-captured non-X compound
                if any(tok in _tokenize_content(nc.replace("-", " ")) for nc in neg_compounds):
                    continue
                # In multi-part enumeration where part 0 wasn't the matched part, only flag pre-head modifiers of part 0
                if len(parts) > 1 and matched_parts and idx == 0 and idx not in matched_parts:
                    # Only treat tokens in part 0 that do NOT look like alternative sibling nouns
                    # (Wait: if part 0 has >=2 tokens and only the trailing token is a noun-like sibling,
                    # e.g., "ELECTRIC TABLE", keep leading modifier "electric").
                    raw_p0 = [w for w in re.findall(r"\b[a-z0-9]{2,}\b", parts[0].lower()) if w not in _STOPWORDS]
                    if len(raw_p0) < 2 or tok == _stem(raw_p0[-1]):
                        continue
                if tok not in seen_unconf:
                    seen_unconf.add(tok)
                    unconfirmed.append(tok)
                    if is_leaf:
                        leaf_restrictive_unconf.add(tok)

    _inspect_clause(pos_sub6, is_leaf=False)
    _inspect_clause(pos_item, is_leaf=True)

    # Require at least 2 unconfirmed specialized leaf qualifiers (or an unconfirmed
    # non-electric/role qualifier alongside a query subtype modifier) to demote a shared
    # head noun all the way to RELATED_DIFFERENT_ARTICLE; single missing qualifiers remain
    # flagged in `unconfirmed_qualifiers` (blocking SUPPORTED and triggering clarification).
    specialized_subtype_mismatch = bool(
        not leaf_clauses_are_qualifiers
        and leaf_has_head
        and len(leaf_restrictive_unconf) >= 2
        and query_subtype_mods
        and bool(query_subtype_mods - statutory_all_tokens)
    )
    return unconfirmed, specialized_subtype_mismatch


def evaluate_candidate_evidence(
    product_intent: ProductIntentStructure,
    profile: CandidateProfile,
    relation_value: str,
    cross_encoder_confidence: float,
) -> CandidateEvidenceResult:
    """
    Evaluates candidate applicability using Stage 1 ProductIntentStructure and
    the candidate's normalized statutory profile.
    """
    head_tokens = _tokenize_content(product_intent.finished_article)
    # Remove pure material tokens and generic modifiers when checking core article identity
    all_mat_cues = {_stem(c) for cues in _MATERIAL_FAMILIES.values() for c in cues if " " not in c}
    generic_stems = {_stem(g) for g in _GENERIC_MODIFIERS}
    article_core_tokens = head_tokens - all_mat_cues - generic_stems
    if not article_core_tokens:
        article_core_tokens = head_tokens - all_mat_cues
    raw_alias_tokens = _tokenize_content(" ".join(getattr(product_intent, "alternative_names_and_aliases", []) or []))
    alias_core_tokens = raw_alias_tokens - all_mat_cues - generic_stems
    effective_article_core = article_core_tokens | alias_core_tokens

    statutory_subject_raw = extract_statutory_subject_text(
        f"{profile.tariff_item_desc} ; {profile.statutory_description} ; {profile.subheading_6digit_desc} ; {profile.heading_4digit_desc}"
    )
    statutory_subject_tokens = _tokenize_content(statutory_subject_raw)
    statutory_all_tokens = _tokenize_content(
        f"{profile.tariff_item_desc} {profile.statutory_description} {profile.subheading_6digit_desc} {profile.heading_4digit_desc}"
    )
    object_clause_only_tokens = statutory_all_tokens - statutory_subject_tokens

    # 1. Article identity matching (deduplicated by canonical stem; no generic-modifier phrase inflation
    #    and no object/packaging-clause false attribution)
    article_matches: List[str] = []
    seen_art_stems: Set[str] = set()
    art_phrase_pool = profile.article_keywords + profile.consumer_synonyms
    head_low = product_intent.finished_article.lower()
    for phrase in art_phrase_pool:
        if not phrase:
            continue
        p_toks = _tokenize_content(phrase) - all_mat_cues - generic_stems
        if p_toks and p_toks.issubset(object_clause_only_tokens) and not (p_toks & statutory_subject_tokens):
            continue
        if phrase in head_low or (p_toks and p_toks.issubset(effective_article_core)):
            canon = " ".join(sorted(p_toks)) if p_toks else phrase
            if canon not in seen_art_stems:
                seen_art_stems.add(canon)
                article_matches.append(phrase)
    for tok in sorted(effective_article_core & profile.article_tokens):
        if tok in object_clause_only_tokens and tok not in statutory_subject_tokens:
            continue
        if tok not in seen_art_stems and not any(tok in _tokenize_content(m) for m in article_matches):
            seen_art_stems.add(tok)
            article_matches.append(tok)

    statutory_article_matches = sorted((effective_article_core - _BROAD_SUPERORDINATES) & statutory_subject_tokens)
    matched_via_alias_only = bool(article_matches) and not (article_core_tokens & profile.article_tokens)

    # 2. Material & composition matching (evaluated separately from article identity)
    query_mat_text = " ".join(product_intent.constituent_materials)
    query_mat_tokens = _tokenize_content(query_mat_text) | (head_tokens & all_mat_cues)
    query_mat_fams = _detect_material_families(query_mat_tokens, f"{product_intent.finished_article} {query_mat_text}")

    material_matches: List[str] = []
    statutory_material_matches: List[str] = []
    metadata_material_matches: List[str] = []
    seen_mat_stems: Set[str] = set()
    seen_stat_mat_stems: Set[str] = set()
    _synthetic_component_kw_re = re.compile(
        r"\b(?:specialized\s+component\s+material|welding\s+tip|torch\s+body|mixer|regulators?|electrode|filament|circuit\s+board|connectors?|microprocessors?)\b",
        re.IGNORECASE,
    )
    _machinery_hd4_no_stat_mat = (
        not profile.statutory_material_families
        and profile.chapter_code in {"84", "85", "87"}
        and bool(re.search(r"\b(?:machinery|machines?|apparatus|appliances?|soldering|brazing|welding|tempering)\b", profile.heading_4digit_desc or "", re.IGNORECASE))
    )
    for tok in sorted(query_mat_tokens & profile.statutory_material_tokens):
        if tok not in seen_stat_mat_stems:
            seen_stat_mat_stems.add(tok)
            statutory_material_matches.append(tok)
    if query_mat_fams and profile.statutory_material_families:
        for fam in sorted(query_mat_fams & profile.statutory_material_families):
            if fam not in seen_stat_mat_stems:
                seen_stat_mat_stems.add(fam)
                statutory_material_matches.append(fam)

    for tok in sorted(query_mat_tokens & (profile.statutory_material_tokens if _machinery_hd4_no_stat_mat else profile.material_tokens)):
        if tok not in seen_mat_stems:
            seen_mat_stems.add(tok)
            material_matches.append(tok)
            if tok not in seen_stat_mat_stems:
                metadata_material_matches.append(tok)
    for kw in profile.material_keywords:
        if not kw or _synthetic_component_kw_re.search(kw) or _machinery_hd4_no_stat_mat:
            continue
        if profile.statutory_material_families:
            kw_fams = _detect_material_families(_tokenize_content(kw), kw)
            if kw_fams and not (kw_fams & profile.statutory_material_families):
                continue
        if kw in f"{head_low} {query_mat_text.lower()}":
            kw_stem = _stem(kw)
            if kw_stem not in seen_mat_stems:
                seen_mat_stems.add(kw_stem)
                material_matches.append(kw)
                if kw_stem not in seen_stat_mat_stems:
                    metadata_material_matches.append(kw)
    if not material_matches and query_mat_fams and profile.statutory_material_families:
        for fam in sorted(query_mat_fams & profile.statutory_material_families):
            material_matches.append(fam)

    # 3. Chapter & heading compatibility (supporting evidence only, never standalone proof)
    intent_all_tokens = _tokenize_content(
        f"{product_intent.finished_article} {query_mat_text} {product_intent.processing_form or ''} {product_intent.function_use or ''}"
    )
    chapter_compatible = bool(intent_all_tokens & profile.chapter_tokens) or bool(article_matches)
    heading_tokens = _tokenize_content(f"{profile.heading_4digit_desc} {profile.subheading_6digit_desc}")
    heading_compatible = bool(article_core_tokens & heading_tokens) or bool(article_matches)

    # Functional role alignment: distinguish household/storage articles vs conveyance/packing containers
    query_role_text = f"{product_intent.raw_description} {product_intent.finished_article} {product_intent.function_use or ''}"
    cand_role_text = f"{profile.heading_4digit_desc} {profile.subheading_6digit_desc} {profile.statutory_description}"
    q_household = bool(_HOUSEHOLD_ROLE_RE.search(query_role_text))
    q_conveyance = bool(_CONVEYANCE_ROLE_RE.search(query_role_text))
    c_household = bool(_HOUSEHOLD_ROLE_RE.search(cand_role_text))
    c_conveyance = bool(_CONVEYANCE_ROLE_RE.search(cand_role_text))
    role_mismatch = ""
    if q_household and not q_conveyance and c_conveyance and not c_household:
        role_mismatch = "household_storage_vs_conveyance_packing"
    elif q_conveyance and not q_household and c_household and not c_conveyance:
        role_mismatch = "conveyance_packing_vs_household_storage"

    # Complete-article vs spare-part role protection (universal across machinery/apparatus)
    q_asks_parts = bool(_QUERY_PARTS_CUES_RE.search(query_role_text))
    leaf_low = (profile.tariff_item_desc or "").strip().lower()
    # Standalone separately-presented sub-units classified under a parent "PARTS" subheading
    # (e.g. "SEPARATELY PRESENTED INDOOR UNITS OR OUTDOOR UNITS") are valid leaf matches for "unit" queries
    # as long as the leaf description itself does not start with "OF ..." or name "PARTS".
    leaf_explicit_standalone_unit = bool(
        not _CAND_PARTS_DESC_RE.match(leaf_low)
        and not _CAND_OF_MACHINE_RE.match(leaf_low)
        and re.search(r"\bseparately\s+presented\b", leaf_low)
        and re.search(r"\bunit(?:s)?\b", query_role_text.lower())
        and re.search(r"\bunit(?:s)?\b", leaf_low)
    )
    c_is_parts_only = bool(
        (
            _CAND_PARTS_SUB6_RE.match(profile.subheading_6digit_desc or "")
            and not leaf_explicit_standalone_unit
        )
        or _CAND_PARTS_DESC_RE.match(profile.tariff_item_desc or "")
        or (
            bool(_CAND_PARTS_STAT_RE.search(profile.statutory_description or ""))
            and not leaf_explicit_standalone_unit
        )
        or bool(_CAND_PARTS_DESC_RE.match(profile.heading_4digit_desc or ""))
    )
    q_explicit_parts = bool(
        re.search(
            r"\b(?:part|parts|spare|spares|component|components|accessory|accessories|subassembly)\b",
            query_role_text,
            re.IGNORECASE,
        )
    )
    _sub_complete_named = bool(
        profile.subheading_6digit_desc
        and profile.subheading_6digit_desc.strip().upper() not in {"OTHER", "OTHERS"}
        and not re.search(r"\b(?:parts?|accessories|attachments?)\b", profile.subheading_6digit_desc, re.IGNORECASE)
    )
    _cand_mentions_parts = bool(
        re.search(
            r"\b(?:parts?(?:\s+thereof|\s+of|\s+for|\s+and\s+accessories)?|accessories|attachments?)\b",
            f"{profile.subheading_6digit_desc} {profile.tariff_item_desc}",
            re.IGNORECASE,
        )
        or (
            not _sub_complete_named
            and re.search(
                r"\b(?:parts?(?:\s+thereof|\s+of|\s+for|\s+and\s+accessories)?|accessories|attachments?)\b",
                profile.heading_4digit_desc or "",
                re.IGNORECASE,
            )
        )
    )
    if c_is_parts_only and not q_asks_parts:
        role_mismatch = "complete_article_vs_parts"
    elif q_explicit_parts and not c_is_parts_only and not _cand_mentions_parts:
        role_mismatch = "parts_vs_complete_article"

    # Detect generic-superordinate-only article match when query has more specific nouns
    matched_stems = {_stem(t) for m in article_matches for t in _tokenize_content(m)}
    specific_query_tokens = article_core_tokens - _BROAD_SUPERORDINATES
    generic_only_match = bool(article_matches) and bool(specific_query_tokens) and not bool(matched_stems & specific_query_tokens)

    # 4. Contradiction vs Missing Attribute detection
    contradictions: List[str] = []
    missing_attributes: List[str] = []

    if query_mat_fams and profile.statutory_material_families:
        # Heading clauses with permissive "any material or of X" (e.g. Heading 9404 bedding stuffed
        # with "any material or of cellular rubber or plastics") do not contradict non-plastic/rubber leaves
        # unless the 6-digit subheading or 8-digit tariff item itself mandates a specific material.
        sub_leaf_txt = f"{profile.subheading_6digit_desc} {profile.tariff_item_desc}".strip()
        sub_leaf_fams = _detect_material_families(_tokenize_content(sub_leaf_txt), sub_leaf_txt)
        permissive_any_mat = (
            not sub_leaf_fams
            and bool(re.search(r"\bany\s+material\b", profile.heading_4digit_desc or "", re.IGNORECASE))
        )
        # When subheading/leaf explicitly declares material families (e.g. 391710 "OF HARDENED PROTEIN"
        # under Heading 3917 "OF PLASTICS"), test compatibility against leaf-level families first.
        target_cand_fams = sub_leaf_fams if sub_leaf_fams else profile.statutory_material_families
        has_compatible = permissive_any_mat
        if not has_compatible:
            for qf in query_mat_fams:
                if qf in target_cand_fams:
                    has_compatible = True
                    break
                for cf in target_cand_fams:
                    if frozenset({qf, cf}) in _COMPATIBLE_FAMILIES:
                        has_compatible = True
                        break
                if has_compatible:
                    break
        if not has_compatible:
            contradictions.append(
                f"Material contradiction: query states {sorted(query_mat_fams)}, statutory description specifies {sorted(target_cand_fams)}"
            )
    elif not query_mat_fams and profile.statutory_material_families:
        missing_attributes.append(f"material ({'/'.join(sorted(profile.statutory_material_families))})")

    # Specific polymer sub-family check (when both query and leaf/sub6/heading name specific Ch 39 polymers)
    q_poly_raw = f"{product_intent.finished_article or ''} {query_mat_text} {product_intent.raw_description or ''}".lower()
    c_poly_raw = f"{profile.subheading_6digit_desc or ''} {profile.tariff_item_desc or ''}".lower()
    q_polymers = {k for k, pat in _SPECIFIC_POLYMER_PATTERNS.items() if re.search(pat, q_poly_raw)}
    c_polymers = {k for k, pat in _SPECIFIC_POLYMER_PATTERNS.items() if re.search(pat, c_poly_raw)}
    if not c_polymers and profile.heading_4digit_desc:
        hd_poly_pos, _, _, _ = extract_statutory_exclusions(profile.heading_4digit_desc)
        hd_poly_text = (hd_poly_pos or profile.heading_4digit_desc).lower()
        c_polymers = {k for k, pat in _SPECIFIC_POLYMER_PATTERNS.items() if re.search(pat, hd_poly_text)}
    # Treat polyester vs pet consistently, and ignore generic cellulose when specific regenerated/acetate matches
    if q_polymers and c_polymers and not (q_polymers & c_polymers):
        # Allow cellulose_acetate vs cellulose compat only if cand doesn't name a distinct ester
        contradictions.append(
            f"Polymer contradiction: query specifies {sorted(q_polymers)}, leaf/subheading specifies {sorted(c_polymers)}"
        )

    # Chapter 98 (Special Import Regimes: 9801 Project Imports, 9802 Lab Chemicals,
    # 9803 Baggage, 9804 Personal Use by Post/Air, 9805 Ship/Aircraft Stores) requires explicit regime cues.
    hsn4 = str(profile.hsn_code or "").strip()[:4]
    if profile.chapter_code == "98" and hsn4 in {"9801", "9802", "9803", "9804", "9805"}:
        full_q_low = f"{product_intent.raw_description or ''} {product_intent.finished_article or ''} {product_intent.packaging_or_presentation or ''} {product_intent.function_use or ''}".lower()
        regime_patterns = {
            "9801": r"\b(?:project\s+import|initial\s+setting\s+up|substantial\s+expansion|power\s+project)\b",
            "9802": r"\b(?:laboratory\s+chemical|500\s*g|500\s*ml)\b",
            "9803": r"\b(?:baggage|passenger|crew)\b",
            "9804": r"\b(?:personal\s+use|imported\s+by\s+post|postal\s+import)\b",
            "9805": r"\b(?:stores\s+on\s+board|vessel|aircraft\s+stores)\b",
        }
        if not re.search(regime_patterns[hsn4], full_q_low):
            contradictions.append(
                f"Chapter 98 special-provision regime (Heading {hsn4}) requires explicit import regime confirmation not present in description"
            )

    # Processing / construction contradiction checks (e.g. knitted vs not knitted or crocheted)
    proc_low = f"{product_intent.processing_form or ''} {product_intent.finished_article}".lower()
    cand_hier_low = f"{profile.chapter_title} {profile.heading_4digit_desc} {profile.subheading_6digit_desc} {profile.tariff_item_desc} {profile.statutory_description}".lower()
    if re.search(r"\b(?:knitted|crocheted|knit)\b", proc_low) and not re.search(r"\bnot\s+knitted\b", proc_low):
        if re.search(r"\bnot\s+knitted(?:\s+or\s+crocheted)?\b", cand_hier_low) or re.search(r"\bwoven\b", cand_hier_low):
            contradictions.append("Construction contradiction: query specifies knitted/crocheted, candidate is not knitted / woven")
    elif re.search(r"\b(?:woven|not\s+knitted)\b", proc_low):
        if re.search(r"\bknitted\s+or\s+crocheted\b", cand_hier_low) and not re.search(r"\bnot\s+knitted\b", cand_hier_low):
            contradictions.append("Construction contradiction: query specifies woven/not knitted, candidate is knitted or crocheted")
    if re.search(r"\bseamless\b", proc_low) and re.search(r"\bwelded\b", cand_hier_low) and not re.search(r"\bseamless\b", cand_hier_low):
        contradictions.append("Construction contradiction: query specifies seamless, candidate is welded")
    elif re.search(r"\bwelded\b", proc_low) and not re.search(r"\bseamless\b", proc_low) and re.search(r"\bseamless\b", cand_hier_low) and not re.search(r"\bwelded\b", cand_hier_low):
        contradictions.append("Construction contradiction: query specifies welded, candidate is seamless")
    if re.search(r"\bflexible\b", proc_low) and not re.search(r"\brigid\b", proc_low) and re.search(r"\brigid\b", cand_hier_low) and not re.search(r"\bflexible\b", cand_hier_low):
        contradictions.append("Form contradiction: query specifies flexible, candidate is rigid")
    elif re.search(r"\brigid\b", proc_low) and not re.search(r"\bflexible\b", proc_low) and re.search(r"\bflexible\b", cand_hier_low) and not re.search(r"\brigid\b", cand_hier_low):
        contradictions.append("Form contradiction: query specifies rigid, candidate is flexible")
    if re.search(r"\broasted\b", proc_low) and re.search(r"\bnot\s+roasted\b|\bunroasted\b", cand_hier_low):
        contradictions.append("Process contradiction: query specifies roasted, candidate is unroasted")
    q_full_state = f"{proc_low} {product_intent.raw_description or ''}".lower()
    cand_media_low = re.sub(r"\bwhether\s+or\s+not\s+recorded\b", "optionally_recorded", cand_hier_low)
    if (
        re.search(r"\b(?:unrecorded|blank|recordable)\b", q_full_state)
        and re.search(r"\brecorded\b", cand_media_low)
        and not re.search(r"\b(?:unrecorded|recordable|blank)\b", cand_media_low)
    ):
        contradictions.append("State contradiction: query specifies unrecorded/blank/recordable media, candidate specifies recorded media")
    elif (
        re.search(r"\brecorded\b", q_full_state)
        and not re.search(r"\b(?:unrecorded|recordable|blank)\b", q_full_state)
        and re.search(r"\bunrecorded\b", cand_media_low)
        and not re.search(r"\brecorded\b", cand_media_low)
    ):
        contradictions.append("State contradiction: query specifies recorded media, candidate specifies unrecorded media")

    # Mutually-exclusive prime-mover / power-source contradiction (e.g. wind vs water/steam/solar/nuclear)
    _power_sources = {
        "wind": r"\bwind[-\s]*powered\b|\bwind\s+turbine\b|\bwindmill\b",
        "water_hydro": r"\bwater\s+turbine\b|\bhydro[-\s]*electric\b|\bhydraulic\s+turbine\b",
        "steam": r"\bsteam\s+turbine\b|\bvapor\s+turbine\b",
        "solar": r"\bsolar\b|\bphotovoltaic\b",
        "nuclear": r"\bnuclear\s+reactor\b",
    }
    q_pm = {k for k, pat in _power_sources.items() if re.search(pat, q_full_state)}
    c_pm = {k for k, pat in _power_sources.items() if re.search(pat, cand_hier_low)}
    if q_pm and c_pm and not (q_pm & c_pm):
        contradictions.append(
            f"Power-source contradiction: query specifies {sorted(q_pm)}, candidate specifies {sorted(c_pm)}"
        )

    # Mutually-exclusive electrical vs non-electrical and LED vs non-LED functional scope checks
    # Strip negative prefixes ("non-electrical", "non-electric", "other than electric") before checking positive "electric".
    _q_pos_elec_txt = re.sub(r"\b(?:non[-\s]*electric(?:al)?|other\s+than\s+electric(?:al)?|not\s+electric(?:al)?)\b", " ", q_full_state)
    _c_pos_elec_txt = re.sub(r"\b(?:non[-\s]*electric(?:al)?|other\s+than\s+electric(?:al)?|not\s+electric(?:al)?)\b", " ", cand_hier_low)
    q_non_electric = bool(re.search(r"\bnon[-\s]*electric(?:al)?\b", q_full_state))
    q_electric = bool(re.search(r"\belectric(?:al)?\b", _q_pos_elec_txt))
    c_non_electric = bool(re.search(r"\bnon[-\s]*electric(?:al)?\b", cand_hier_low))
    c_electric = bool(re.search(r"\belectric(?:al)?\b", _c_pos_elec_txt))
    if q_electric and not q_non_electric and c_non_electric and not c_electric:
        contradictions.append("Functional contradiction: query specifies electric/electrical, candidate specifies non-electrical")
    elif q_non_electric and not q_electric and c_electric and not c_non_electric:
        contradictions.append("Functional contradiction: query specifies non-electrical, candidate specifies electric/electrical")

    _q_pos_led_txt = re.sub(r"\b(?:non[-\s]*led|not\s+led|other\s+than\s+led)\b", " ", q_full_state)
    q_non_led = bool(re.search(r"\b(?:non[-\s]*led|not\s+led|other\s+than\s+led|incandescent|halogen|fluorescent)\b", q_full_state))
    q_led = bool(re.search(r"\b(?:led|light[-\s]*emitting\s+diode)\b", _q_pos_led_txt))
    c_solely_led = bool(re.search(r"\bsolely\s+with\s+light[-\s]*emitting\s+diode|\bsolely\s+with\s+led\b", cand_hier_low))
    if q_non_led and not q_led and c_solely_led:
        contradictions.append("Light-source contradiction: query specifies non-LED/conventional bulb, candidate requires solely LED light sources")

    # Statutory engine/propulsion type contradiction (spark-ignition/petrol vs compression-ignition/diesel,
    # and single IC propulsion vs dual IC + electric-motor hybrid "WITH BOTH ... AND ELECTRIC MOTOR")
    _q_eng_text = f"{proc_low} {product_intent.raw_description or ''}".lower()
    _cand_pos_eng = re.sub(r"\bother\s+than\s+spark[-\s]*ignition\b|\bnot\s+spark[-\s]*ignition\b", " ", cand_hier_low)
    q_spark = bool(re.search(r"\b(?:petrol|gasoline|spark[-\s]*ignition)\b", _q_eng_text))
    q_diesel = bool(re.search(r"\b(?:diesel|compression[-\s]*ignition)\b", _q_eng_text))
    q_electric_hybrid = bool(re.search(r"\b(?:electric(?:\s+motor)?|hybrid|hev|phev|plug[-\s]*in|dual[-\s]*power)\b", _q_eng_text))
    c_spark = bool(re.search(r"\b(?:spark[-\s]*ignition|petrol|gasoline)\b", _cand_pos_eng))
    c_diesel = bool(re.search(r"\b(?:compression[-\s]*ignition|diesel)\b", cand_hier_low))
    c_hybrid_electric = bool(re.search(r"\bwith\s+both\b[^;]*\band\s+electric\s+motor\b", cand_hier_low))
    if q_spark and not q_diesel and c_diesel and not c_spark:
        contradictions.append("Propulsion contradiction: query specifies spark-ignition/petrol, candidate specifies diesel/compression-ignition")
    elif q_diesel and not q_spark and c_spark and not c_diesel:
        contradictions.append("Propulsion contradiction: query specifies diesel/compression-ignition, candidate specifies spark-ignition/petrol")
    if (q_diesel or q_spark) and not q_electric_hybrid and c_hybrid_electric:
        contradictions.append("Propulsion contradiction: statutory subheading requires both internal combustion engine and electric motor (hybrid), query specifies single-engine propulsion")

    # Generic negated-attribute check (e.g., "non-circular" vs "circular", "unplasticised" vs "plasticised")
    query_neg_source = f"{proc_low} {product_intent.raw_description or ''}".lower()
    cand_pos_low = re.sub(r"\b(?:non[-\s]+|not\s+|un)([a-z]{4,})\b", " ", cand_hier_low)
    _neg_stop = {"this", "that", "with", "from", "than", "more", "less", "such", "other", "none"}
    neg_attrs: Set[str] = set()
    for neg_attr in re.findall(r"\bnon[-\s]+([a-z]{4,})\b", query_neg_source):
        if neg_attr not in _neg_stop:
            neg_attrs.add(neg_attr)
    for neg_attr in re.findall(r"\bun([a-z]{5,}(?:ed|ised|ized|able|ible|bleached|worked|alloyed))\b", query_neg_source):
        if neg_attr not in _neg_stop:
            neg_attrs.add(neg_attr)
    for neg_attr in sorted(neg_attrs):
        if re.search(rf"\b{re.escape(neg_attr)}\b", cand_pos_low):
            contradictions.append(
                f"Attribute contradiction: query specifies un/non-{neg_attr}, candidate specifies {neg_attr}"
            )

    # Negative statutory phrasing check (e.g., "not containing X", "other than T-shirts"),
    # explicitly ignoring permissive "whether or not containing X" clauses.
    cand_desc_low = re.sub(
        r"\bwhether\s+or\s+not(?:\s+containing)?\b",
        "optionally_including",
        " | ".join([
            profile.heading_4digit_desc or "",
            profile.subheading_6digit_desc or "",
            profile.tariff_item_desc or "",
            profile.statutory_description or "",
        ]).lower(),
    )
    neg_matches = re.findall(r"\b(?:not\s+containing|other\s+than(?:\s+of)?|excluding)\s+([a-z0-9\-\s]{3,60}?)(?:[,;\)\|\.]|$)", cand_desc_low)
    query_full_low = f"{product_intent.finished_article} {query_mat_text} {' '.join(product_intent.ingredients_or_additives)} {product_intent.processing_form or ''} {product_intent.raw_description or ''}".lower()
    # Strip negative statutory clauses inside the query itself ("other than X", "not containing X", "excluding X")
    # so the query's own exclusion phrasing is never mistaken for a positive attribute that contradicts the tariff item.
    query_positive_low = re.sub(
        r"\b(?:other\s+than(?:\s+of)?|not\s+containing|excluding)\b[^,;\)\|\.]*(?:[,;\)\|\.]|$)",
        " ",
        query_full_low,
    )
    query_positive_low = re.sub(
        r"\b(?:other\s+than(?:\s+of)?|not\s+containing|excluding)\b[^,;\)\|\.]*$",
        " ",
        query_positive_low,
    )
    _q_hyphen_words = {_stem(t.replace("-", "")) for t in re.findall(r"\b[a-z0-9]+-[a-z0-9]+\b", query_positive_low)}
    # Strip hyphenated tokens from base tokenization so "t-shirt" -> "tshirt" (not plain "shirt")
    q_full_no_hyphen = re.sub(r"\b[a-z0-9]+-[a-z0-9]+\b", " ", query_positive_low)
    q_full_toks = _tokenize_content(q_full_no_hyphen) | _q_hyphen_words
    for neg_phrase in neg_matches:
        neg_clean = re.sub(r"\s+of\s+(?:the\s+)?headings?\s+\d{4}.*$", "", neg_phrase.strip()).strip()
        if not neg_clean:
            continue
        _neg_hw = {_stem(t.replace("-", "")) for t in re.findall(r"\b[a-z0-9]+-[a-z0-9]+\b", neg_clean)}
        _neg_no_hyphen = re.sub(r"\b[a-z0-9]+-[a-z0-9]+\b", " ", neg_clean)
        neg_toks = _tokenize_content(_neg_no_hyphen) | _neg_hw
        if neg_toks and neg_toks.issubset(q_full_toks):
            contradictions.append(f"Statutory exclusion matched: '{neg_clean}'")
    # Participle exclusion lists in headings (e.g. 3920 "AND NOT REINFORCED, LAMINATED, SUPPORTED")
    for part_list in re.findall(
        r"\band\s+not\s+(?!exceeding\b|containing\b|elsewhere\b|more\b|less\b|including\b)([a-z]+ed(?:\s*,\s*[a-z]+ed)+)",
        cand_desc_low,
    ):
        for p_word in re.findall(r"\b[a-z]{4,}ed\b", part_list):
            p_stem = _stem(p_word)
            if (
                p_stem in q_full_toks
                and not re.search(rf"\b(?:un|non[-\s]+|not\s+){re.escape(p_word)}\b", query_full_low)
            ):
                contradictions.append(f"Statutory process exclusion matched: 'not {p_word}'")

    # 5. Evidence-based verdict & 5-way compatibility classification:
    # Combine master-derived corpus qualifier/material vocabularies with structural seeds
    hi = get_hierarchy_intelligence()
    dynamic_mat_cues = all_mat_cues | hi.corpus_material_tokens
    dynamic_qual_tokens = _LEAF_QUALIFIER_TOKENS | hi.corpus_qualifier_tokens

    head_noun_tokens = _tokenize_content(getattr(product_intent, "product_head_noun", "") or "") - dynamic_mat_cues - generic_stems
    alias_tokens = _tokenize_content(" ".join(getattr(product_intent, "alternative_names_and_aliases", []) or [])) - dynamic_mat_cues - generic_stems
    primary_id_tokens = head_noun_tokens | alias_tokens
    if not primary_id_tokens and article_core_tokens:
        ordered_core = [t for t in (_stem(w) for w in re.findall(r"\b[a-z0-9]{2,}\b", product_intent.finished_article.lower())) if t in article_core_tokens]
        if ordered_core:
            primary_id_tokens = {ordered_core[-1]}
    if any(t.endswith("ing") and len(t) > 5 for t in primary_id_tokens):
        cand_vocab = profile.article_tokens | profile.inherited_parent_articles | profile.leaf_article_tokens
        for t in list(primary_id_tokens):
            if t.endswith("ing") and len(t) > 5 and (t[:-3] + "e") in cand_vocab:
                primary_id_tokens.add(t[:-3] + "e")

    # Statutory explicit exclusion against primary article identity
    excluded_id_hits = sorted(primary_id_tokens & profile.explicit_exclusions)
    if excluded_id_hits and not (primary_id_tokens & profile.leaf_article_tokens):
        contradictions.append(
            f"Explicit statutory exclusion matched for primary article {excluded_id_hits}"
        )

    leaf_specific_tokens = {
        t for t in (profile.leaf_article_tokens - dynamic_mat_cues - dynamic_qual_tokens)
        if not t.isdigit()
    }
    leaf_introduced_tokens = leaf_specific_tokens - profile.inherited_parent_articles
    leaf_clauses_are_qualifiers = profile.is_qualifying_only_leaf or all(
        (
            not cl
            or cl.upper() in {"OTHER", "OTHERS"}
            or bool(_LEAF_QUALIFIER_PREFIX_RE.match(cl))
        )
        for cl in (profile.tariff_item_desc.strip(), profile.subheading_6digit_desc.strip())
    )
    object_clause_mismatch = False
    superordinate_stat_match = False
    secondary_with_feature = False
    if primary_id_tokens:
        # Guard against sibling-exclusive contradictory articles (preventing blind parent inheritance)
        if (primary_id_tokens & profile.contradictory_sibling_articles) and not (
            primary_id_tokens & (profile.leaf_article_tokens | profile.inherited_parent_articles)
        ):
            primary_article_matched = False
        elif leaf_introduced_tokens and not leaf_clauses_are_qualifiers and not (primary_id_tokens & leaf_specific_tokens) and not (article_core_tokens & leaf_introduced_tokens):
            primary_article_matched = False
        else:
            # Avoid treating nouns inside secondary "WITH <engine/motor/feature>" qualifier clauses
            # (e.g. Heading 8711 motorcycles "WITH RECIPROCATING PISTON ENGINE" or 8703 ", WITH BOTH...")
            # as standalone commodity identity.
            sub_desc_str = profile.subheading_6digit_desc or ""
            sub_with_only = bool(
                re.search(r"(?:^|,)\s*(?:with|fitted\s+with|equipped\s+with)\b", sub_desc_str, re.IGNORECASE)
            )
            hd_primary = _tokenize_content(
                re.split(r"\b(?:with|fitted\s+with|equipped\s+with)\b", profile.heading_4digit_desc or "", maxsplit=1, flags=re.IGNORECASE)[0]
            )
            sub_primary = (
                _tokenize_content(
                    re.split(r"(?:^|,)\s*(?:with|fitted\s+with|equipped\s+with)\b", sub_desc_str, maxsplit=1, flags=re.IGNORECASE)[0]
                )
                if sub_with_only
                else set()
            )
            effective_cand_art = (
                (hd_primary | sub_primary | _tokenize_content(profile.tariff_item_desc or ""))
                if (sub_with_only and hd_primary)
                else (profile.article_tokens | profile.inherited_parent_articles)
            )
            primary_article_matched = bool(primary_id_tokens & effective_cand_art)
            if (
                sub_with_only
                and hd_primary
                and not primary_article_matched
                and (primary_id_tokens & (profile.article_tokens | profile.inherited_parent_articles))
            ):
                secondary_with_feature = True
    else:
        primary_article_matched = bool(article_matches)

    # Guard 0: reject noun matches that exist only inside grammatical object / packaging / closure tails
    # (e.g., "MACHINERY FOR CLEANING BOTTLES", "COLOURS IN BOTTLES", "CAPSULES FOR BOTTLES")
    if (
        primary_id_tokens
        and not q_asks_parts
        and (primary_id_tokens & object_clause_only_tokens)
        and not (primary_id_tokens & statutory_subject_tokens)
        and not statutory_article_matches
    ):
        primary_article_matched = False
        object_clause_mismatch = True
        if not role_mismatch:
            role_mismatch = "article_vs_machinery_or_accessory_object"
    # Parts-role alignment: when Stage 1 identifies a part/component/accessory (`q_asks_parts` or head_noun=='part')
    # and the statutory item is explicitly a parts subheading/leaf (`c_is_parts_only`) for a matched machine/article,
    # parts-identity compatibility holds even though 'parts' is filtered from general content stopwords.
    if not primary_article_matched and q_asks_parts and article_matches and (
        c_is_parts_only
        or any("part" in m.lower() for m in article_matches)
        or bool(re.search(r"\bparts\s+thereof\b", profile.statutory_description or "", re.IGNORECASE))
    ):
        primary_article_matched = True
        secondary_with_feature = False

    # Finished-article vs raw/semi-finished metal form guard using article_form_vocabulary families
    _vocab_containers, _vocab_raw_metals = _load_vocab_article_families()
    _q_article_cat = getattr(product_intent, "article_category", "finished_article")

    # Guard: an elementary material conduit/shape/article (e.g. "copper pipe") without machinery/welding/torch cues
    # must not match specialized functional machinery/apparatus headings (e.g. 8468 soldering/welding "hand-held blow pipes")
    # when the heading itself does not match the query head noun and states no compatible statutory material.
    _hd4_machinery_re = re.compile(
        r"\b(?:machinery|machines?|apparatus|appliances?)\s+(?:for|of)\s+(?:soldering|brazing|welding|cutting|surface\s+tempering|cleaning|drying|spraying|mixing)\b",
        re.IGNORECASE,
    )
    _hd4_pos_toks = _tokenize_content(profile.heading_4digit_desc or "")
    _q_func_overlap = bool(
        re.findall(
            r"\b(?:solder(?:ing)?|braz(?:ing)?|weld(?:ing)?|blow(?:pipe)?|torch|cutting|temper(?:ing)?|gas[- ]operated|machinery|apparatus|cleaning|drying)\b",
            f"{product_intent.raw_description or ''} {product_intent.function_use or ''}",
            re.IGNORECASE,
        )
    )
    if (
        not role_mismatch
        and not q_asks_parts
        and profile.chapter_code in {"84", "85"}
        and bool(query_mat_fams)
        and not profile.statutory_material_families
        and not material_matches
        and not _q_func_overlap
        and _hd4_machinery_re.search(profile.heading_4digit_desc or "")
        and primary_id_tokens
        and not (primary_id_tokens & _hd4_pos_toks)
    ):
        primary_article_matched = False
        object_clause_mismatch = True
        role_mismatch = "article_vs_machinery_or_accessory_object"

    if (
        not role_mismatch
        and not q_asks_parts
        and _q_article_cat == "finished_article"
        and primary_id_tokens
        and not (primary_id_tokens & _vocab_raw_metals)
        and not (primary_id_tokens & statutory_subject_tokens)
        and (statutory_subject_tokens & _vocab_raw_metals)
        and not (statutory_subject_tokens & (_vocab_containers | _VESSEL_CONSUMER_NOUNS | {"household", "table", "kitchen", "tablewar", "kitchenwar", "vessel"}))
        and not _STATUTORY_HOUSEHOLD_SUPERORDINATE_RE.search(cand_role_text)
    ):
        primary_article_matched = False
        role_mismatch = "finished_article_vs_raw_form"

    # WCO superordinate compatibility: consumer vessel/household nouns map to statutory household/tableware/
    # drinking-glass/vacuum-vessel headings when specific leaf is not a distinct named product (e.g., pressure cookers)
    # and material/role do not contradict.
    _cand_subj_for_sup = extract_statutory_subject_text(cand_role_text)
    if (
        not primary_article_matched
        and not object_clause_mismatch
        and not role_mismatch
        and not contradictions
        and _q_article_cat == "finished_article"
        and bool(primary_id_tokens & (_VESSEL_CONSUMER_NOUNS | _vocab_containers))
        and not (leaf_introduced_tokens and not leaf_clauses_are_qualifiers and not (primary_id_tokens & leaf_specific_tokens))
        and bool(_STATUTORY_HOUSEHOLD_SUPERORDINATE_RE.search(_cand_subj_for_sup))
        and (bool(material_matches) or not query_mat_fams or not profile.statutory_material_families)
    ):
        sup_hit = _STATUTORY_HOUSEHOLD_SUPERORDINATE_RE.search(_cand_subj_for_sup)
        if sup_hit:
            superordinate_stat_match = True
            heading_compatible = True
            chapter_compatible = True
            sup_label = sup_hit.group(0).lower()
            if sup_label not in seen_art_stems:
                seen_art_stems.add(sup_label)
                article_matches.append(sup_label)

    head_is_broad = bool(head_noun_tokens) and head_noun_tokens.issubset(_BROAD_SUPERORDINATES)

    # 6. Generic statutory qualifier & 7-dimension alignment evaluation (shared head noun alone is insufficient)
    query_all_toks = _tokenize_content(
        f"{product_intent.raw_description or ''} {product_intent.finished_article or ''} "
        f"{query_mat_text} {product_intent.processing_form or ''} {product_intent.product_form or ''} "
        f"{product_intent.function_use or ''} {' '.join(product_intent.components_or_parts or [])} "
        f"{' '.join(product_intent.alternative_names_and_aliases or [])}"
    )
    query_subtype_mods = {
        _stem(w) for w in re.findall(r"\b[a-z0-9]{2,}\b", (product_intent.finished_article or "").lower())
        if w not in _STOPWORDS
    } - primary_id_tokens - dynamic_mat_cues - _DEMOGRAPHIC_TOKENS - {"new", "used", "type", "kind", "size", "made", "good", "goods"}
    unconfirmed_qualifiers, specialized_subtype_mismatch = _evaluate_statutory_qualifiers(
        product_intent=product_intent,
        profile=profile,
        primary_id_tokens=primary_id_tokens,
        dynamic_mat_cues=dynamic_mat_cues,
        query_all_toks=query_all_toks,
        query_subtype_mods=query_subtype_mods,
        statutory_all_tokens=statutory_all_tokens,
        leaf_clauses_are_qualifiers=leaf_clauses_are_qualifiers,
    )
    if unconfirmed_qualifiers:
        missing_attributes.append(f"statutory_qualifier ({', '.join(unconfirmed_qualifiers[:4])})")
    if specialized_subtype_mismatch:
        primary_article_matched = False

    shared_product_words = sorted(effective_article_core & statutory_all_tokens)
    modifier_only_match = bool(article_matches) and not primary_article_matched and not superordinate_stat_match
    is_residual_leaf_now = (profile.tariff_item_desc or "").strip().upper() in {"OTHER", "OTHERS"}
    sub6_empty_or_other = not (profile.subheading_6digit_desc or "").strip() or (profile.subheading_6digit_desc or "").strip().upper() in {"OTHER", "OTHERS"}
    residual_head_only_scope = bool(
        is_residual_leaf_now
        and (sub6_empty_or_other or (query_subtype_mods and bool(query_subtype_mods - statutory_all_tokens)))
    )
    if residual_head_only_scope:
        missing_attributes.append("specific_subheading_or_tariff_item")

    has_article_query = bool(article_core_tokens)
    has_cand_article_vocab = bool(profile.article_tokens or profile.article_keywords or profile.consumer_synonyms)
    material_only_no_article = bool(material_matches) and not article_matches and has_article_query and has_cand_article_vocab

    if contradictions:
        status = CONTRADICTED
        compatibility_level = "EXPLICIT_CONTRADICTION"
        ev_score = 0.0
    elif (
        article_matches
        and primary_article_matched
        and not matched_via_alias_only
        and not superordinate_stat_match
        and not generic_only_match
        and not role_mismatch
        and not specialized_subtype_mismatch
        and (material_matches or not query_mat_fams)
        and not missing_attributes
        and relation_value == "SAME_PRODUCT"
    ):
        status = SUPPORTED
        compatibility_level = "DIRECT_COMPATIBILITY"
        propulsion_bonus = 0.05 if ((q_spark and c_spark and not c_diesel) or (q_diesel and c_diesel and not c_spark)) else 0.0
        ev_score = min(1.0, 0.65 * cross_encoder_confidence + 0.25 + (0.10 if statutory_material_matches else 0.0) + propulsion_bonus)
    elif not object_clause_mismatch and not specialized_subtype_mismatch and role_mismatch not in ("finished_article_vs_raw_form", "article_vs_machinery_or_accessory_object") and (
        (article_matches and (primary_article_matched or head_is_broad or relation_value in ("SAME_PRODUCT", "INSUFFICIENT_INFORMATION")))
        or (material_matches and not material_only_no_article and (primary_article_matched or not has_article_query))
    ):
        status = POSSIBLY_SUPPORTED
        compatibility_level = "PARTIAL_COMPATIBILITY"
        ev_score = min(0.95, 0.60 * cross_encoder_confidence + (0.20 if primary_article_matched else 0.08) + (0.10 if statutory_material_matches else 0.0))
        if superordinate_stat_match:
            ev_score = min(ev_score, 0.72)
        if modifier_only_match and not head_is_broad:
            ev_score = max(0.0, ev_score - 0.10)
        if generic_only_match:
            ev_score = max(0.0, ev_score - 0.15)
        if unconfirmed_qualifiers:
            ev_score = max(0.0, ev_score - min(0.12, 0.04 * len(unconfirmed_qualifiers)))
        if role_mismatch == "complete_article_vs_parts":
            ev_score = max(0.0, ev_score - 0.25)
        elif role_mismatch:
            ev_score = max(0.0, ev_score - 0.15)
    elif modifier_only_match or material_only_no_article or object_clause_mismatch or specialized_subtype_mismatch or role_mismatch in ("finished_article_vs_raw_form", "article_vs_machinery_or_accessory_object"):
        status = INSUFFICIENT_EVIDENCE
        compatibility_level = "RELATED_DIFFERENT_ARTICLE"
        ev_score = max(0.0, 0.40 * cross_encoder_confidence)
    else:
        status = INSUFFICIENT_EVIDENCE
        compatibility_level = "INSUFFICIENT_EVIDENCE"
        ev_score = max(0.0, 0.50 * cross_encoder_confidence)

    # Explicit 7-dimension alignment summary for Stage 3 transparency
    if role_mismatch in ("complete_article_vs_parts", "parts_vs_complete_article"):
        identity_alignment = "PARTS_MISMATCH"
    elif q_asks_parts and primary_article_matched:
        identity_alignment = "PARTS_MATCH"
    elif specialized_subtype_mismatch or (modifier_only_match and shared_product_words):
        identity_alignment = "HEAD_NOUN_ONLY"
    elif superordinate_stat_match:
        identity_alignment = "SUPERORDINATE_MATCH"
    elif primary_article_matched and not unconfirmed_qualifiers:
        identity_alignment = "DIRECT_ARTICLE_AND_MODIFIER"
    elif primary_article_matched:
        identity_alignment = "ENUMERATED_OR_PARTIAL_MATCH"
    else:
        identity_alignment = "MISMATCH"

    if any("material" in c.lower() or "polymer" in c.lower() for c in contradictions):
        material_alignment = "CONTRADICTED"
    elif statutory_material_matches:
        material_alignment = "MATCHED"
    elif metadata_material_matches:
        material_alignment = "METADATA_ONLY"
    elif profile.statutory_material_families:
        material_alignment = "UNSTATED_IN_QUERY"
    else:
        material_alignment = "NOT_APPLICABLE"

    if any(k in c.lower() for c in contradictions for k in ("functional", "power-source", "propulsion", "light-source")):
        functional_alignment = "CONTRADICTED"
    elif unconfirmed_qualifiers:
        functional_alignment = "UNSTATED_IN_QUERY"
    elif profile.functional_tokens or c_electric or c_non_electric or c_solely_led or q_pm or q_spark or q_diesel:
        functional_alignment = "MATCHED"
    else:
        functional_alignment = "NOT_APPLICABLE"

    if any(k in c.lower() for c in contradictions for k in ("construction", "form", "process", "state", "attribute")):
        physical_characteristics_alignment = "CONTRADICTED"
    elif product_intent.processing_form or product_intent.product_form:
        physical_characteristics_alignment = "MATCHED"
    else:
        physical_characteristics_alignment = "NOT_APPLICABLE"

    if role_mismatch in ("household_storage_vs_conveyance_packing", "conveyance_packing_vs_household_storage"):
        intended_use_alignment = "CONTRADICTED"
    elif product_intent.function_use and profile.functional_tokens:
        intended_use_alignment = "MATCHED"
    elif profile.functional_tokens:
        intended_use_alignment = "UNSTATED_IN_QUERY"
    else:
        intended_use_alignment = "NOT_APPLICABLE"

    is_residual_leaf = (profile.tariff_item_desc or "").strip().upper() in {"OTHER", "OTHERS"}
    if contradictions:
        statutory_scope_alignment = "EXCLUDED_SCOPE"
    elif is_residual_leaf:
        statutory_scope_alignment = "RESIDUAL_SCOPE"
    elif status == SUPPORTED:
        statutory_scope_alignment = "DIRECT_SCOPE"
    else:
        statutory_scope_alignment = "CONDITIONAL_SCOPE"

    trace_parts = [
        f"compat={compatibility_level}",
        f"primary_head_match={primary_article_matched}",
        f"identity={identity_alignment}",
        f"article_match={article_matches[:3] or 'none'}",
        f"material_match={statutory_material_matches[:3] or material_matches[:3] or 'none'}",
        f"chapter_compat={chapter_compatible}",
        f"heading_compat={heading_compatible}",
    ]
    if specialized_subtype_mismatch:
        trace_parts.append("guard=shared_head_noun_subtype_mismatch")
    if modifier_only_match:
        trace_parts.append("guard=modifier_only_no_head_noun")
    if secondary_with_feature:
        trace_parts.append("guard=secondary_with_feature")
    if superordinate_stat_match:
        trace_parts.append("guard=superordinate_statutory_match")
    if material_only_no_article:
        trace_parts.append("guard=material_only_no_article")
    if generic_only_match:
        trace_parts.append("penalty=generic_superordinate_only")
    if unconfirmed_qualifiers:
        trace_parts.append(f"unconfirmed_qualifiers={unconfirmed_qualifiers[:4]}")
    if role_mismatch:
        trace_parts.append(f"role_mismatch={role_mismatch}")
    if missing_attributes:
        trace_parts.append(f"missing={missing_attributes}")
    if contradictions:
        trace_parts.append(f"contradictions={contradictions}")

    return CandidateEvidenceResult(
        status=status,
        compatibility_level=compatibility_level,
        primary_article_matched=primary_article_matched,
        article_matches=article_matches[:6],
        statutory_article_matches=statutory_article_matches[:6],
        material_matches=material_matches[:6],
        statutory_material_matches=statutory_material_matches[:6],
        chapter_compatible=chapter_compatible,
        heading_compatible=heading_compatible,
        role_mismatch=role_mismatch,
        contradictions=contradictions,
        missing_attributes=missing_attributes,
        evidence_score=ev_score,
        trace_summary="; ".join(trace_parts),
        hierarchy_intelligence={
            "is_qualifying_only_leaf": profile.is_qualifying_only_leaf,
            "qualifying_reason": profile.qualifying_reason,
            "inherited_parent_articles": sorted(profile.inherited_parent_articles)[:10],
            "sibling_shared_tokens": sorted(profile.sibling_shared_tokens)[:10],
            "sibling_distinguishing_tokens": sorted(profile.sibling_distinguishing_tokens)[:10],
            "explicit_exclusions": sorted(profile.explicit_exclusions)[:8],
            "contradictory_sibling_articles": sorted(profile.contradictory_sibling_articles)[:8],
        },
        shared_product_words=shared_product_words[:8],
        identity_alignment=identity_alignment,
        intended_use_alignment=intended_use_alignment,
        physical_characteristics_alignment=physical_characteristics_alignment,
        material_alignment=material_alignment,
        functional_alignment=functional_alignment,
        statutory_scope_alignment=statutory_scope_alignment,
        unconfirmed_statutory_qualifiers=unconfirmed_qualifiers[:8],
    )


def consolidate_duplicate_records(candidates: Sequence[Any]) -> List[Any]:
    """
    Consolidates duplicate records sharing the same `hsn_code` without merging
    distinct 8-digit tariff items.
    """
    seen_hsn: Dict[str, Any] = {}
    ordered: List[Any] = []
    for item in candidates:
        hsn = str(getattr(getattr(item, "candidate", item), "hsn_code", "") or "").strip()
        if not hsn:
            continue
        if hsn not in seen_hsn:
            seen_hsn[hsn] = item
            ordered.append(item)
    return ordered

