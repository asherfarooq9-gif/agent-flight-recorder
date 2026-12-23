import json

import pytest
from hypothesis import given
from hypothesis import strategies as st

from agent_flight_recorder.server.redact import redact_attributes, redact_text

# Fake secrets are assembled at run time so secret scanners do not flag this file.
OPENAI_KEY = "sk-" + "a1B2c3D4" * 5
GITHUB_TOKEN = "ghp_" + "a1B2c3D4e5" * 4
AWS_KEY = "AKIA" + "ABCDEFGH23456789"
JWT = ".".join(["eyJ" + "hbGciOiJIUzI1NiJ9", "eyJ" + "zdWIiOiIxMjM0In0", "c2lnbmF0dXJlLXZhbHVl"])
PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----"


@pytest.mark.parametrize(
    ("raw", "label"),
    [
        ("jane.doe+x@example.co.uk", "EMAIL"),
        ("4111 1111 1111 1111", "CARD"),
        ("4111-1111-1111-1111", "CARD"),
        ("+1 (415) 555-2671", "PHONE"),
        ("415-555-2671", "PHONE"),
        ("+442071838750", "PHONE"),
        ("078-05-1120", "SSN"),
        (OPENAI_KEY, "SECRET"),
        (GITHUB_TOKEN, "SECRET"),
        (AWS_KEY, "SECRET"),
        (JWT, "SECRET"),
        (PEM, "SECRET"),
        ("Bearer abcdef1234567890", "SECRET"),
        ("password=hunter2!", "SECRET"),
        ("postgres://app:s3cr3tpw@db/x", "SECRET"),
    ],
)
def test_sensitive_value_is_replaced_by_its_label(raw: str, label: str) -> None:
    assert redact_text(f"before {raw} after") != f"before {raw} after"
    cleaned = redact_text(f"before {raw} after")
    assert raw not in cleaned
    assert f"[{label}]" in cleaned
    assert cleaned.startswith("before ")
    assert cleaned.endswith(" after")


@pytest.mark.parametrize(
    "harmless",
    [
        "order A-10293 total 41.50",
        "4111 1111 1111 1112",  # fails the Luhn check, so not a card number
        "2026-12-24T10:00:00Z",
        "token count 1200",
        "trace 0af7651916cd43dd8448eb211c80319c",
    ],
)
def test_harmless_text_is_unchanged(harmless: str) -> None:
    assert redact_text(harmless) == harmless


def test_sensitive_attribute_names_hide_the_whole_value() -> None:
    cleaned = redact_attributes({"http.request.header.authorization": "Basic Zm9v", "apiKey": "x"})
    assert cleaned == {"http.request.header.authorization": "[SECRET]", "apiKey": "[SECRET]"}


def test_token_counts_are_not_mistaken_for_secrets() -> None:
    attributes = {"gen_ai.usage.input_tokens": 12, "gen_ai.request.max_tokens": 50}
    assert redact_attributes(attributes) == attributes


def test_json_encoded_arguments_are_redacted_by_inner_key() -> None:
    raw = json.dumps({"user": {"password": "correct horse"}, "order": "A-1"})
    cleaned = redact_attributes({"gen_ai.tool.call.arguments": raw})
    assert json.loads(cleaned["gen_ai.tool.call.arguments"]) == {
        "user": {"password": "[SECRET]"},
        "order": "A-1",
    }


def test_nested_values_keys_and_numbers_are_redacted() -> None:
    cleaned = redact_attributes({"a": [{"x@example.com": 4111111111111111}]})
    assert cleaned == {"a": [{"[EMAIL]": "[CARD]"}]}


def test_secret_crossing_the_length_limit_is_not_half_kept() -> None:
    text = "x" * 8180 + " " + OPENAI_KEY
    assert "sk-" not in redact_attributes({"a": text})["a"]


def test_values_postgres_cannot_store_are_made_safe() -> None:
    cleaned = redact_attributes({"nul": "a\x00b", "nan": float("nan"), "inf": float("inf")})
    assert cleaned == {"nul": "ab", "nan": "nan", "inf": "inf"}


def test_deeply_nested_json_is_not_a_crash() -> None:
    assert redact_attributes({"a": "[" * 50_000})["a"].startswith("[")


@given(st.text(max_size=300))
def test_redaction_is_idempotent(text: str) -> None:
    once = redact_text(text)
    assert redact_text(once) == once


@given(st.text(alphabet=st.characters(max_codepoint=0x2FF), max_size=60))
def test_email_never_survives_any_surrounding_text(noise: str) -> None:
    assert "jane@example.com" not in redact_text(f"{noise} jane@example.com {noise}")
