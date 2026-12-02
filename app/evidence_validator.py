from abc import ABC, abstractmethod
import re

# Strict quantitative / domain-specific metrics (hard per-chunk constraints unless
# paired with a separate topical activity in a multi-document query without equipment IDs).
STRICT_METRIC_FAMILIES: dict[str, set[str]] = {
    "cost": {
        "cost", "costs", "expense", "expenses", "spend", "spending",
        "expenditure", "charge", "charges", "bill", "billing", "fee", "fees",
        "price", "pricing", "payment", "tariff", "tariffs",
        "electricity rate", "energy rate", "power rate", "utility rate",
        "tariff rate", "rate per kwh", "usd", "aed", "$",
    },
    "consumption": {
        "consumption", "consume", "consumed", "consumer", "consuming",
        "usage", "used", "demand", "peak load", "kwh", "mwh", "energy use",
    },
    "capacity": {
        "capacity", "rated", "rating", "output", "size", "kw", "mw", "kwp",
        "peak power",
    },
    "share": {
        "share", "percentage", "percent", "%", "proportion", "portion",
        "breakdown", "ratio", "fraction",
    },
    "solar": {
        "solar", "photovoltaic", "pv",
    },
}

ENERGY_DOMAIN_QUALIFIER_PATTERNS: tuple[str, ...] = (
    r"\benergy\b",
    r"\belectricity\b",
    r"\belectric\b",
    r"\bpower\b",
    r"\butility\b",
    r"\btariff\b",
    r"\btariffs\b",
    r"\bkwh\b",
    r"\bmwh\b",
    r"\bfuel\b",
    r"\bgas\b",
)

# Broad topical activity families (not quantitative metrics).
TOPICAL_ACTIVITY_FAMILIES: dict[str, set[str]] = {
    "maintenance": {
        "serviced", "service", "servicing", "maintenance", "inspected",
        "inspection", "repaired", "repair", "replacement", "replaced",
        "overhaul", "tuned",
    },
    "metering": {
        "meter", "meters", "metering", "metering issue", "metering issues",
        "irregular reading", "irregular readings", "ct clamp",
    },
}

CONFIRMED_FAULT_TERMS: frozenset[str] = frozenset(
    {
        "fault", "faulty", "faults", "defect", "defective", "malfunction",
        "failed", "failure", "broken", "replaced",
    }
)

# Building zones/subsystems scoped when explicitly named in multi-part questions
EXPLICIT_ZONE_SCOPES: tuple[tuple[str, str, str], ...] = (
    ("server_room", "Zone (Server Room)", r"\bserver\s+room\b"),
)

# Distinct building systems or unrelated domains that must never be pulled into
# an adjacent sentence for a specific equipment item unless already present in the equipment sentence.
DISTINCT_SYSTEM_DOMAIN_MARKERS: frozenset[str] = frozenset(
    {
        "hvac", "lighting", "plug loads", "plug load", "server room",
        "solar", "photovoltaic", "pv", "generator", "cafeteria",
        "catering", "parking", "elevator", "office", "furniture",
        "visitor", "roof", "substation",
    }
)

QUARTER_EQUIVALENTS: dict[str, tuple[str, ...]] = {
    "q1": (r"\bq1\b", r"\bfirst quarter\b", r"\b1st quarter\b"),
    "q2": (r"\bq2\b", r"\bsecond quarter\b", r"\b2nd quarter\b"),
    "q3": (r"\bq3\b", r"\bthird quarter\b", r"\b3rd quarter\b"),
    "q4": (r"\bq4\b", r"\bfourth quarter\b", r"\b4th quarter\b"),
}

MONTH_ALIASES: dict[str, tuple[str, ...]] = {
    "january": ("january", "jan"),
    "february": ("february", "feb"),
    "march": ("march", "mar"),
    "april": ("april", "apr"),
    "may": ("may",),
    "june": ("june", "jun"),
    "july": ("july", "jul"),
    "august": ("august", "aug"),
    "september": ("september", "sep", "sept"),
    "october": ("october", "oct"),
    "november": ("november", "nov"),
    "december": ("december", "dec"),
}

EQUIPMENT_STOP_WORDS = frozenset(
    {
        "in", "on", "at", "for", "of", "to", "by", "from", "with", "during",
        "year", "quarter", "month", "page", "table", "figure", "section",
        "step", "rank", "top", "last", "next", "past", "after", "before",
        "phase", "part", "tier", "option", "level", "floor", "floors",
        "item", "row", "col", "column", "line", "clause", "test", "case",
        "version", "ver",
    }
)

# Legitimate unhyphenated equipment nouns so ordinary words like "replaced 22",
# "top 3", "floors 3", or "serviced 15" are never treated as equipment IDs.
KNOWN_EQUIPMENT_NOUNS = frozenset(
    {
        "chiller", "pump", "boiler", "unit", "ahu", "fcu", "vfd", "rtu",
        "vav", "ups", "meter", "mtr", "panel", "generator", "compressor",
        "fan", "motor", "inverter", "transformer", "turbine", "valve",
        "sensor", "heater", "condenser", "evaporator", "blower", "tower",
        "breaker", "switchgear", "substation", "tank", "equipment",
        "machine", "device", "hvac", "crac", "crah",
    }
)

# Equipment abbreviations formatted consistently in uppercase (e.g. AHU-4, MTR-SRV-01).
UPPERCASE_EQUIPMENT_NOUNS = frozenset(
    {"ahu", "fcu", "vfd", "rtu", "vav", "ups", "mtr", "hvac", "crac", "crah"}
)

SINGULAR_TO_PLURAL_EQUIPMENT: dict[str, str] = {
    noun: f"{noun}s"
    for noun in KNOWN_EQUIPMENT_NOUNS
    if noun not in ("ups", "hvac", "crac", "crah", "equipment", "switchgear")
}
PLURAL_TO_SINGULAR_EQUIPMENT: dict[str, str] = {
    plural: singular for singular, plural in SINGULAR_TO_PLURAL_EQUIPMENT.items()
}

ALL_MONTH_TOKENS = frozenset(
    alias for aliases in MONTH_ALIASES.values() for alias in aliases
)

# Matches candidate equipment IDs such as "Chiller 2", "Chiller 2A", "Unit B",
# "Pump 1", "Boiler 2", "AHU-4", "AHU 4", and "MTR-SRV-01".
ANY_EQUIPMENT_REGEX = re.compile(
    r"\b([a-zA-Z]{2,}(?:-[a-zA-Z0-9]+)*)([\s#-]+)(\d+[a-zA-Z]?|[a-zA-Z])\b"
)
# Matches conjunctive follow-up IDs in plural mentions such as "Chillers 1 and 2" or "Units B and C".
CONJ_EQUIPMENT_CONTINUATION_REGEX = re.compile(
    r"\s*(?:,|and|&|,?\s+and)\s*(\d+[a-zA-Z]?|[a-zA-Z])\b",
    re.IGNORECASE,
)


def _normalize_equipment_noun(prefix_lower: str) -> tuple[str, bool]:
    """Return (canonical_singular_noun, is_plural) for an equipment prefix."""
    if prefix_lower in PLURAL_TO_SINGULAR_EQUIPMENT:
        return PLURAL_TO_SINGULAR_EQUIPMENT[prefix_lower], True
    return prefix_lower, False


