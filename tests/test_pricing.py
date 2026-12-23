import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from agent_flight_recorder.server.pricing import PriceTable, Usage

TABLE = {
    "versions": [
        {
            "version": "2026-06",
            "effective_from": "2026-06-01T00:00:00Z",
            "models": {"acme/m1": {"input": "2.00", "cached_input": "0.50", "output": "8.00"}},
        },
        {
            "version": "2026-01",
            "effective_from": "2026-01-01T00:00:00Z",
            "models": {"acme/m1": {"input": "4.00", "cached_input": "1.00", "output": "10.00"}},
        },
    ]
}


@pytest.fixture
def prices(tmp_path: Path) -> PriceTable:
    path = tmp_path / "prices.json"
    path.write_text(json.dumps(TABLE), encoding="utf-8")
    return PriceTable.load(path)


def test_cost_uses_the_price_in_force_when_the_call_happened(prices: PriceTable) -> None:
    usage = Usage(input_tokens=1_000_000, output_tokens=0, cached_tokens=0)
    before = prices.cost("acme/m1", usage, datetime(2026, 5, 31, tzinfo=UTC))
    after = prices.cost("acme/m1", usage, datetime(2026, 6, 1, tzinfo=UTC))
    assert before == (Decimal("4"), "2026-01")
    assert after == (Decimal("2"), "2026-06")


def test_cached_tokens_are_part_of_input_and_cheaper(prices: PriceTable) -> None:
    usage = Usage(input_tokens=1_000_000, output_tokens=100_000, cached_tokens=400_000)
    cost, _ = prices.cost("acme/m1", usage, datetime(2026, 7, 1, tzinfo=UTC)) or (None, None)
    assert cost == Decimal("0.6") * 2 + Decimal("0.4") * Decimal("0.5") + Decimal("0.8")


def test_more_cached_than_input_never_gives_a_negative_cost(prices: PriceTable) -> None:
    usage = Usage(input_tokens=10, output_tokens=0, cached_tokens=1_000_000)
    result = prices.cost("acme/m1", usage, datetime(2026, 7, 1, tzinfo=UTC))
    assert result is not None
    assert result[0] == Decimal(10) * Decimal("0.50") / 1_000_000


def test_unknown_model_or_date_is_unpriced_not_free(prices: PriceTable) -> None:
    usage = Usage(1, 1, 0)
    assert prices.cost("acme/nope", usage, datetime(2026, 7, 1, tzinfo=UTC)) is None
    assert prices.cost("acme/m1", usage, datetime(2025, 7, 1, tzinfo=UTC)) is None


def test_bad_price_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "prices.json"
    path.write_text('{"versions": []}', encoding="utf-8")
    with pytest.raises(ValueError, match="prices"):
        PriceTable.load(path)


def test_packaged_table_loads() -> None:
    assert PriceTable.load(None).versions
