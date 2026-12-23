"""Remove personal data and secrets from telemetry before it is stored.

Pattern matching cannot catch everything (names and street addresses pass through); it is a safety
net behind "do not send it", not a replacement for it.
"""

import json
import math
import re
from collections.abc import Callable, Mapping
from typing import Any

MAX_VALUE_CHARS = 8192
# Text beyond this is dropped unread, so one huge value costs no more than a small one.
MAX_SCAN_CHARS = 2 * MAX_VALUE_CHARS
# Longer than anything the rules only recognise by its end (an email, a card, a URL password).
CUT_GUARD_CHARS = 1024
MAX_DEPTH = 32
TRUNCATED = "…[truncated]"

# Names whose value is always hidden, both as an attribute key and as `name: value` inside text.
_NAME = (
    r"(?:(?:password|passwd|passphrase|secret(?!ar)|authorization|cookie|credential"
    r"|(?:api|access|private)[_.-]?key)[\w.-]{0,40}"
    r"|(?:(?:access|auth|refresh|session|bearer|id)[_.-]?token|(?<![^\W_])(?:token|pwd))(?![\w.-]))"
)
_SENSITIVE_NAME = re.compile(_NAME, re.IGNORECASE)

# `name = value` as found in logs, JSON, Python reprs and JSON that was escaped into a string.
_NAMED_SECRET = re.compile(
    rf"(?P<name>{_NAME}(?P<name_quote>\\{{0,8}}[\"'])?\s{{0,5}}(?:=>|[=:])\s{{0,5}})"
    r"(?:"
    # Quoted, up to the same quote; when it never closes, everything that follows.
    r"[bru]{0,2}(?P<quote>\\{0,8}[\"']).*?(?:(?<!\\)(?P=quote)|\Z)"
    # A list or object after a quoted name: its end cannot be found safely, so drop the rest.
    r"|(?(name_quote)(?!\[SECRET\])[\[{(].*|(?!))"
    r"|[^\s,;&\"']+(?:[\"'](?=\w)[^\s,;&\"']+)*"
    r")",
    re.IGNORECASE | re.DOTALL,
)
# These headers hold several words or pairs, so the whole line goes.
_HEADER_LINE = re.compile(r"((?:authorization|cookie)\s{0,5}[=:]\s{0,5})[^\r\n\"']+", re.IGNORECASE)


def _hide_named(match: re.Match[str]) -> str:
    quote = match["quote"] or ""
    return f"{match['name']}{quote}[SECRET]{quote}"


_CARD = re.compile(r"(?<![\w.-])[3-6]\d(?:[ -]?\d){11,17}(?![\w])")


def _passes_luhn(candidate: str) -> bool:
    digits = [int(char) for char in candidate if char.isdigit()]
    doubled = [sum(divmod(digit * 2, 10)) for digit in digits[-2::-2]]
    return (sum(digits[-1::-2]) + sum(doubled)) % 10 == 0


def _mask_card(match: re.Match[str]) -> str:
    return "[CARD]" if _passes_luhn(match[0]) else match[0]


# Order matters: whole secrets go first so later patterns cannot match a fragment of one.
_RULES: tuple[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]], ...] = (
    (
        re.compile(
            r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----.*?(?:-----END [A-Z ]{0,30}PRIVATE KEY-----|\Z)",
            re.DOTALL,
        ),
        "[SECRET]",
    ),
    (re.compile(r"\beyJ[\w-]{8,}(?:\.[\w-]*){0,2}"), "[SECRET]"),  # JWT, also a cut one
    (re.compile(r"\b(?:sk|pk|rk)[-_][\w-]{16,}"), "[SECRET]"),
    (re.compile(r"\b(?:gh[pousr]_\w{20,}|github_pat_\w{20,}|xox[abprs]-[\w-]{10,})"), "[SECRET]"),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[SECRET]"),
    (re.compile(r"\bAIza[\w-]{35}"), "[SECRET]"),
    (re.compile(r"(?i)\b(?:bearer|basic)\s+[\w.~+/=-]{8,}"), "[SECRET]"),
    (re.compile(r"(://[^\s/:@]{0,128}:)[^\s/]{1,256}@"), r"\1[SECRET]@"),
    (_HEADER_LINE, r"\1[SECRET]"),
    (_NAMED_SECRET, _hide_named),
    (re.compile(r"[\w.%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,24}"), "[EMAIL]"),
    (_CARD, _mask_card),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN]"),
    (
        re.compile(
            r"(?<![\w.])(?:\+\d(?:[ ().-]{0,2}\d){7,14}|\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4})(?!\w)"
        ),
        "[PHONE]",
    ),
)


def redact_text(text: str) -> str:
    """Return a safe copy of any text, at most MAX_VALUE_CHARS long plus a marker."""
    return _redact_string(text, 0)


def _apply_rules(text: str) -> str:
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text


def _redact_string(text: str, depth: int) -> str:
    is_cut = len(text) > MAX_SCAN_CHARS
    text = text[:MAX_SCAN_CHARS].replace("\x00", "")
    if not is_cut and text.lstrip()[:1] in ("{", "["):
        try:
            parsed = json.loads(text)
        except (ValueError, RecursionError):
            pass  # Not JSON after all; the plain-text rules below still apply.
        else:
            text = json.dumps(_redact_value(parsed, depth + 1), ensure_ascii=False)
    text = _apply_rules(text)
    if is_cut:
        # The last secret may have lost its end and so its recognisable shape.
        text = text[:-CUT_GUARD_CHARS]
    elif len(text) <= MAX_VALUE_CHARS:
        return text
    # Cut only after redaction: cutting first could leave an unrecognisable half of a secret.
    return text[:MAX_VALUE_CHARS] + TRUNCATED


def _redact_value(value: Any, depth: int) -> Any:
    if depth > MAX_DEPTH:
        return TRUNCATED
    if isinstance(value, str):
        return _redact_string(value, depth)
    if isinstance(value, Mapping):
        return {
            _redact_string(str(key), depth): "[SECRET]"
            if _SENSITIVE_NAME.search(str(key))
            else _redact_value(item, depth + 1)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [_redact_value(item, depth + 1) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)  # JSON has no NaN or Infinity, and PostgreSQL rejects them.
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and _apply_rules(str(value)) != str(value)
    ):
        return _apply_rules(str(value))
    return value


def redact_attributes(attributes: Mapping[str, Any]) -> dict[str, Any]:
    """Return a safe copy; the input is not changed."""
    cleaned: dict[str, Any] = _redact_value(attributes, 0)
    return cleaned
