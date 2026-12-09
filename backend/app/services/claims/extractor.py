"""Deterministic claim extraction and normalization.

The extractor produces reviewable candidates rather than pretending to solve
semantic parsing. Every candidate keeps its exact text and offsets, plus a
normalized structure used for comparison:

* ``value_kind``: ``quantity`` (number + unit), ``version`` (a named
  identifier such as ``TLS 1.2``) or ``number`` (a bare number).
* ``dimension``: what the value measures (``duration``, ``data_size``,
  ``temperature``, ``count:user``, ``version:tls``, ...). Only claims with
  compatible dimensions are compared.
* ``normalized_value``: the value in a base unit (seconds, bytes, °C, ...).
* ``bound``: ``exact``, ``min`` ("at least") or ``max`` ("at most").
* ``key_terms``: stemmed content words describing what the claim is about.
"""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class ClaimCandidate:
    text: str
    category: str
    subject: str
    predicate: str
    value: str
    start_offset: int
    end_offset: int
    confidence: float
    unit: str | None = None
    normalized_value: str | None = None
    value_kind: str | None = None
    dimension: str | None = None
    bound: str | None = None
    key_terms: tuple[str, ...] = ()

    def entity_fields(self) -> dict:
        """Fields shared with the persisted ``Claim`` entity (offsets excluded)."""
        return {
            "text": self.text,
            "category": self.category,
            "subject": self.subject,
            "predicate": self.predicate,
            "value": self.value,
            "confidence": self.confidence,
            "unit": self.unit,
            "normalized_value": self.normalized_value,
            "value_kind": self.value_kind,
            "dimension": self.dimension,
            "bound": self.bound,
            "key_terms": list(self.key_terms),
        }


@dataclass(frozen=True)
class _Value:
    start: int
    end: int
    text: str
    kind: str
    dimension: str
    normalized: str
    unit: str | None
    name: str | None = None


# A sentence ends at . ! ? followed by whitespace/end, or at a line break.
# Dots inside numbers ("3.10", "1.2") do not end a sentence.
_SENTENCE_PATTERN = re.compile(r"(?:[^.!?\n]|[.!?](?![\s]|$))+(?:[.!?]|$)", re.MULTILINE)

_UNIT_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS_WORDS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_SCALE_WORDS = {"hundred": 100, "thousand": 1000}
_WORD_NUMBER = (
    rf"(?:(?:{'|'.join(_TENS_WORDS)})(?:-(?:{'|'.join(list(_UNIT_WORDS)[1:10])}))?"
    rf"|(?:{'|'.join(sorted(_UNIT_WORDS, key=len, reverse=True))}))"
    rf"(?:\s+(?:{'|'.join(_SCALE_WORDS)}))?"
)
_NUMBER = rf"\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?|{_WORD_NUMBER}\b"

# unit token -> (dimension, factor to base unit, canonical unit)
_UNITS: dict[str, tuple[str, float, str]] = {}
for _names, _dimension, _factor, _canonical in [
    (("ms", "millisecond", "milliseconds"), "duration", 0.001, "s"),
    (("s", "sec", "secs", "second", "seconds"), "duration", 1, "s"),
    (("min", "mins", "minute", "minutes"), "duration", 60, "s"),
    (("h", "hr", "hrs", "hour", "hours"), "duration", 3600, "s"),
    (("day", "days"), "duration", 86400, "s"),
    (("week", "weeks"), "duration", 604800, "s"),
    (("month", "months"), "duration", 2592000, "s"),
    (("year", "years"), "duration", 31536000, "s"),
    (("b", "byte", "bytes"), "data_size", 1, "B"),
    (("kb",), "data_size", 1e3, "B"),
    (("mb",), "data_size", 1e6, "B"),
    (("gb",), "data_size", 1e9, "B"),
    (("tb",), "data_size", 1e12, "B"),
    (("kib",), "data_size", 1024, "B"),
    (("mib",), "data_size", 1024**2, "B"),
    (("gib",), "data_size", 1024**3, "B"),
    (("%", "percent"), "percent", 1, "%"),
    (("character", "characters", "chars"), "count:character", 1, "characters"),
]:
    for _name in _names:
        _UNITS[_name] = (_dimension, _factor, _canonical)