def _is_valid_equipment_token(prefix: str, sep: str, raw_ident: str) -> bool:
    """Return True only when a match represents a real equipment identifier."""
    prefix_lower = (prefix or "").lower()
    ident_lower = (raw_ident or "").lower()
    singular, _is_plural = _normalize_equipment_noun(prefix_lower)
    base_word = singular.split("-")[0]

    if (
        base_word in EQUIPMENT_STOP_WORDS
        or prefix_lower in EQUIPMENT_STOP_WORDS
        or base_word in ALL_MONTH_TOKENS
    ):
        return False
    if re.fullmatch(r"q[1-4]", singular):
        return False
    if "-" not in singular and len(ident_lower) == 4 and ident_lower.startswith(("19", "20")):
        return False

    is_single_letter = len(raw_ident) == 1 and raw_ident.isalpha()
    if is_single_letter:
        # Restrict single-letter IDs (e.g., Unit B) strictly to recognized equipment nouns
        # so hyphenated phrases like "Part-B" or "Test-A" are never misclassified.
        if singular not in KNOWN_EQUIPMENT_NOUNS:
            return False
        # Avoid English article/pronoun/possessive false positives when unhyphenated lowercase.
        if "-" not in sep and raw_ident.islower() and ident_lower in {"a", "i", "s"}:
            return False
        return True

    # Hyphenated numeric/alphanumeric codes (e.g., AHU-4, MTR-SRV-01) are valid identifiers.
    if "-" in singular or "-" in sep:
        return True

    # Unhyphenated phrases must use a recognized equipment noun (e.g., Chiller 2, Chiller 2A).
    return singular in KNOWN_EQUIPMENT_NOUNS


def _build_equipment_entity(singular: str, ident_lower: str, has_hyphen: bool) -> dict:
    """Build normalized key, display label, and safe matching patterns for an equipment ID."""
    norm_key = f"{singular}-{ident_lower}"
    base_word = singular.split("-")[0]
    plural = SINGULAR_TO_PLURAL_EQUIPMENT.get(singular)

    if (
        singular in UPPERCASE_EQUIPMENT_NOUNS
        or base_word in UPPERCASE_EQUIPMENT_NOUNS
        or "-" in singular
    ):
        label = f"{singular.upper()}-{ident_lower.upper()}"
    else:
        label = f"{singular.capitalize()} {ident_lower.upper()}"

    noun_pat = (
        rf"(?:{re.escape(singular)}|{re.escape(plural)})"
        if plural
        else re.escape(singular)
    )
    end_guard = r"(?![a-z0-9]|-[a-z]\b)"
    patterns = [rf"\b{noun_pat}[\s#-]*{re.escape(ident_lower)}{end_guard}"]
    if plural:
        patterns.append(
            rf"\b{re.escape(plural)}[\s#-]+(?:(?:\d+[a-z]?|[a-z])\s*(?:,|and|&)\s*)+{re.escape(ident_lower)}{end_guard}"
        )

    return {"key": norm_key, "label": label, "pattern": patterns[0], "patterns": patterns}


def _iter_equipment_spans(text: str) -> list[dict]:
    """Scan text for individual and plural-conjunctive equipment spans with exact offsets."""
    spans: list[dict] = []
    source = text or ""
    group_id = 0

    for match in ANY_EQUIPMENT_REGEX.finditer(source):
        raw_prefix, sep, raw_ident = match.groups()
        if not _is_valid_equipment_token(raw_prefix, sep, raw_ident):
            continue

        prefix_lower = raw_prefix.lower()
        singular, is_plural = _normalize_equipment_noun(prefix_lower)
        has_hyphen = "-" in singular or "-" in sep
        first_entity = _build_equipment_entity(singular, raw_ident.lower(), has_hyphen)
        spans.append(
            {
                "start": match.start(),
                "end": match.end(),
                "group_id": group_id,
                **first_entity,
            }
        )

        # Expand plural conjunctive lists immediately following the first ID,
        # e.g., "Chillers 1 and 2" or "Units B and C".
        if is_plural:
            pos = match.end()
            while True:
                cont_match = CONJ_EQUIPMENT_CONTINUATION_REGEX.match(source, pos)
                if not cont_match:
                    break
                next_raw_ident = cont_match.group(1)
                if not _is_valid_equipment_token(raw_prefix, " ", next_raw_ident):
                    break
                next_entity = _build_equipment_entity(
                    singular, next_raw_ident.lower(), has_hyphen
                )
                spans.append(
                    {
                        "start": cont_match.start(1),
                        "end": cont_match.end(1),
                        "group_id": group_id,
                        **next_entity,
                    }
                )
                pos = cont_match.end()

        group_id += 1

    return spans


PROTECTED_ABBREVIATIONS = frozenset(
    {
        "eg", "ie", "etc", "vs", "approx", "fig", "no", "vol", "dept",
        "inc", "ltd", "corp", "co", "est", "avg", "max", "min", "ref",
        "rev", "sec", "pp", "dr", "mr", "ms", "mrs", "jan", "feb", "mar",
        "apr", "aug", "sep", "sept", "oct", "nov", "dec", "sq", "hrs",
    }
)


def split_sentences_safely(text: str) -> list[str]:
    """Split flattened or multi-line prose into sentences without breaking decimals, dates, or abbreviations."""
    clean = (text or "").strip()
    if not clean:
        return []

    sentences: list[str] = []
    for raw_line in clean.splitlines():
        line = " ".join(raw_line.split())
        if not line:
            continue

        start = 0
        for match in re.finditer(r"[.!?]+(?=\s|$)", line):
            punct = match.group(0)
            end_idx = match.end()
            before = line[:match.start()]
            segment_so_far = line[start:match.start()].strip()

            if punct == ".":
                if match.start() > 0 and line[match.start() - 1].isdigit():
                    if len(segment_so_far) <= 3 and segment_so_far.isdigit():
                        continue
                if re.search(r"(?:^|[\s(])[A-Za-z](?:\.[A-Za-z])*$", before):
                    continue
                word_match = re.search(r"([A-Za-z]+)$", before)
                if word_match and word_match.group(1).lower() in PROTECTED_ABBREVIATIONS:
                    continue

            piece = line[start:end_idx].strip()
            if piece:
                sentences.append(piece)
            start = end_idx

        tail = line[start:].strip()
        if tail:
            sentences.append(tail)

    return sentences


def _extract_equipment_entities(text: str) -> list[dict]:
    """Extract normalized equipment identifiers such as 'Chiller 2', 'Chiller 2A', 'Unit B', 'AHU-4'."""
    entities: list[dict] = []
    seen: set[str] = set()

    for span in _iter_equipment_spans(text):
        norm_key = span["key"]
        if norm_key in seen:
            continue
        seen.add(norm_key)
        entities.append(
            {
                "key": norm_key,
                "label": span["label"],
                "pattern": span["pattern"],
                "patterns": span["patterns"],
            }
        )

    return entities


