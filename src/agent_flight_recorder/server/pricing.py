"""Cost of a model call, from a dated price table so old runs keep their old price."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from importlib import resources
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, Field

PER_MILLION = Decimal(1_000_000)


@dataclass(frozen=True, slots=True)
class Usage:
    """None means "not reported". `cached_tokens` is included in `input_tokens` (OTel rule)."""

    input_tokens: int | None
    output_tokens: int | None
    cached_tokens: int | None


class ModelPrice(BaseModel):
    """US dollars per million tokens."""

    input: Decimal = Field(ge=0)
    cached_input: Decimal = Field(ge=0)
    output: Decimal = Field(ge=0)


class PriceVersion(BaseModel):
    version: str = Field(min_length=1)
    effective_from: AwareDatetime
    models: dict[str, ModelPrice]


class PriceTable(BaseModel):
    versions: list[PriceVersion] = Field(min_length=1)

    @classmethod
    def load(cls, path: Path | None) -> "PriceTable":
        """Read `path`, or the packaged demo table when it is None."""
        source = path or resources.files("agent_flight_recorder.server") / "prices.json"
        try:
            table = cls.model_validate_json(source.read_text(encoding="utf-8"))
        except ValueError as error:
            raise ValueError(f"invalid prices file {source}: {error}") from error
        newest_first = sorted(table.versions, key=lambda item: item.effective_from, reverse=True)
        return cls(versions=newest_first)

    def cost(self, model: str, usage: Usage, at: datetime) -> tuple[Decimal, str] | None:
        """Return (dollars, price version), or None when it cannot be known. Unknown is not free.

        `model` is "provider/model".
        """
        if usage.input_tokens is None or usage.output_tokens is None:
            return None
        current = next((item for item in self.versions if item.effective_from <= at), None)
        price = current.models.get(model) if current else None
        if current is None or price is None:
            return None
        cached = min(usage.cached_tokens or 0, usage.input_tokens)
        dollars = (
            (usage.input_tokens - cached) * price.input
            + cached * price.cached_input
            + usage.output_tokens * price.output
        ) / PER_MILLION
        return dollars, current.version