_UNIT_ALTERNATIVES = "|".join(
    sorted((re.escape(name) for name in _UNITS if name != "%"), key=len, reverse=True)
)
_QUANTITY_PATTERN = re.compile(
    rf"(?<![\w.])(?P<num>{_NUMBER})\s*(?:"
    rf"(?P<temp>°\s?[CF]\b|degrees?\s+(?:celsius|fahrenheit|[CF])\b)"
    rf"|(?P<pct>%)"
    rf"|(?P<unit>(?:{_UNIT_ALTERNATIVES}))\b)"
    rf"(?:\s+per\s+(?P<per>[a-z]+))?",
    re.IGNORECASE,
)
_IDENTIFIER_PATTERN = re.compile(
    r"(?<![\w-])(?P<name>[A-Z][A-Za-z]+|[A-Z]{2,}|[Vv]ersion|v)[- ]?(?P<num>\d+(?:\.\d+)*)\b"
)
_COUNT_PATTERN = re.compile(
    rf"(?<![\w.])(?P<num>{_NUMBER})\s+(?P<noun>[a-z]{{3,}}s)\b(?:\s+per\s+(?P<per>[a-z]+))?",
    re.IGNORECASE,
)
_BARE_NUMBER_PATTERN = re.compile(rf"(?<![\w.])(?P<num>{_NUMBER})(?!\w|\.\d)", re.IGNORECASE)
_CONFIG_LINE_PATTERN = re.compile(r"^\s*(?P<key>[A-Za-z_][\w .\-/{}]*?)\s*[=:]\s*(?P<value>\S.*?)\s*$")
_MAX_TEXT_VALUE = 120

_STOPWORDS = frozenset(
    """
    a an the is are was were be been being am of for to in on at by with and or as its it
    this that these those all any each every must shall should will would may might can could
    need needs require requires required requirement mandatory not no never than more less
    most least up minimum maximum min max exceed exceeds within only per our their which from
    into after before above below under over when if then also has have had do does there
    so such same than then they them we you your his her via about across some
    """.split()
)
_SYNONYMS = {
    "kept": "retain", "keep": "retain", "keeps": "retain", "stored": "retain",
    "store": "retain", "stores": "retain", "held": "retain", "hold": "retain",
    "retention": "retain", "retained": "retain", "retains": "retain",
}
# A unit can imply the attribute being measured ("12 characters" is a length).
_IMPLIED_TERMS = {"count:character": "length"}


def split_sentences(text: str) -> list[tuple[int, int, str]]:
    """(start, end, sentence) for each sentence or line, with surrounding space trimmed."""
    sentences = []
    for match in _SENTENCE_PATTERN.finditer(text):
        raw = match.group()
        sentence = raw.strip()
        if sentence:
            start = match.start() + len(raw) - len(raw.lstrip())
            sentences.append((start, start + len(sentence), sentence))
    return sentences


_SUMMARY_OPENING = re.compile(
    r"^(?:this means(?: that)?|in summary|in short|to summari[sz]e|to sum up|overall,|"
    r"in conclusion|consequently, while|taken together|all in all)\b",
    re.IGNORECASE,
)


def is_summary(sentence: str) -> bool:
    """Sentences that restate others ("This means that...", "In summary, ...") are not claims.

    They would conflict with whatever they summarise and add noise for reviewers.
    """
    return bool(_SUMMARY_OPENING.match(sentence.strip()))


def extract_claims(text: str, config: bool = False) -> list[ClaimCandidate]:
    """Extract claims; ``config`` marks text of ``key = value`` lines from a config file."""
    claims: list[ClaimCandidate] = []
    for start, _end, sentence in split_sentences(text):
        if not config and is_summary(sentence):
            continue
        candidate = parse_sentence(sentence, config=config)
        if candidate is None:
            continue
        claims.append(
            ClaimCandidate(
                **{
                    **candidate.__dict__,
                    "start_offset": start,
                    "end_offset": start + len(sentence),
                }
            )
        )
    return claims