def _extract_required_constraints(question: str) -> list[dict]:
    """Extract hard constraints (quarters, years, dates, equipment IDs, metric families)."""
    q_lower = (question or "").lower()
    constraints: list[dict] = []
    seen: set[str] = set()

    def _add(key: str, label: str, patterns: list[str], kind: str) -> None:
        if key not in seen:
            seen.add(key)
            constraints.append(
                {"key": key, "label": label, "patterns": patterns, "kind": kind}
            )

    # 1. Quarters (Q1..Q4 or "fourth quarter" / "4th quarter")
    for quarter, patterns in QUARTER_EQUIVALENTS.items():
        if any(re.search(pat, q_lower) for pat in patterns):
            _add(
                f"quarter:{quarter}",
                f"Quarter {quarter.upper()}",
                list(patterns),
                "quarter",
            )

    # 2. Explicit numeric dates (e.g., 2026-08-15, 08/15/2026)
    for date_str in re.findall(r"\b\d{1,4}[-/]\d{1,2}(?:[-/]\d{1,4})?\b", q_lower):
        _add(
            f"date:{date_str}",
            f"Date {date_str}",
            [rf"(?<!\d){re.escape(date_str)}(?!\d)"],
            "date",
        )

    # 3. Years (e.g., 2026)
    for year in re.findall(r"\b(?:19|20)\d{2}\b", q_lower):
        _add(f"year:{year}", f"Year {year}", [rf"\b{re.escape(year)}\b"], "year")

    # 4. Month names / abbreviations
    for canonical, aliases in MONTH_ALIASES.items():
        if any(re.search(rf"\b{alias}\b", q_lower) for alias in aliases):
            _add(
                f"month:{canonical}",
                f"Month {canonical.capitalize()}",
                [rf"\b{alias}\b" for alias in aliases],
                "month",
            )

    # 5. Specific equipment identifiers (e.g., "Chiller 2", "Chiller 2A", "Unit B", "AHU-4")
    for equip in _extract_equipment_entities(question or ""):
        _add(
            f"equip:{equip['key']}",
            f"Equipment {equip['label']}",
            list(equip["patterns"]),
            "equipment",
        )

    # 6. Strict quantitative metric families (hard constraints)
    for family_name, terms in STRICT_METRIC_FAMILIES.items():
        matched_in_question = False
        for term in terms:
            if term in ("$", "%"):
                if term in q_lower:
                    matched_in_question = True
                    break
            elif re.search(rf"\b{re.escape(term)}\b", q_lower):
                matched_in_question = True
                break

        if matched_in_question:
            patterns = [
                re.escape(term) if term in ("$", "%") else rf"\b{re.escape(term)}\b"
                for term in terms
            ]
            _add(
                f"metric:{family_name}",
                f"Metric ({family_name})",
                patterns,
                "metric",
            )

    # 7. Broad topical activity families (e.g., maintenance/servicing/repair)
    for family_name, terms in TOPICAL_ACTIVITY_FAMILIES.items():
        if any(re.search(rf"\b{re.escape(term)}\b", q_lower) for term in terms):
            patterns = [rf"\b{re.escape(term)}\b" for term in terms]
            _add(
                f"topic:{family_name}",
                f"Topic ({family_name})",
                patterns,
                "topic",
            )

    # 8. Energy-domain qualifier when a cost question explicitly scopes to energy/electricity/tariff
    #    so unrelated costs (e.g. office catering or maintenance fees) cannot satisfy an energy-cost query.
    has_cost_metric = any(c["key"] == "metric:cost" for c in constraints)
    if has_cost_metric and any(
        re.search(pat, q_lower) for pat in ENERGY_DOMAIN_QUALIFIER_PATTERNS
    ):
        _add(
            "domain:energy_cost_context",
            "Energy-domain context",
            list(ENERGY_DOMAIN_QUALIFIER_PATTERNS),
            "metric",
        )

    # 9. Confirmed-fault safeguard: asking about a "fault"/"defect"/"malfunction" must not
    #    be satisfied merely by symptom-only text like "irregular readings".
    if re.search(
        r"\b(?:fault|faulty|faults|defect|defective|malfunction|failed|failure|broken)\b",
        q_lower,
    ):
        _add(
            "detail:confirmed_fault",
            "Confirmed fault/defect",
            [rf"\b{re.escape(term)}\b" for term in sorted(CONFIRMED_FAULT_TERMS)],
            "fault",
        )

    # 10. Explicit zone scope (e.g. "Server Room") so unrelated areas/meters cannot mix
    for scope_key, scope_label, scope_pat in EXPLICIT_ZONE_SCOPES:
        if re.search(scope_pat, q_lower):
            _add(f"scope:{scope_key}", scope_label, [scope_pat], "scope")

    return constraints


def constraint_matches_text(constraint: dict, text_lower: str) -> bool:
    """Return True if a constraint (or unified retrieval signal) matches lowercase text."""
    patterns = constraint.get("patterns") or (
        [constraint["pattern"]] if constraint.get("pattern") else []
    )
    return any(re.search(pat, text_lower) for pat in patterns)


def extract_question_constraints(question: str) -> list[dict]:
    """Public authoritative extractor for question constraints and retrieval signals."""
    return _extract_required_constraints(question)


def _chunk_satisfies_constraints(text_lower: str, constraints: list[dict]) -> bool:
    """Return True if a single chunk's text satisfies every constraint in the list."""
    return all(constraint_matches_text(constraint, text_lower) for constraint in constraints)


def _missing_constraints_for_chunk(text_lower: str, constraints: list[dict]) -> list[str]:
    """Return labels of constraints missing from a single chunk's text."""
    return [
        constraint["label"]
        for constraint in constraints
        if not constraint_matches_text(constraint, text_lower)
    ]


def _slice_around_entity_in_flat_sentence(
    sentence: str,
    entity_patterns: list[str],
) -> list[str]:
    """Isolate target entity spans inside a flattened table/prose sentence.

    When PyMuPDF tables are flattened onto one line without periods, prevents
    a prior competing equipment row (e.g. '15 Mar 2026 Chiller 1 Annual service')
    from leaking into 'Chiller 2's local context, while keeping plural-conjunctive
    subjects (e.g. 'Chillers 1 and 2') together with their shared predicate.
    """
    raw_spans = _iter_equipment_spans(sentence)
    if not raw_spans:
        return [sentence]

    # Group conjunctive spans (e.g. "Chillers 1 and 2") so shared predicates stay attached
    grouped: list[dict] = []
    for sp in raw_spans:
        is_target = any(
            re.search(pat, sp["label"].lower()) or re.search(pat, sp["key"].replace("-", " "))
            for pat in entity_patterns
        )
        if grouped and grouped[-1]["group_id"] == sp["group_id"]:
            grouped[-1]["end"] = sp["end"]
            grouped[-1]["has_target"] = grouped[-1]["has_target"] or is_target
            grouped[-1]["has_other"] = grouped[-1]["has_other"] or (not is_target)
        else:
            grouped.append(
                {
                    "group_id": sp["group_id"],
                    "start": sp["start"],
                    "end": sp["end"],
                    "has_target": is_target,
                    "has_other": not is_target,
                }
            )

    # If no competing equipment group exists in this sentence, the whole sentence is safe
    if not any((not grp["has_target"]) and grp["has_other"] for grp in grouped):
        return [sentence]

    month_union = "|".join(
        alias for aliases in MONTH_ALIASES.values() for alias in aliases
    )
    leading_date_re = re.compile(
        rf"(?:^|\s)(\d{{1,2}}\s+(?:{month_union})(?:\s+\d{{4}})?|\d{{1,4}}[-/]\d{{1,2}}[-/]\d{{1,4}})\s*$",
        re.IGNORECASE,
    )
    trailing_date_re = re.compile(
        rf"\s+(?:\d{{1,2}}\s+(?:{month_union})(?:\s+\d{{4}})?|\d{{1,4}}[-/]\d{{1,2}}[-/]\d{{1,4}})\s*$",
        re.IGNORECASE,
    )

    isolated: list[str] = []
    for idx, grp in enumerate(grouped):
        if not grp["has_target"]:
            continue

        prev_end = grouped[idx - 1]["end"] if idx > 0 else 0
        next_start = grouped[idx + 1]["start"] if idx + 1 < len(grouped) else len(sentence)

        # Look left only up to prev_end; if a competing equipment preceded us, keep
        # only an immediately preceding date cell (e.g. '22 Aug 2026'), not its work text.
        prefix_segment = sentence[prev_end:grp["start"]]
        if idx > 0:
            date_match = leading_date_re.search(prefix_segment)
            left_text = date_match.group(1) + " " if date_match else ""
        else:
            left_text = prefix_segment

        # Look right up to next_start, stripping any trailing date belonging to the next row
        right_text = sentence[grp["start"]:next_start]
        if idx + 1 < len(grouped):
            right_text = trailing_date_re.sub("", right_text)

        snippet = (left_text + right_text).strip()
        if snippet:
            isolated.append(snippet)

    return isolated


