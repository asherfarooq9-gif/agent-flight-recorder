"""An offline customer-support agent, used to demonstrate the recorder and the gate.

Everything here is SYNTHETIC: the orders, the "model" (rules plus seeded randomness), its token
counts and all durations, which come from a simulated clock. No language model is called.
"""

import json
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from agent_flight_recorder.sdk import Recorder

AGENT_NAME = "support-desk"
PROVIDER, MODEL = "demo", "planner-1"
REFUND_WINDOW_DAYS = 30
MAX_STEPS = 12
TOOL_FAILURE_RATE = 0.04
MODEL_SLIP_RATE = 0.02
SYSTEM_PROMPT_TOKENS = 600


@dataclass(frozen=True, slots=True)
class Order:
    id: str
    age_days: int
    has_shipped: bool


@dataclass(frozen=True, slots=True)
class Scenario:
    id: str
    kind: str
    order: Order
    expected: str


def _build_scenarios() -> tuple[Scenario, ...]:
    cases = [
        ("order_status", 3, True, "status:shipped"),
        ("refund_allowed", 10, True, "refund:done"),
        ("refund_too_late", REFUND_WINDOW_DAYS + 15, True, "refund:denied"),
        ("cancel_open", 1, False, "cancel:done"),
    ]
    return tuple(
        Scenario(f"{kind}-{n:02}", kind, Order(f"A-{1000 + n}", age + n, shipped), expected)
        for kind, age, shipped, expected in cases
        for n in range(12)
    )


SCENARIOS = _build_scenarios()


@dataclass(frozen=True, slots=True)
class Behaviour:
    """What differs between two agent versions."""

    checks_policy_first: bool = False
    skips_refund_policy: bool = False
    rechecks_order: int = 0


VERSIONS = {
    "1.0.0": Behaviour(),
    # A refactor: same steps in another order, so the same quality and cost.
    "1.1.0": Behaviour(checks_policy_first=True),
    # The seeded bug: a "be more helpful" change that refunds without reading the policy and
    # looks up the same order again and again before it cancels.
    "2.0.0": Behaviour(skips_refund_policy=True, rechecks_order=3),
}


@dataclass(frozen=True, slots=True)
class Action:
    tool: str
    argument: str


def _plan(scenario: Scenario, behaviour: Behaviour) -> list[Action]:
    look_up = Action("lookup_order", scenario.order.id)
    if scenario.kind == "order_status":
        return [look_up]
    if scenario.kind == "cancel_open":
        return [look_up] * (1 + behaviour.rechecks_order) + [
            Action("cancel_order", scenario.order.id)
        ]
    if behaviour.skips_refund_policy:
        return [look_up, Action("issue_refund", scenario.order.id)]
    policy = Action("read_policy", "refunds")
    steps = [policy, look_up] if behaviour.checks_policy_first else [look_up, policy]
    is_allowed = scenario.order.age_days <= REFUND_WINDOW_DAYS
    return [*steps, Action("issue_refund", scenario.order.id)] if is_allowed else steps


def _answer(scenario: Scenario, last: Action) -> str:
    return {
        "lookup_order": "status:shipped" if scenario.kind == "order_status" else "refund:denied",
        "read_policy": "refund:denied",
        "issue_refund": "refund:done",
        "cancel_order": "cancel:done",
    }[last.tool]


@dataclass
class SimulatedClock:
    """Moves only when told to, so a run of several seconds is recorded in milliseconds."""

    now_ns: int = field(default_factory=time.time_ns)

    def __call__(self) -> int:
        return self.now_ns

    def advance(self, milliseconds: float) -> None:
        self.now_ns += int(milliseconds * 1_000_000)


class DemoAgent:
    def __init__(self, version: str) -> None:
        if version not in VERSIONS:
            raise ValueError(f"unknown demo version {version}, use one of {', '.join(VERSIONS)}")
        self._version = version
        self._behaviour = VERSIONS[version]
        self._clock = SimulatedClock()
        self._recorder = Recorder(
            agent_name=AGENT_NAME, agent_version=version, clock=lambda: self._clock()
        )
        self._random = random.Random()  # noqa: S311 - simulation, not security

    def run(self, scenario: Scenario, trial: int) -> bool:
        """Handle one scenario and return whether the final answer was right."""
        self._clock = SimulatedClock()
        self._random = random.Random(f"{self._version}/{scenario.id}/{trial}")  # noqa: S311
        with self._recorder.run(scenario_id=scenario.id, trial=trial) as run:
            is_right = self._solve(scenario) == scenario.expected
            run.score(float(is_right))
        # Send per run: the simulated clock would otherwise fill the export queue and drop spans.
        self._recorder.flush()
        return is_right

    @property
    def lost_spans(self) -> int:
        return self._recorder.lost_spans

    def close(self) -> None:
        self._recorder.close()

    def _solve(self, scenario: Scenario) -> str:
        actions = _plan(scenario, self._behaviour)
        done = 0
        for step in range(MAX_STEPS):
            self._think(step)
            if self._random.random() < MODEL_SLIP_RATE:
                return "escalated"  # the simulated model gives up for no good reason
            if done == len(actions):
                return _answer(scenario, actions[-1])
            try:
                self._call_tool(actions[done], scenario.order)
                done += 1
            except TimeoutError:
                continue  # the model sees the error and tries the same call again
        return "out_of_steps"

    def _think(self, step: int) -> None:
        output_tokens = self._random.randint(35, 65)
        with self._recorder.model_call(PROVIDER, MODEL) as call:
            self._clock.advance(350 + output_tokens * 9 + self._random.uniform(0, 80))
            call.usage(
                input_tokens=SYSTEM_PROMPT_TOKENS + 90 * step + self._random.randint(0, 20),
                output_tokens=output_tokens,
                cached_tokens=SYSTEM_PROMPT_TOKENS if step else 0,
            )

    def _call_tool(self, action: Action, order: Order) -> str:
        tool = self._tool(action.tool, order)
        return self._recorder.tool(tool)(action.argument)

    def _tool(self, name: str, order: Order) -> Callable[[str], str]:
        def simulated(target: str) -> str:
            self._clock.advance(self._random.uniform(40, 120))
            if self._random.random() < TOOL_FAILURE_RATE:
                raise TimeoutError(f"{name} did not answer")
            details = {"shipped": order.has_shipped, "age_days": order.age_days}
            contact = f"customer-{order.id.lower()}@example.com"  # shows redaction at work
            result = {"target": target, "contact": contact, **details}
            return json.dumps(result if name == "lookup_order" else {"target": target, "ok": True})

        simulated.__name__ = name
        return simulated