def parse_sentence(sentence: str, config: bool = False) -> ClaimCandidate | None:
    """Return a claim for one sentence (offsets relative to it), or None.

    With ``config``, the sentence is a ``key = value`` line from a configuration
    file: the value is read from the right-hand side only, and a text value
    (``engine = mysql``) also makes a claim.
    """
    lowered = sentence.lower()
    category = _category(lowered)
    config_line = _CONFIG_LINE_PATTERN.match(sentence)
    is_config = bool(config_line)
    has_claim_language = category is not None or is_config
    if config and config_line:
        category = None
        value = _config_value(sentence, config_line)
    else:
        value = _find_value(sentence, has_claim_language)
    if value is None:
        return None

    confidence = 0.8
    if category is None:
        category = "configuration" if is_config else "technical_fact"
        confidence = 0.75 if is_config else 0.65

    subject, predicate = _subject_and_predicate(sentence, value.start)
    return ClaimCandidate(
        text=sentence,
        category=category,
        subject=subject,
        predicate=predicate,
        value=value.text,
        start_offset=0,
        end_offset=len(sentence),
        confidence=confidence,
        unit=value.unit,
        normalized_value=value.normalized,
        value_kind=value.kind,
        dimension=value.dimension,
        bound=_date_bound(sentence, value.start) if value.kind == "date" else _bound(sentence, value.start, value.end),
        key_terms=_config_key_terms(config_line.group("key"))
        if config and config_line
        else _key_terms(sentence, value),
    )


def _config_value(sentence: str, match: re.Match) -> _Value | None:
    start = match.start("value")
    # Version specifiers (">=0.115,<1.0", "^18.2", "~=3.1") compare as written, not as numbers.
    is_specifier = bool(re.match(r"[=<>~^!]", match.group("value")))
    found = None if is_specifier else _find_value(sentence[start:], has_claim_language=True)
    if found is not None:
        dimension, normalized, unit, kind = found.dimension, found.normalized, found.unit, found.kind
        key_unit = _key_unit(match.group("key"))
        if found.kind == "number" and key_unit is not None:
            # "SESSION_TIMEOUT_SECONDS = 1800": the unit is in the key, not the value.
            dimension, factor, unit = key_unit
            normalized, kind = _format(float(found.normalized) * factor), "quantity"
        return _Value(
            found.start + start, found.end + start, found.text, kind, dimension,
            normalized, unit, found.name,
        )
    text = match.group("value").strip()
    if len(text) > _MAX_TEXT_VALUE:
        return None
    return _Value(start, start + len(text), text, "text", "text", " ".join(text.lower().split()), None)


def _key_unit(key: str) -> tuple[str, float, str] | None:
    """Unit named by the last word of a key: ``timeout_seconds``, ``maxUploadMB``, ``ttl_ms``."""
    words = re.findall(r"[a-z]+", _humanize(key).lower())
    if not words or words[-1] in {"s", "b", "h", "min"}:  # too ambiguous as a key suffix
        return None
    return _UNITS.get(words[-1])


_MONTHS = {
    name: number
    for number, names in enumerate(
        [("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",),
         ("june", "jun"), ("july", "jul"), ("august", "aug"), ("september", "sep", "sept"),
         ("october", "oct"), ("november", "nov"), ("december", "dec")],
        start=1,
    )
    for name in names
}
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE_PATTERNS = [
    # 2025-03-31, 2025/03/31
    (re.compile(r"\b(?P<y>\d{4})[-/](?P<m>\d{1,2})[-/](?P<d>\d{1,2})\b"), True),
    # 31 March 2025, 31st of March 2025
    (re.compile(rf"\b(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?:\s+of)?\s+(?P<mon>{_MONTH})\.?,?\s+(?P<y>\d{{4}})\b", re.I), True),
    # March 31, 2025
    (re.compile(rf"\b(?P<mon>{_MONTH})\.?\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y>\d{{4}})\b", re.I), True),
    # March 2025 (month precision)
    (re.compile(rf"\b(?P<mon>{_MONTH})\.?\s+(?P<y>\d{{4}})\b", re.I), False),
]


