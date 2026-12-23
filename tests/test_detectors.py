from decimal import Decimal

from agent_flight_recorder.server.detectors import Budget, Step, detect

BUDGET = Budget(max_cost_usd=Decimal("0.10"), max_tokens=1000, max_steps=20)


def tool(index: int, signature: str, name: str = "lookup", failed: bool = False) -> Step:
    return Step(
        span_id=f"s{index}",
        tool_name=name,
        tool_signature=signature,
        failed=failed,
        tokens=0,
        cost_usd=None,
    )


def llm(tokens: int = 0, cost: str = "0") -> Step:
    return Step("llm", None, None, False, tokens, Decimal(cost))


def names(steps: list[Step]) -> list[str]:
    return [finding.detector for finding in detect(steps, BUDGET)]


def test_three_identical_calls_are_a_loop_even_with_model_calls_between() -> None:
    steps = [tool(1, "a"), llm(), tool(2, "a"), llm(), tool(3, "a")]
    [finding] = detect(steps, BUDGET)
    assert finding.detector == "loop"
    assert finding.span_ids == ("s1", "s2", "s3")
    assert "3 times" in finding.message


def test_two_identical_calls_are_a_retry_not_a_loop() -> None:
    assert names([tool(1, "a"), tool(2, "a")]) == []


def test_alternating_calls_are_a_loop() -> None:
    steps = [tool(i, "ab"[i % 2]) for i in range(6)]
    [finding] = detect(steps, BUDGET)
    assert finding.detector == "loop"
    assert len(finding.span_ids) == 6


def test_long_repeat_is_reported_once() -> None:
    assert names([tool(i, "a") for i in range(9)]) == ["loop"]


def test_different_arguments_are_not_a_loop() -> None:
    assert names([tool(i, f"args{i}") for i in range(10)]) == []


def test_calls_without_a_signature_are_never_equal() -> None:
    steps = [Step(f"s{i}", "lookup", None, False, 0, None) for i in range(5)]
    assert names(steps) == []


def test_three_failures_in_a_row_of_one_tool() -> None:
    steps = [
        tool(1, "a", failed=True),
        tool(2, "x", name="other"),
        tool(3, "b", failed=True),
        tool(4, "c", failed=True),
    ]
    [finding] = detect(steps, BUDGET)
    assert finding.detector == "repeated_tool_error"
    assert finding.span_ids == ("s1", "s3", "s4")


def test_success_resets_the_failure_count() -> None:
    steps = [tool(i, str(i), failed=i != 2) for i in range(5)]
    assert names(steps) == []


def test_each_budget_limit_is_reported() -> None:
    assert names([llm(cost="0.11")]) == ["budget_cost"]
    assert names([llm(tokens=1001)]) == ["budget_tokens"]
    assert names([llm() for _ in range(21)]) == ["budget_steps"]


def test_exactly_on_budget_is_allowed() -> None:
    assert names([llm(tokens=1000, cost="0.10")]) == []