def _is_safe_equipment_continuation(prev_sent: str, next_sent: str) -> bool:
    """Return True only when `next_sent` clearly continues the equipment context in `prev_sent`."""
    prev_clean = (prev_sent or "").strip()
    next_clean = (next_sent or "").strip()
    if not prev_clean or not next_clean:
        return False

    prev_lower = prev_clean.lower()
    next_lower = next_clean.lower()

    # Never merge a following sentence that introduces any equipment entity or new section/list item
    if _extract_equipment_entities(next_clean):
        return False
    if re.match(r"^(?:\d+\.|[a-z]\)|note:|recommendation|section)\b", next_lower):
        return False

    # Never merge if the following sentence introduces a different system or unrelated facility domain
    for marker in DISTINCT_SYSTEM_DOMAIN_MARKERS:
        pat = rf"\b{re.escape(marker)}\b"
        if re.search(pat, next_lower) and not re.search(pat, prev_lower):
            return False

    # Never merge across competing quarters or conflicting years
    prev_quarters = {sp["quarter"] for sp in _iter_quarter_spans(prev_clean)}
    next_quarters = {sp["quarter"] for sp in _iter_quarter_spans(next_clean)}
    if prev_quarters and (next_quarters - prev_quarters):
        return False
    prev_years = set(re.findall(r"\b(?:19|20)\d{2}\b", prev_lower))
    next_years = set(re.findall(r"\b(?:19|20)\d{2}\b", next_lower))
    if prev_years and next_years and (next_years - prev_years):
        return False

    # Require an explicit anaphoric or outcome/measurement continuation link
    has_anaphoric_start = bool(
        re.match(
            r"^(?:the|it|its|this|that|these|such|estimated|total|wasted|associated|resulting)\b",
            next_lower,
        )
    )
    has_link_cue = bool(
        re.search(
            r"\b(?:it|its|this|that|these|the unit|the chiller|the pump|the boiler|"
            r"the equipment|wasted|cause|kwh|mwh|kw|aed|usd)\b",
            next_lower,
        )
    )
    return has_anaphoric_start and has_link_cue


def extract_entity_local_contexts(text: str, entity_patterns: list[str]) -> list[str]:
    """Extract local line/sentence windows where a target entity appears.

    Handles both prose sentences and table rows (multiline or flattened),
    supports conservative multi-sentence continuation when the following sentence
    clearly refers to the same equipment without competing entities or unrelated
    domains, and avoids bleeding into adjacent rows belonging to other equipment.
    """
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    contexts: list[str] = []

    def _has_competing_equipment(line_text: str) -> bool:
        for equip in _extract_equipment_entities(line_text):
            if not any(
                re.search(pat, equip["label"].lower())
                or re.search(pat, equip["key"].replace("-", " "))
                for pat in entity_patterns
            ):
                return True
        return False

    def _target_owns_sentence_end(sent_text: str) -> bool:
        spans = _iter_equipment_spans(sent_text)
        if not spans:
            return False
        last_group = spans[-1]["group_id"]
        return any(
            sp["group_id"] == last_group
            and any(
                re.search(pat, sp["label"].lower())
                or re.search(pat, sp["key"].replace("-", " "))
                for pat in entity_patterns
            )
            for sp in spans
        )

    for idx, line in enumerate(lines):
        line_lower = line.lower()
        if not any(re.search(pat, line_lower) for pat in entity_patterns):
            continue

        # Split prose/flattened chunks on safe sentence boundaries and isolate competing rows
        sentences = split_sentences_safely(line)
        if len(sentences) > 1 or _has_competing_equipment(line):
            for s_idx, s in enumerate(sentences):
                if not any(re.search(pat, s.lower()) for pat in entity_patterns):
                    continue
                sliced = _slice_around_entity_in_flat_sentence(s, entity_patterns)
                if (
                    sliced
                    and s_idx + 1 < len(sentences)
                    and _target_owns_sentence_end(s)
                    and _is_safe_equipment_continuation(s, sentences[s_idx + 1])
                ):
                    sliced[-1] = f"{sliced[-1]} {sentences[s_idx + 1]}"
                contexts.extend(sliced)
            continue

        # Single-entity line (e.g. multiline PyMuPDF table cell): check neighbor lines
        window_parts = []
        if idx > 0:
            prev_line = lines[idx - 1]
            prev_prev_has_other = idx > 1 and _has_competing_equipment(lines[idx - 2])
            if not _has_competing_equipment(prev_line) and not prev_prev_has_other:
                window_parts.append(prev_line)

        window_parts.append(line)

        if idx + 1 < len(lines):
            next_line = lines[idx + 1]
            if not _has_competing_equipment(next_line):
                window_parts.append(next_line)

        contexts.append(" ".join(window_parts))

    return contexts


def _iter_quarter_spans(text: str) -> list[dict]:
    """Scan text for canonical quarter spans (Q1..Q4 / 'third quarter' / '3rd quarter')."""
    text_lower = (text or "").lower()
    raw_matches: list[tuple[int, int, str]] = []

    for q_key, patterns in QUARTER_EQUIVALENTS.items():
        for pat in patterns:
            for match in re.finditer(pat, text_lower):
                raw_matches.append((match.start(), match.end(), q_key))

    raw_matches.sort(key=lambda item: (item[0], -(item[1] - item[0])))

    # Deduplicate overlapping matches and group immediate conjunctions like "Q3 and Q4"
    spans: list[dict] = []
    last_end = -1
    group_id = -1
    for start, end, q_key in raw_matches:
        if start < last_end:
            continue
        if not spans:
            group_id = 0
        else:
            gap = text_lower[last_end:start]
            if re.fullmatch(r"\s*(?:,|and|&|/|,?\s+and)\s*", gap):
                pass  # Same conjunctive group (e.g., "Q3 and Q4")
            else:
                group_id += 1
        spans.append({"start": start, "end": end, "quarter": q_key, "group_id": group_id})
        last_end = end

    return spans


def _has_competing_quarters(text: str, expected_q_keys: set[str]) -> bool:
    """Return True if text mentions any quarter outside `expected_q_keys`."""
    if not expected_q_keys:
        return False
    return any(span["quarter"] not in expected_q_keys for span in _iter_quarter_spans(text))