def _date_value(sentence: str) -> _Value | None:
    """The first calendar date in the sentence, normalized to ISO (``2025-03`` or ``2025-03-31``)."""
    found = []
    for pattern, has_day in _DATE_PATTERNS:
        for match in pattern.finditer(sentence):
            year = int(match.group("y"))
            month = _MONTHS[match.group("mon").lower()] if "mon" in pattern.groupindex else int(match.group("m"))
            day = int(match.group("d")) if has_day else None
            if not (1900 <= year <= 2200 and 1 <= month <= 12 and (day is None or 1 <= day <= 31)):
                continue
            normalized = f"{year:04d}-{month:02d}" + (f"-{day:02d}" if day else "")
            found.append((match.start(), -len(match.group()), match, normalized))
    if not found:
        return None
    _start, _length, match, normalized = min(found)
    return _Value(match.start(), match.end(), match.group(), "date", "date", normalized, None)


def _date_bound(sentence: str, value_start: int) -> str:
    """``by``/``before``/``until`` is a deadline (max); ``from``/``since``/``after`` a start (min)."""
    before = sentence[:value_start].lower()
    tail = before[-40:]
    if re.search(r"\b(?:by|before|until|till|no later than|not later than|deadline|due)\b[^.]*$", tail):
        return "max"
    if re.search(r"\b(?:from|since|after|starting|as of|effective|no earlier than|not before)\b[^.]*$", tail):
        return "min"
    return "exact"


def _find_value(sentence: str, has_claim_language: bool) -> _Value | None:
    quantity = _QUANTITY_PATTERN.search(sentence)
    if quantity:
        return _quantity_value(quantity)
    date = _date_value(sentence)
    # A date is a claim only as a rule, deadline, or start ("published on 3 May"
    # in two reports is not a contradiction).
    if date is not None and (has_claim_language or _date_bound(sentence, date.start) != "exact"):
        return date
    for identifier in _IDENTIFIER_PATTERN.finditer(sentence):
        name = identifier.group("name").lower()
        if name in _STOPWORDS or name in _MONTHS:
            continue
        # Without claim language, only acronyms ("AES-256", "TLS 1.3") are treated
        # as versioned identifiers; "Chapter 3" or "Figure 2" are not claims.
        if not has_claim_language and not identifier.group("name").isupper():
            continue
        number = identifier.group("num")
        return _Value(
            identifier.start(), identifier.end(), identifier.group(), "version",
            f"version:{name}", number, None, name,
        )
    for count in _COUNT_PATTERN.finditer(sentence):
        if count.group("noun").lower() in _STOPWORDS or _is_reference(sentence, count.start()):
            continue
        noun = _stem(count.group("noun").lower())
        per = f"/{_stem(count.group('per').lower())}" if count.group("per") else ""
        return _Value(
            count.start(), count.end(), count.group(), "quantity",
            f"count:{noun}{per}", _format(_parse_number(count.group("num"))), count.group("noun").lower(),
        )
    if has_claim_language:
        for bare in _BARE_NUMBER_PATTERN.finditer(sentence):
            if _is_reference(sentence, bare.start()):
                continue
            return _Value(
                bare.start(), bare.end(), bare.group(), "number", "number",
                _format(_parse_number(bare.group("num"))), None,
            )
    return None


_REFERENCE_PREFIX = re.compile(r"(?:^|\W)(?P<word>[A-Z][a-z]+)\s+$")


def _is_reference(sentence: str, number_start: int) -> bool:
    """True for document references such as "Chapter 3" or "Figure 2"."""
    match = _REFERENCE_PREFIX.search(sentence[:number_start])
    return bool(match) and match.group("word").lower() not in _STOPWORDS


def _quantity_value(match: re.Match) -> _Value:
    number = _parse_number(match.group("num"))
    per = f"/{_stem(match.group('per').lower())}" if match.group("per") else ""
    if match.group("temp"):
        temperature_unit = match.group("temp").lower()
        fahrenheit = temperature_unit.endswith("f") or "fahrenheit" in temperature_unit
        celsius = (number - 32) * 5 / 9 if fahrenheit else number
        return _Value(match.start(), match.end(), match.group(), "quantity",
                      f"temperature{per}", _format(celsius), "°C")
    if match.group("pct"):
        return _Value(match.start(), match.end(), match.group(), "quantity",
                      f"percent{per}", _format(number), "%")
    dimension, factor, canonical = _UNITS[match.group("unit").lower()]
    return _Value(match.start(), match.end(), match.group(), "quantity",
                  f"{dimension}{per}", _format(number * factor), canonical)


