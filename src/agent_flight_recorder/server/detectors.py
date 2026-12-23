"""Rules that spot an agent going wrong, from the ordered steps of one run."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

LOOP_REPEATS = 3
MAX_LOOP_LENGTH = 4
ERROR_STREAK = 3


@dataclass(frozen=True, slots=True)
class Step:
    """One model or tool call, in start order. `tool_name` is None for model calls."""

    span_id: str
    tool_name: str | None
    tool_signature: str | None
    failed: bool
    tokens: int
    cost_usd: Decimal | None


@dataclass(frozen=True, slots=True)
class Budget:
    max_cost_usd: Decimal
    max_tokens: int
    max_steps: int


@dataclass(frozen=True, slots=True)
class Finding:
    detector: str
    message: str
    span_ids: tuple[str, ...]


def detect(steps: Sequence[Step], budget: Budget) -> list[Finding]:
    return [*_loops(steps), *_error_streaks(steps), *_over_budget(steps, budget)]


def _loops(steps: Sequence[Step]) -> list[Finding]:
    """Find a block of 1 to 4 tool calls repeated back to back with identical arguments."""
    calls = [step for step in steps if step.tool_name is not None]
    findings: list[Finding] = []
    reported: set[int] = set()
    for length in range(1, MAX_LOOP_LENGTH + 1):
        start = 0
        while start + length < len(calls):
            end = start + length
            while end < len(calls) and _is_same_call(calls[end], calls[end - length]):
                end += 1
            repeats = (end - start) // length
            covered = range(start, start + repeats * length)
            if repeats >= LOOP_REPEATS and not reported.intersection(covered):
                reported.update(covered)
                tools = " → ".join(str(call.tool_name) for call in calls[start : start + length])
                findings.append(
                    Finding(
                        "loop",
                        f"{tools} repeated {repeats} times with the same arguments",
                        tuple(calls[index].span_id for index in covered),
                    )
                )
            start = max(start + 1, end - length + 1)
    return findings


def _is_same_call(left: Step, right: Step) -> bool:
    return left.tool_signature is not None and left.tool_signature == right.tool_signature


def _error_streaks(steps: Sequence[Step]) -> list[Finding]:
    findings: list[Finding] = []
    for tool in dict.fromkeys(step.tool_name for step in steps if step.tool_name is not None):
        streaks: list[list[str]] = [[]]
        for step in (step for step in steps if step.tool_name == tool):
            if step.failed:
                streaks[-1].append(step.span_id)
            elif streaks[-1]:
                streaks.append([])
        findings.extend(
            Finding(
                "repeated_tool_error", f"{tool} failed {len(streak)} times in a row", tuple(streak)
            )
            for streak in streaks
            if len(streak) >= ERROR_STREAK
        )
    return findings


def _over_budget(steps: Sequence[Step], budget: Budget) -> list[Finding]:
    cost = sum((step.cost_usd or Decimal(0) for step in steps), Decimal(0))
    tokens = sum(step.tokens for step in steps)
    findings = []
    if cost > budget.max_cost_usd:
        findings.append(
            Finding("budget_cost", f"cost ${cost:.4f}, limit ${budget.max_cost_usd}", ())
        )
    if tokens > budget.max_tokens:
        findings.append(Finding("budget_tokens", f"{tokens} tokens, limit {budget.max_tokens}", ()))
    if len(steps) > budget.max_steps:
        findings.append(
            Finding("budget_steps", f"{len(steps)} steps, limit {budget.max_steps}", ())
        )
    return findings