def _slice_around_quarter_in_flat_sentence(
    sentence: str,
    expected_q_keys: set[str],
) -> list[str]:
    """Isolate target-quarter clauses inside a sentence containing competing quarters."""
    raw_spans = _iter_quarter_spans(sentence)
    if not raw_spans:
        return []

    grouped: list[dict] = []
    for sp in raw_spans:
        is_target = sp["quarter"] in expected_q_keys
        if grouped and grouped[-1]["group_id"] == sp["group_id"]:
            grouped[-1]["end"] = sp["end"]
            grouped[-1]["has_target"] = grouped[-1]["has_target"] or is_target
            grouped[-1]["has_other"] = grouped[-1]["has_other"] or (not is_target)
        else:
            grouped.append(
                {
                    "group_id": sp["group_id"],
                    "start": sp["start"],
                    "end": sp["end"],
                    "has_target": is_target,
                    "has_other": not is_target,
                }
            )

    if not any(grp["has_target"] for grp in grouped):
        return []
    if not any((not grp["has_target"]) and grp["has_other"] for grp in grouped):
        return [sentence]

    clause_split_re = re.compile(
        r"(?:;\s*|,\s*(?:while|whereas|but|and)\s+|,\s*|\s+(?:while|whereas|but|and)\s+)",
        re.IGNORECASE,
    )

    isolated: list[str] = []
    for idx, grp in enumerate(grouped):
        if not grp["has_target"]:
            continue

        prev_end = grouped[idx - 1]["end"] if idx > 0 else 0
        next_start = grouped[idx + 1]["start"] if idx + 1 < len(grouped) else len(sentence)

        prefix_segment = sentence[prev_end:grp["start"]]
        if idx > 0:
            splits = list(clause_split_re.finditer(prefix_segment))
            if splits:
                left_text = prefix_segment[splits[-1].end():]
            else:
                left_text = ""
        else:
            left_text = prefix_segment

        right_segment = sentence[grp["end"]:next_start]
        if idx + 1 < len(grouped):
            splits = list(clause_split_re.finditer(right_segment))
            if splits:
                right_tail = right_segment[:splits[-1].start()]
            else:
                right_tail = right_segment
        else:
            right_tail = right_segment

        snippet = (left_text + sentence[grp["start"]:grp["end"]] + right_tail).strip()
        if snippet:
            isolated.append(snippet)

    return isolated


def extract_quarter_local_contexts(text: str, expected_q_keys: set[str]) -> list[str]:
    """Extract local sentence/line contexts tied to `expected_q_keys` while isolating competing quarters."""
    if not expected_q_keys:
        return []

    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    contexts: list[str] = []

    def _line_quarters(line_text: str) -> set[str]:
        return {sp["quarter"] for sp in _iter_quarter_spans(line_text)}

    for idx, line in enumerate(lines):
        line_quarters = _line_quarters(line)
        if not (line_quarters & expected_q_keys):
            continue

        competing_in_line = bool(line_quarters - expected_q_keys)
        sentences = split_sentences_safely(line)
        if len(sentences) > 1 or competing_in_line:
            for sent in sentences:
                sent_quarters = _line_quarters(sent)
                if not (sent_quarters & expected_q_keys):
                    continue
                if sent_quarters - expected_q_keys:
                    contexts.extend(_slice_around_quarter_in_flat_sentence(sent, expected_q_keys))
                else:
                    contexts.append(sent)
            continue

        # Single-quarter line: safely attach immediately adjacent non-quarter lines
        window_parts = []
        if idx > 0:
            prev_quarters = _line_quarters(lines[idx - 1])
            prev_prev_competing = idx > 1 and bool(_line_quarters(lines[idx - 2]) - expected_q_keys)
            if not (prev_quarters - expected_q_keys) and not prev_prev_competing:
                window_parts.append(lines[idx - 1])

        window_parts.append(line)

        if idx + 1 < len(lines):
            next_quarters = _line_quarters(lines[idx + 1])
            if not (next_quarters - expected_q_keys):
                window_parts.append(lines[idx + 1])

        contexts.append(" ".join(window_parts))

    return contexts


def _extract_dates_and_numbers(text: str) -> list[str]:
    """Extract specific dates, years, and numeric values from generated answer text."""
    text_lower = (text or "").lower()
    tokens: list[str] = []

    # Dates like "22 August 2026" or "22 Aug 2026"
    month_union = "|".join(
        alias for aliases in MONTH_ALIASES.values() for alias in aliases
    )
    for match in re.findall(rf"\b\d{{1,2}}\s+(?:{month_union})(?:\s+\d{{4}})?\b", text_lower):
        tokens.append(match)

    # Numeric values / percentages / amounts (e.g. 1,248,600 or 58% or 0.45)
    for num in re.findall(r"\b\d+(?:,\d{3})*(?:\.\d+)?%?", text_lower):
        if num not in tokens:
            tokens.append(num)

    return tokens


def _normalize_date_variants(date_str: str) -> list[str]:
    """Return equivalent month spelling variants (e.g., '22 aug 2026' <-> '22 august 2026')."""
    variants = [date_str]
    parts = date_str.split()
    if len(parts) >= 2:
        day = parts[0]
        month_tok = parts[1]
        rest = " ".join(parts[2:])
        for _canonical, aliases in MONTH_ALIASES.items():
            if month_tok in aliases:
                for alias in aliases:
                    candidate = f"{day} {alias}" + (f" {rest}" if rest else "")
                    if candidate not in variants:
                        variants.append(candidate)
                break
    return variants


def _is_complementary_equipment_question(
    question: str,
    equip_constraints: list[dict],
    strict_metric_constraints: list[dict],
    topic_constraints: list[dict],
) -> bool:
    """Return True when a multi-part equipment query pairs a maintenance/metering topic with a metric or energy-waste clause."""
    if not equip_constraints or not topic_constraints:
        return False
    if strict_metric_constraints:
        return True
    q_lower = (question or "").lower()
    has_multi_clause = bool(re.search(r"\b(?:and|,)\b", q_lower))
    has_energy_waste_aspect = bool(
        re.search(r"\b(?:wasted|waste|energy|anomaly|anomalies|kwh|mwh|kw|aed|usd)\b", q_lower)
    )
    return has_multi_clause and has_energy_waste_aspect


