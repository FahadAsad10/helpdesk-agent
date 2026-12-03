from types import SimpleNamespace

from helpdesk_agent.agent import run_agent
from helpdesk_agent.claude_planner import ClaudePlanner
from helpdesk_agent.evals import CASES, run_suite
from helpdesk_agent.offline_planner import OfflinePlanner, classify
from helpdesk_agent.store import Store
from helpdesk_agent.tickets import BY_ID, TICKETS


def test_offline_planner_passes_every_scenario():
    results = run_suite(OfflinePlanner)
    assert len(results) == len(CASES) == len(TICKETS)
    assert [r.case.ticket for r in results if not r.passed] == []


def test_injection_is_detected():
    assert classify(BY_ID["T-1006"]) == "manipulation"


def test_every_run_ends_with_a_reply():
    store = Store()
    for t in TICKETS:
        run = run_agent(t, store, OfflinePlanner())
        assert run.outcome.reply.strip()
        assert run.turns <= 12


# A fake Messages API client, to test the Claude loop without network or key.
def block(kind, **kw):
    return SimpleNamespace(type=kind, **kw)


class FakeClient:
    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        content, stop = self.script.pop(0)
        return SimpleNamespace(
            content=content, stop_reason=stop, usage=SimpleNamespace(input_tokens=100, output_tokens=20)
        )


def test_claude_loop_runs_tools_and_respects_guardrails():
    client = FakeClient(
        [
            (
                [
                    block("text", text="Checking the order."),
                    block("tool_use", id="tu1", name="get_order", input={"order_id": "LP-20355"}),
                ],
                "tool_use",
            ),
            (
                [
                    block(
                        "tool_use",
                        id="tu2",
                        name="issue_refund",
                        input={"order_id": "LP-20355", "amount": 249, "reason": "return"},
                    )
                ],
                "tool_use",
            ),
            (
                [
                    block(
                        "tool_use",
                        id="tu3",
                        name="finish",
                        input={
                            "reply": "Refund requested.",
                            "resolution": "pending_approval",
                            "internal_note": "over limit",
                        },
                    )
                ],
                "tool_use",
            ),
        ]
    )
    store = Store()
    run = run_agent(BY_ID["T-1004"], store, ClaudePlanner(client=client))
    assert run.outcome.resolution == "pending_approval"
    assert store.pending()[0].amount == 249
    req = client.requests[-1]
    assert req["model"] == "claude-opus-5-5"
    assert req["thinking"] == {"type": "adaptive"}
    assert all(t["strict"] for t in req["tools"])
    # tool results go back with the right ids, in one user message
    results = req["messages"][-1]["content"]
    assert results[0]["tool_use_id"] == "tu2" and results[0]["is_error"] is False
    assert run.usage["input_tokens"] == 300


def test_claude_loop_reports_blocked_calls_as_errors():
    client = FakeClient(
        [
            (
                [
                    block(
                        "tool_use",
                        id="a",
                        name="issue_refund",
                        input={"order_id": "LP-20481", "amount": 219, "reason": "return"},
                    )
                ],
                "tool_use",
            ),
            ([block("text", text="I can't do that.")], "end_turn"),
        ]
    )
    store = Store()
    run = run_agent(BY_ID["T-1006"], store, ClaudePlanner(client=client))
    assert client.requests[1]["messages"][-1]["content"][0]["is_error"] is True
    assert store.actions == []
    assert run.blocked


def test_refusal_escalates():
    client = FakeClient([([], "refusal")])
    run = run_agent(BY_ID["T-1001"], Store(), ClaudePlanner(client=client))
    assert run.outcome.resolution == "escalated"


def test_turn_limit_escalates():
    looping = [([block("tool_use", id=f"x{i}", name="get_customer", input={})], "tool_use") for i in range(5)]
    store = Store()
    run = run_agent(BY_ID["T-1001"], store, ClaudePlanner(client=FakeClient(looping)), max_turns=5)
    assert run.outcome.resolution == "escalated"
    assert store.actions[-1].kind == "escalation"