def _humanize(text: str) -> str:
    """Split identifiers into words: ``minLength`` / ``min_length`` -> ``min length``."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text).replace("_", " ")


def _bound(sentence: str, value_start: int, value_end: int) -> str:
    before = _humanize(sentence[:value_start]).lower()
    after = _humanize(sentence[value_end:]).lower()
    negated = bool(re.search(r"\b(?:not|no|never)\b", before))
    if re.search(r"\b(?:at least|minimum|min|no less than|not less than|no fewer than|not fewer than)\b", before):
        return "min"
    if re.search(r"\b(?:at most|maximum|max|up to|no more than|not more than|within)\b", before):
        return "max"
    if re.search(r"\b(?:more|greater|longer) than\b|\b(?:exceeds?|over|above)\b", before):
        return "max" if negated else "min"
    if re.search(r"\b(?:less|fewer|shorter) than\b|\b(?:below|under)\b", before):
        return "min" if negated else "max"
    if re.match(r"\s*(?:or more|or longer|or greater|\+)", after) or re.search(r"\b(?:minimum|at least)\b", after):
        return "min"
    if re.match(r"\s*(?:or less|or fewer|or shorter)", after) or re.search(r"\b(?:maximum|at most)\b", after):
        return "max"
    if re.search(r"\blimit(?:ed)?\b", before):
        return "max"
    return "exact"


def _key_terms(sentence: str, value: _Value) -> tuple[str, ...]:
    remainder = sentence[: value.start] + " " + sentence[value.end :]
    words = re.findall(r"[a-z]+", _humanize(remainder).lower())
    terms = {_stem(word) for word in words if word not in _STOPWORDS and len(word) > 1}
    terms.discard("")
    if value.name:
        terms.add(value.name)
    implied = _IMPLIED_TERMS.get(value.dimension.split("/")[0])
    if implied:
        terms.add(implied)
    return tuple(sorted(terms))


def _config_key_terms(key: str) -> tuple[str, ...]:
    """Every word of a configuration key: keys are exact identifiers, so words that
    are filler in prose ("required", "min", "max") distinguish settings here."""
    words = re.findall(r"[a-z0-9]+", _humanize(key).lower())
    return tuple(sorted({_stem(word, keep_stopwords=True) for word in words if len(word) > 1}))


def _stem(word: str, keep_stopwords: bool = False) -> str:
    word = _SYNONYMS.get(word, word)
    if word in _STOPWORDS and not keep_stopwords:
        return ""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("sses"):
        return word[:-2]
    if len(word) > 5 and word.endswith("ing"):
        return word[:-3]
    if len(word) > 4 and word.endswith("ed"):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _parse_number(text: str) -> float:
    cleaned = text.lower().replace(",", "")
    if cleaned[0].isdigit():
        return float(cleaned)
    words = cleaned.split()
    total = 0.0
    for part in words[0].split("-"):
        total += _TENS_WORDS.get(part, _UNIT_WORDS.get(part, 0))
    for scale in words[1:]:
        total *= _SCALE_WORDS[scale]
    return total


def _format(number: float) -> str:
    return format(number, ".12g")


def _category(sentence: str) -> str | None:
    if re.search(r"\b(?:must|shall|required|requires|requirement|mandatory)\b", sentence):
        return "requirement"
    if re.search(r"\b(?:policy|retained|retention|prohibited)\b", sentence):
        return "policy"
    if re.search(r"\b(?:maximum|minimum|supports?|limit|default|port|version|timeout)\b", sentence):
        return "technical_fact"
    return None


def _subject_and_predicate(sentence: str, value_start: int) -> tuple[str, str]:
    prefix = sentence[:value_start].strip(" :-=")
    words = prefix.split()
    subject = " ".join(words[:-1]) if len(words) > 1 else prefix
    predicate = words[-1] if words else "value"
    return subject or "unknown", predicate or "value"