def _has_quantified_energy_detail(
    text_lower: str,
    year_constraints: list[dict],
    equip_constraints: list[dict],
) -> bool:
    """Return True if local equipment text contains an energy/cost/waste metric alongside a quantitative value."""
    if not re.search(r"\b(?:energy|wasted|waste|kwh|mwh|kw|aed|usd)\b", text_lower):
        return False
    year_tokens = {c["key"].split(":")[1] for c in year_constraints}
    equip_tokens = {
        eq["key"].split("-")[-1] for eq in equip_constraints
    }
    for num in re.findall(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b", text_lower):
        if num in year_tokens or num in equip_tokens:
            continue
        if len(num) == 4 and num.startswith(("19", "20")):
            continue
        return True
    return False


class BaseEvidenceValidator(ABC):
    """Abstract interface for pre- and post-generation evidence validation."""

    @abstractmethod
    def validate(self, question: str, retrieval_result: dict) -> dict:
        """Inspect retrieved chunks and filter out mismatches before calling an LLM."""

    @abstractmethod
    def validate_answer(
        self,
        question: str,
        answer: str,
        cited_chunks: list[dict],
    ) -> tuple[bool, str | None]:
        """Verify that a generated answer and its citations respect entity & period rules."""


class RuleBasedEvidenceValidator(BaseEvidenceValidator):
    """Validates retrieved chunks and generated answers against entities, periods, and metrics."""

    def validate(self, question: str, retrieval_result: dict) -> dict:
        retrieved_chunks = retrieval_result.get("results", [])
        if not retrieved_chunks:
            return {
                "is_sufficient": False,
                "accepted_chunks": [],
                "rejected_chunks": [],
                "expected_checks": [],
                "reason": retrieval_result.get("message")
                or "No relevant passages were retrieved from the uploaded documents.",
            }

        constraints = _extract_required_constraints(question)
        expected_checks = [c["label"] for c in constraints]

        equip_constraints = [c for c in constraints if c["kind"] == "equipment"]
        quarter_constraints = [c for c in constraints if c["kind"] == "quarter"]
        year_constraints = [c for c in constraints if c["kind"] == "year"]
        month_date_constraints = [c for c in constraints if c["kind"] in ("month", "date")]
        period_constraints = [
            c for c in constraints if c["kind"] in ("quarter", "year", "date", "month")
        ]
        strict_metric_constraints = [c for c in constraints if c["kind"] == "metric"]
        topic_constraints = [c for c in constraints if c["kind"] == "topic"]
        fault_constraints = [c for c in constraints if c["kind"] == "fault"]
        scope_constraints = [c for c in constraints if c["kind"] == "scope"]
        non_equip_constraints = [c for c in constraints if c["kind"] != "equipment"]

        # Multi-topic cross-document mode applies ONLY when there are no specific
        # equipment IDs and the question mixes a broad topic (e.g. maintenance, metering) with
        # strict metrics (e.g. consumption, share).
        # Even in this mode, ALL strict metrics (e.g. solar + capacity, or cost + energy context)
        # must be satisfied together within the same chunk—never split across unrelated chunks.
        allow_collective_topic_split = (
            not equip_constraints
            and bool(topic_constraints)
            and bool(strict_metric_constraints)
        )
        allow_equip_complementary_split = _is_complementary_equipment_question(
            question, equip_constraints, strict_metric_constraints, topic_constraints
        )

        accepted_chunks: list[dict] = []
        rejected_chunks: list[dict] = []
        accepted_as_metric_owner = False
        accepted_as_equip_event_owner = False
        accepted_as_equip_metric_owner = False

        for chunk in retrieved_chunks:
            chunk_text = chunk.get("text") or ""
            text_lower = chunk_text.lower()
            missing_labels: list[str] = []
            chunk_is_equip_event = False
            chunk_is_equip_metric = False

            if allow_collective_topic_split:
                # 1) Chunk MUST pass ALL hard period/date/year/quarter and zone-scope constraints
                missing_labels.extend(
                    _missing_constraints_for_chunk(text_lower, period_constraints + scope_constraints)
                )

                # 2) Chunk must either satisfy ALL strict metrics together in this same chunk
                #    OR satisfy at least one topical activity constraint (plus fault confirmation if requested).
                if not missing_labels:
                    satisfies_all_metrics = _chunk_satisfies_constraints(
                        text_lower, strict_metric_constraints
                    )
                    satisfies_any_topic = any(
                        _chunk_satisfies_constraints(text_lower, [c] + fault_constraints)
                        for c in topic_constraints
                    )
                    if satisfies_all_metrics:
                        accepted_as_metric_owner = True
                    elif not satisfies_any_topic:
                        missing_labels.extend(
                            _missing_constraints_for_chunk(
                                text_lower,
                                strict_metric_constraints + topic_constraints + fault_constraints,
                            )
                        )
            elif allow_equip_complementary_split:
                hard_equip_constraints = (
                    equip_constraints + quarter_constraints + year_constraints + scope_constraints
                )
                missing_labels.extend(
                    _missing_constraints_for_chunk(text_lower, hard_equip_constraints)
                )
            else:
                missing_labels.extend(
                    _missing_constraints_for_chunk(text_lower, constraints)
                )

            # Always perform equipment-local context isolation whenever equipment
            # constraints exist—even if the question has no recognized metric/topic keyword.
            if not missing_labels and equip_constraints:
                event_reqs = (
                    topic_constraints
                    + month_date_constraints
                    + fault_constraints
                )
                equip_event_all_ok = True
                equip_metric_all_ok = True

                for eq in equip_constraints:
                    local_contexts = extract_entity_local_contexts(
                        chunk_text, eq["patterns"]
                    )
                    if not local_contexts:
                        missing_labels.append(eq["label"])
                        equip_event_all_ok = False
                        equip_metric_all_ok = False
                        continue

                    joined_local = " ".join(local_contexts).lower()
                    stripped_name = joined_local
                    for pat in eq["patterns"]:
                        stripped_name = re.sub(pat, "", stripped_name)
                    stripped_name = stripped_name.strip()
                    if not re.search(r"[a-z0-9]{2,}", stripped_name):
                        missing_labels.append(f"{eq['label']} supporting details")
                        equip_event_all_ok = False
                        equip_metric_all_ok = False
                        continue

                    if allow_equip_complementary_split:
                        for hard_other in quarter_constraints + year_constraints:
                            if not any(
                                re.search(pat, ctx.lower())
                                for ctx in local_contexts
                                for pat in hard_other["patterns"]
                            ):
                                missing_labels.append(
                                    f"{eq['label']} paired with {hard_other['label']}"
                                )
                                equip_event_all_ok = False
                                equip_metric_all_ok = False

                        if not _chunk_satisfies_constraints(joined_local, event_reqs):
                            equip_event_all_ok = False
                        if strict_metric_constraints:
                            if not _chunk_satisfies_constraints(joined_local, strict_metric_constraints):
                                equip_metric_all_ok = False
                        elif not _has_quantified_energy_detail(
                            joined_local, year_constraints, equip_constraints
                        ):
                            equip_metric_all_ok = False
                    else:
                        for other in non_equip_constraints:
                            if not any(
                                re.search(pat, ctx.lower())
                                for ctx in local_contexts
                                for pat in other["patterns"]
                            ):
                                missing_labels.append(
                                    f"{eq['label']} paired with {other['label']}"
                                )

                if allow_equip_complementary_split and not missing_labels:
                    chunk_is_equip_event = equip_event_all_ok
                    chunk_is_equip_metric = equip_metric_all_ok
                    if not (chunk_is_equip_event or chunk_is_equip_metric):
                        for req in event_reqs + strict_metric_constraints:
                            missing_labels.append(
                                f"{equip_constraints[0]['label']} paired with {req['label']}"
                            )
                        if not strict_metric_constraints:
                            missing_labels.append(
                                f"{equip_constraints[0]['label']} quantified energy/waste details"
                            )

            # Competing-quarter local-context validation:
            # When the question requests a specific quarter AND this chunk also mentions
            # competing quarters (e.g. Q3 consumption + Q4 audit scheduled), verify that
            # the requested metric/topic constraints are supported in the requested quarter's local context.
            if not missing_labels and quarter_constraints:
                expected_q_keys = {c["key"].split(":")[1] for c in quarter_constraints}
                if _has_competing_quarters(chunk_text, expected_q_keys):
                    quarter_contexts = extract_quarter_local_contexts(
                        chunk_text, expected_q_keys
                    )
                    if not quarter_contexts:
                        for qc in quarter_constraints:
                            missing_labels.append(qc["label"])
                    else:
                        if allow_collective_topic_split:
                            # If this chunk was acting as the metric owner, its Q-local context
                            # must actually support all strict metrics; if it only satisfies a
                            # broad topic (e.g. maintenance in Q4), it cannot count as metric owner.
                            q_has_metrics = any(
                                _chunk_satisfies_constraints(ctx.lower(), strict_metric_constraints)
                                for ctx in quarter_contexts
                            )
                            q_has_topic = any(
                                any(re.search(pat, ctx.lower()) for pat in tc["patterns"])
                                for ctx in quarter_contexts
                                for tc in topic_constraints
                            )
                            if not q_has_metrics and not q_has_topic:
                                for sc in strict_metric_constraints:
                                    missing_labels.append(
                                        f"{quarter_constraints[0]['label']} paired with {sc['label']}"
                                    )
                            elif not q_has_metrics:
                                # Do not credit a Q3 metric in this chunk as a Q4 metric owner
                                accepted_as_metric_owner = any(
                                    _chunk_satisfies_constraints(
                                        " ".join(
                                            extract_quarter_local_contexts(c.get("text") or "", expected_q_keys)
                                        ).lower(),
                                        strict_metric_constraints,
                                    )
                                    for c in accepted_chunks
                                )
                        else:
                            q_paired_constraints = [
                                c
                                for c in strict_metric_constraints + topic_constraints
                                if c["key"] != "domain:energy_cost_context"
                            ]
                            joined_q_lower = " ".join(quarter_contexts).lower()
                            # If the requested quarter's local slice names explicit years, verify year constraints match there too.
                            if year_constraints and re.search(r"\b(?:19|20)\d{2}\b", joined_q_lower):
                                q_paired_constraints.extend(year_constraints)
                            for req in q_paired_constraints:
                                if not constraint_matches_text(req, joined_q_lower):
                                    missing_labels.append(
                                        f"{quarter_constraints[0]['label']} paired with {req['label']}"
                                    )

            if not missing_labels:
                accepted_chunks.append(chunk)
                if chunk_is_equip_event:
                    accepted_as_equip_event_owner = True
                if chunk_is_equip_metric:
                    accepted_as_equip_metric_owner = True
            else:
                rejected_chunks.append(
                    {
                        "chunk_id": chunk["chunk_id"],
                        "filename": chunk["filename"],
                        "page_number": chunk["page_number"],
                        "similarity_score": chunk.get("similarity_score", 0.0),
                        "missing_requirements": missing_labels,
                    }
                )

        # In collective cross-document mode, verify BOTH:
        #   (a) At least one single accepted chunk satisfied ALL strict metrics together.
        #   (b) Topical (and any fault) constraints are covered across the accepted set.
        if accepted_chunks and allow_collective_topic_split:
            combined_lower = " ".join(
                (c.get("text") or "").lower() for c in accepted_chunks
            )
            missing_collective: list[str] = []
            if not accepted_as_metric_owner:
                missing_collective.extend(c["label"] for c in strict_metric_constraints)
            for c in topic_constraints + fault_constraints:
                if not any(re.search(pat, combined_lower) for pat in c["patterns"]):
                    missing_collective.append(c["label"])

            if missing_collective:
                for chunk in accepted_chunks:
                    rejected_chunks.append(
                        {
                            "chunk_id": chunk["chunk_id"],
                            "filename": chunk["filename"],
                            "page_number": chunk["page_number"],
                            "similarity_score": chunk.get("similarity_score", 0.0),
                            "missing_requirements": missing_collective,
                        }
                    )
                accepted_chunks = []

        if accepted_chunks and allow_equip_complementary_split:
            missing_equip_comp: list[str] = []
            if not accepted_as_equip_event_owner:
                missing_equip_comp.extend(
                    c["label"] for c in topic_constraints + month_date_constraints + fault_constraints
                )
            if not accepted_as_equip_metric_owner:
                if strict_metric_constraints:
                    missing_equip_comp.extend(c["label"] for c in strict_metric_constraints)
                else:
                    missing_equip_comp.append("quantified energy/waste details")

            if missing_equip_comp:
                for chunk in accepted_chunks:
                    rejected_chunks.append(
                        {
                            "chunk_id": chunk["chunk_id"],
                            "filename": chunk["filename"],
                            "page_number": chunk["page_number"],
                            "similarity_score": chunk.get("similarity_score", 0.0),
                            "missing_requirements": missing_equip_comp,
                        }
                    )
                accepted_chunks = []

        if not accepted_chunks:
            all_missing: list[str] = []
            for rej in rejected_chunks:
                for label in rej["missing_requirements"]:
                    if label not in all_missing:
                        all_missing.append(label)

            reason = (
                "Insufficient evidence in the uploaded documents: retrieved passages did not "
                f"contain verified matching details ({', '.join(all_missing)}). "
                "The application refused to generate an answer from mismatched passages."
            )
            return {
                "is_sufficient": False,
                "accepted_chunks": [],
                "rejected_chunks": rejected_chunks,
                "expected_checks": expected_checks,
                "reason": reason,
            }

        return {
            "is_sufficient": True,
            "accepted_chunks": accepted_chunks,
            "rejected_chunks": rejected_chunks,
            "expected_checks": expected_checks,
            "reason": None,
        }

    def validate_answer(
        self,
        question: str,
        answer: str,
        cited_chunks: list[dict],
    ) -> tuple[bool, str | None]:
        """Ensure the LLM's answer does not swap equipment IDs, quarters, or unsupported dates/numbers."""
        if not cited_chunks:
            return False, "No verified source chunks were cited."

        constraints = _extract_required_constraints(question)
        equip_constraints = [c for c in constraints if c["kind"] == "equipment"]
        quarter_constraints = [c for c in constraints if c["kind"] == "quarter"]
        year_constraints = [c for c in constraints if c["kind"] == "year"]
        month_date_constraints = [c for c in constraints if c["kind"] in ("month", "date")]
        period_constraints = [
            c for c in constraints if c["kind"] in ("quarter", "year", "date", "month")
        ]
        strict_metric_constraints = [c for c in constraints if c["kind"] == "metric"]
        topic_constraints = [c for c in constraints if c["kind"] == "topic"]
        fault_constraints = [c for c in constraints if c["kind"] == "fault"]
        scope_constraints = [c for c in constraints if c["kind"] == "scope"]
        allow_collective_topic_split = (
            not equip_constraints
            and bool(topic_constraints)
            and bool(strict_metric_constraints)
        )
        allow_equip_complementary_split = _is_complementary_equipment_question(
            question, equip_constraints, strict_metric_constraints, topic_constraints
        )
        answer_lower = (answer or "").lower()

        # 1. Verify cited chunks satisfy hard constraints (and all constraints when not
        #    in collective multi-topic or complementary equipment mode).
        if allow_collective_topic_split:
            per_chunk_constraints = period_constraints + equip_constraints + scope_constraints
        elif allow_equip_complementary_split:
            per_chunk_constraints = (
                equip_constraints + quarter_constraints + year_constraints + scope_constraints
            )
        else:
            per_chunk_constraints = constraints

        for chunk in cited_chunks:
            chunk_lower = (chunk.get("text") or "").lower()
            for constraint in per_chunk_constraints:
                if not any(re.search(pat, chunk_lower) for pat in constraint["patterns"]):
                    return (
                        False,
                        f"Cited passage did not explicitly contain required {constraint['label']}.",
                    )

        if allow_collective_topic_split:
            has_single_metric_owner = any(
                _chunk_satisfies_constraints((c.get("text") or "").lower(), strict_metric_constraints)
                for c in cited_chunks
            )
            if not has_single_metric_owner:
                return (
                    False,
                    "No single cited passage supported all required co-dependent metrics together.",
                )

            combined_cited_lower = " ".join(
                (c.get("text") or "").lower() for c in cited_chunks
            )
            for constraint in topic_constraints + fault_constraints:
                if not any(
                    re.search(pat, combined_cited_lower)
                    for pat in constraint["patterns"]
                ):
                    return (
                        False,
                        f"Cited passages collectively lacked required {constraint['label']}.",
                    )

        if allow_equip_complementary_split:
            event_reqs = topic_constraints + month_date_constraints + fault_constraints
            has_event_owner = False
            has_metric_owner = False
            for chunk in cited_chunks:
                c_text = chunk.get("text") or ""
                eq_local_parts = []
                for eq in equip_constraints:
                    eq_local_parts.extend(extract_entity_local_contexts(c_text, eq["patterns"]))
                eq_local_lower = " ".join(eq_local_parts).lower()
                if _chunk_satisfies_constraints(eq_local_lower, event_reqs):
                    has_event_owner = True
                if strict_metric_constraints:
                    if _chunk_satisfies_constraints(eq_local_lower, strict_metric_constraints):
                        has_metric_owner = True
                elif _has_quantified_energy_detail(
                    eq_local_lower, year_constraints, equip_constraints
                ):
                    has_metric_owner = True
            if not (has_event_owner and has_metric_owner):
                return (
                    False,
                    "Cited equipment passages did not collectively support both the event and quantified energy details.",
                )

        # 2. If question targets a specific quarter (e.g. Q4), ensure answer does not substitute another quarter
        if quarter_constraints:
            expected_q_keys = {c["key"].split(":")[1] for c in quarter_constraints}
            for q_name, patterns in QUARTER_EQUIVALENTS.items():
                if q_name not in expected_q_keys and any(
                    re.search(pat, answer_lower) for pat in patterns
                ):
                    return (
                        False,
                        f"Generated answer referenced {q_name.upper()} instead of the requested quarter.",
                    )

        # 3. Determine the relevant evidence scope for year & equipment verification.
        #    When equipment is targeted, validate against the equipment's isolated contexts
        #    so another year/date belonging to different equipment elsewhere in the chunk
        #    neither leaks in nor causes false rejections.
        target_contexts: list[str] = []
        if equip_constraints:
            target_patterns = [p for eq in equip_constraints for p in eq["patterns"]]
            if not any(re.search(pat, answer_lower) for pat in target_patterns):
                return (
                    False,
                    "Generated answer did not clearly refer to the requested equipment identifier.",
                )

            for chunk in cited_chunks:
                target_contexts.extend(
                    extract_entity_local_contexts(chunk.get("text") or "", target_patterns)
                )

            relevant_evidence_text = " ".join(target_contexts).lower()
        else:
            relevant_evidence_text = " ".join(
                (chunk.get("text") or "").lower() for chunk in cited_chunks
            )

        # 4. Year-substitution and unsupported-year validation
        year_re = re.compile(r"\b(?:19|20)\d{2}\b")
        answer_years = set(year_re.findall(answer_lower))
        if answer_years:
            supported_years = set(year_re.findall(relevant_evidence_text))
            unsupported_years = sorted(answer_years - supported_years)
            if unsupported_years:
                return (
                    False,
                    f"Generated answer introduced unsupported year(s): {', '.join(unsupported_years)}.",
                )

            if year_constraints:
                expected_years = {c["key"].split(":")[1] for c in year_constraints}
                unexpected_years = sorted(answer_years - expected_years)
                if unexpected_years:
                    return (
                        False,
                        f"Generated answer referenced year(s) {', '.join(unexpected_years)} "
                        f"instead of the requested year ({', '.join(sorted(expected_years))}).",
                    )

        # 5. If question targets specific equipment (e.g. Chiller 2), verify dates/numbers
        #    in the answer appear in the target equipment's own isolated local context.
        if equip_constraints:
            target_patterns = [p for eq in equip_constraints for p in eq["patterns"]]
            joined_target_ctx = relevant_evidence_text
            answer_facts = _extract_dates_and_numbers(answer_lower)
            for fact in answer_facts:
                # Skip the equipment number itself (e.g., "2" in "Chiller 2")
                if any(
                    re.search(rf"\b[a-z-]+[\s#-]*{re.escape(fact)}\b", answer_lower)
                    for _ in [1]
                ) and any(re.search(pat, answer_lower) for pat in target_patterns):
                    if any(
                        eq["label"].lower().endswith(f" {fact}") or eq["label"].lower().endswith(f"-{fact}")
                        for eq in equip_constraints
                    ):
                        continue

                variants = _normalize_date_variants(fact)
                if not any(var in joined_target_ctx for var in variants):
                    return (
                        False,
                        f"Claimed value/date '{fact}' could not be verified within the requested equipment's evidence.",
                    )

        # 6. If question targets a specific quarter AND cited chunks also mention competing
        #    quarters (e.g., both Q3 and Q4 figures in the same chunk), ensure metric values/dates
        #    in the answer appear inside the requested quarter's own local context.
        if quarter_constraints:
            expected_q_keys = {c["key"].split(":")[1] for c in quarter_constraints}
            competing_chunks = [
                c
                for c in cited_chunks
                if _has_competing_quarters(c.get("text") or "", expected_q_keys)
            ]
            if competing_chunks:
                quarter_local_parts: list[str] = []
                for chunk in cited_chunks:
                    chunk_text = chunk.get("text") or ""
                    if _has_competing_quarters(chunk_text, expected_q_keys):
                        quarter_local_parts.extend(
                            extract_quarter_local_contexts(chunk_text, expected_q_keys)
                        )
                    else:
                        quarter_local_parts.append(chunk_text)

                joined_quarter_ctx = " ".join(quarter_local_parts).lower()
                if not allow_collective_topic_split:
                    q_strict = [
                        c
                        for c in strict_metric_constraints
                        if c["key"] != "domain:energy_cost_context"
                    ]
                    if q_strict and not _chunk_satisfies_constraints(joined_quarter_ctx, q_strict):
                        return (
                            False,
                            "Requested quarter's local evidence did not support all required metrics.",
                        )

                expected_year_strs = {c["key"].split(":")[1] for c in year_constraints}
                answer_facts = _extract_dates_and_numbers(answer_lower)
                for fact in answer_facts:
                    if fact in expected_year_strs:
                        continue
                    # Skip the quarter digit itself inside "Q3" / "Q4" or "3rd" / "4th"
                    if fact in {"1", "2", "3", "4"} and any(
                        q_name == f"q{fact}" for q_name in expected_q_keys
                    ):
                        continue
                    variants = _normalize_date_variants(fact)
                    if not any(var in joined_quarter_ctx for var in variants):
                        return (
                            False,
                            f"Claimed value/date '{fact}' could not be verified within the requested quarter's local evidence.",
                        )

        return True, None


def get_evidence_validator(strategy: str = "rule_based") -> BaseEvidenceValidator:
    """Factory returning the configured evidence validator."""
    if strategy == "rule_based":
        return RuleBasedEvidenceValidator()
    raise ValueError(f"Unsupported evidence validation strategy: {strategy}")
