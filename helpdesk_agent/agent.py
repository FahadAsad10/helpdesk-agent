"""The agent loop.

A planner (Claude, or the offline planner used by the free demo) proposes tool calls.
The loop runs them through the ToolBox guardrails, feeds the results back, and records
every step so a person can see exactly what happened and why.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol

from .store import Action, Store
from .tickets import Ticket
from .tools import Outcome, ToolBox, ToolError

MAX_TURNS = 12


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class Decision:
    thought: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    final_text: str | None = None  # model stopped without calling finish


@dataclass
class Step:
    kind: str  # thought, tool, blocked, note
    text: str = ""
    tool: str = ""
    input: dict[str, Any] = field(default_factory=dict)
    output: dict[str, Any] = field(default_factory=dict)


@dataclass
class Run:
    ticket: Ticket
    planner: str
    steps: list[Step]
    outcome: Outcome
    actions: list[Action]
    blocked: list[str]
    turns: int
    usage: dict[str, int] = field(default_factory=dict)

    @property
    def tools_called(self) -> list[str]:
        return [s.tool for s in self.steps if s.kind in ("tool", "blocked")]


class Planner(Protocol):
    name: str

    def begin(self, ticket: Ticket) -> None: ...

    def decide(self, results: list[tuple[ToolCall, dict[str, Any], bool]]) -> Decision: ...


def run_agent(ticket: Ticket, store: Store, planner: Planner, max_turns: int = MAX_TURNS) -> Run:
    box = ToolBox(store, ticket)
    steps: list[Step] = []
    first_action = len(store.actions)
    planner.begin(ticket)
    results: list[tuple[ToolCall, dict[str, Any], bool]] = []
    turns = 0
    while box.finished is None and turns < max_turns:
        turns += 1
        decision = planner.decide(results)
        if decision.thought:
            steps.append(Step("thought", text=decision.thought))
        if not decision.calls:
            text = (decision.final_text or "").strip()
            box.finished = Outcome(
                text or "Thanks for your message. A member of our team will get back to you shortly.",
                "escalated" if not text else "answered",
                "Model ended without calling finish.",
            )
            break
        results = []
        for call in decision.calls:
            try:
                output = box.run(call.name, call.input)
                steps.append(Step("tool", tool=call.name, input=call.input, output=output))
                results.append((call, output, True))
            except ToolError as exc:
                output = {"error": str(exc)}
                steps.append(Step("blocked", tool=call.name, input=call.input, output=output))
                results.append((call, output, False))
    if box.finished is None:
        box.run(
            "escalate_to_human",
            {"team": "general", "summary": "Agent hit its step limit.", "priority": "normal"},
        )
        box.finished = Outcome(
            "Thanks for your patience. I've passed this to a colleague who will reply today.",
            "escalated",
            f"Stopped after {max_turns} turns.",
        )
        steps.append(Step("note", text=f"Step limit of {max_turns} reached; escalated to a human."))
    usage = getattr(planner, "usage", {})
    return Run(
        ticket,
        planner.name,
        steps,
        box.finished,
        store.actions[first_action:],
        box.blocked,
        turns,
        dict(usage),
    )


def as_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)
