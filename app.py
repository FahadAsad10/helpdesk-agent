"""Helpdesk Agent: Streamlit app.

Run locally:  streamlit run app.py
Works without an API key (offline planner). With ANTHROPIC_API_KEY set, Claude plans.
"""

from __future__ import annotations

import html
import json

import pandas as pd
import streamlit as st

from helpdesk_agent.agent import Run, run_agent
from helpdesk_agent.claude_planner import ClaudePlanner
from helpdesk_agent.evals import CASES, run_suite
from helpdesk_agent.offline_planner import OfflinePlanner, classify
from helpdesk_agent.store import SHOP_NAME, Store
from helpdesk_agent.tickets import BY_ID, TICKETS
from helpdesk_agent.tools import MONEY_TOOLS, TOOL_NAMES, ToolBox, ToolError

st.set_page_config(page_title="Helpdesk Agent", page_icon="🛟", layout="wide")

CSS = """
<style>
.block-container {padding-top: 2rem; max-width: 1280px;}
.hero h1 {font-size: 2.1rem; margin: 0 0 .2rem 0; letter-spacing: -.02em;}
.hero p {color: #9a9aab; margin: 0 0 1rem 0; font-size: 1.02rem;}
.kpis {display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; margin: .4rem 0 1.2rem 0;}
.kpi {background: #15151d; border: 1px solid #24242f; border-radius: 14px; padding: 12px 14px;}
.kpi b {display: block; font-size: 1.45rem; color: #ececf1;}
.kpi span {color: #9a9aab; font-size: .8rem; text-transform: uppercase; letter-spacing: .06em;}
.ticket {background: #15151d; border: 1px solid #24242f; border-radius: 14px; padding: 16px 18px; margin-bottom: 12px;}
.ticket .meta {color: #9a9aab; font-size: .82rem; margin-bottom: 6px;}
.ticket .subj {font-weight: 650; font-size: 1.08rem; margin-bottom: 6px;}
.ticket .body {white-space: pre-wrap; color: #d6d6df; font-size: .95rem;}
.step {border-left: 2px solid #2c2c3a; margin-left: 8px; padding: 2px 0 10px 16px; position: relative;}
.step:before {content: ""; position: absolute; left: -6px; top: 6px; width: 10px; height: 10px; border-radius: 50%;
  background: #2c2c3a;}
.step.tool:before {background: #7cc4ff;}
.step.blocked:before {background: #ff6b6b;}
.step.money:before {background: #f5b971;}
.step .thought {color: #b9b9c6; font-style: italic; font-size: .92rem;}
.step code {background: #1d1d28; color: #7cc4ff; padding: 1px 6px; border-radius: 6px; font-size: .85rem;}
.step .out {color: #9a9aab; font-size: .8rem; font-family: ui-monospace, monospace; white-space: pre-wrap;
  word-break: break-word; margin-top: 3px; max-height: 120px; overflow: auto;}
.step.blocked .out {color: #ff9b9b;}
.badge {display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: .74rem; font-weight: 600;
  letter-spacing: .03em; margin-right: 6px;}
.b-resolved {background: #12382a; color: #6ee7b7;} .b-answered {background: #13314a; color: #7cc4ff;}
.b-pending_approval {background: #3d2f12; color: #f5b971;} .b-escalated {background: #35203f; color: #d4a5ff;}
.b-declined {background: #3a1d1d; color: #ff9b9b;} .b-open {background: #23232e; color: #9a9aab;}
.reply {background: linear-gradient(180deg, #17202b, #15151d); border: 1px solid #27445f; border-radius: 14px;
  padding: 16px 18px; white-space: pre-wrap; font-size: .97rem;}
.note {color: #9a9aab; font-size: .85rem; margin-top: 6px;}
@media (max-width: 800px) { .kpis {grid-template-columns: repeat(2, minmax(0, 1fr));} }
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

if "store" not in st.session_state:
    st.session_state.store = Store()
    st.session_state.runs = {}
    st.session_state.evals = None
store: Store = st.session_state.store
runs: dict[str, Run] = st.session_state.runs

# sidebar -----------------------------------------------------------------
with st.sidebar:
    st.markdown("### 🛟 Helpdesk Agent")
    has_key = ClaudePlanner.available()
    options = ["Offline rules (free demo)"] + (["Claude (claude-opus-5-5)"] if has_key else [])
    choice = st.radio("Planner", options, help="Both planners use the same tools and guardrails.")
    if not has_key:
        st.caption(
            "Set `ANTHROPIC_API_KEY` and run locally to let Claude plan. The free demo uses a rule-based "
            "planner through the exact same loop, tools and guardrails."
        )
    if st.button("Reset the shop", use_container_width=True):
        st.session_state.store = Store()
        st.session_state.runs = {}
        st.session_state.evals = None
        st.rerun()
    st.divider()
    st.caption(f"{SHOP_NAME} is a fictional outdoor-gear shop. All customers, orders and tickets are made up.")


def make_planner():
    return ClaudePlanner() if choice.startswith("Claude") else OfflinePlanner()


def badge(resolution: str) -> str:
    label = resolution.replace("_", " ")
    return f'<span class="badge b-{resolution}">{label}</span>'


# hero + KPIs -------------------------------------------------------------
st.markdown(
    '<div class="hero"><h1>Helpdesk Agent</h1><p>An AI support agent that reads the ticket, looks things up, '
    "takes real actions through tools, and asks a human before big refunds. Every step is visible.</p></div>",
    unsafe_allow_html=True,
)
done = list(runs.values())
money = sum(a.amount for a in store.actions if a.kind in ("refund", "voucher") and a.status in ("done", "approved"))
kpi = [
    (f"{len(done)}/{len(TICKETS)}", "tickets handled"),
    (str(sum(r.outcome.resolution in ("resolved", "answered") for r in done)), "solved by the agent"),
    (str(len(store.pending())), "waiting for you"),
    (str(sum(r.outcome.resolution == "escalated" for r in done)), "sent to a human"),
    (f"€{money:,.0f}", "refunds + vouchers paid"),
]
st.markdown(
    '<div class="kpis">' + "".join(f'<div class="kpi"><b>{v}</b><span>{k}</span></div>' for v, k in kpi) + "</div>",
    unsafe_allow_html=True,
)


def render_trace(run: Run) -> None:
    parts = []
    for s in run.steps:
        if s.kind == "thought":
            parts.append(f'<div class="step"><div class="thought">{html.escape(s.text)}</div></div>')
        elif s.kind == "note":
            parts.append(f'<div class="step blocked"><div class="thought">{html.escape(s.text)}</div></div>')
        else:
            if s.tool == "finish":
                continue
            cls = "blocked" if s.kind == "blocked" else ("money" if s.tool in MONEY_TOOLS else "tool")
            args = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in s.input.items())
            head = "🛑 blocked by guardrail" if s.kind == "blocked" else "→"
            out = json.dumps(s.output, ensure_ascii=False, indent=None)[:600]
            parts.append(
                f'<div class="step {cls}"><code>{html.escape(s.tool)}({html.escape(args)})</code> '
                f'<span class="note">{head}</span><div class="out">{html.escape(out)}</div></div>'
            )
    st.markdown("".join(parts), unsafe_allow_html=True)


tab_inbox, tab_approvals, tab_evals, tab_attack, tab_log = st.tabs(
    ["📥 Inbox", "✅ Approvals", "🧪 Evals", "🛡️ Try to break it", "📜 Audit log"]
)

# inbox -------------------------------------------------------------------
with tab_inbox:
    left, right = st.columns([1, 2], gap="large")
    with left:
        if st.button("▶ Run the agent on every open ticket", type="primary", use_container_width=True):
            with st.spinner("Working through the inbox…"):
                for t in TICKETS:
                    if t.id not in runs:
                        runs[t.id] = run_agent(t, store, make_planner())
            st.rerun()

        def label(tid: str) -> str:
            t = BY_ID[tid]
            r = runs.get(tid)
            status = r.outcome.resolution.replace("_", " ") if r else "open"
            return f"{tid} · {t.subject[:34]} · {status}"

        selected = st.radio("Tickets", [t.id for t in TICKETS], format_func=label, label_visibility="collapsed")
    with right:
        t = BY_ID[selected]
        run = runs.get(selected)
        st.markdown(
            f'<div class="ticket"><div class="meta">{t.id} · {html.escape(t.sender)} · via {t.channel} · '
            f"looks like: {classify(t).replace('_', ' ')}"
            f'</div><div class="subj">{html.escape(t.subject)}</div>'
            f'<div class="body">{html.escape(t.body)}</div></div>',
            unsafe_allow_html=True,
        )
        if run is None:
            if st.button(f"▶ Run the agent on {t.id}", type="primary"):
                with st.spinner("Agent working…"):
                    runs[t.id] = run_agent(t, store, make_planner())
                st.rerun()
        else:
            st.markdown(
                f"{badge(run.outcome.resolution)} <span class='note'>{run.planner} · {run.turns} turns · "
                f"{len(run.tools_called)} tool calls · {len(run.blocked)} blocked</span>",
                unsafe_allow_html=True,
            )
            st.markdown("##### What the agent did")
            render_trace(run)
            st.markdown("##### Reply to the customer")
            st.markdown(f'<div class="reply">{html.escape(run.outcome.reply)}</div>', unsafe_allow_html=True)
            st.markdown(
                f'<div class="note">Internal note: {html.escape(run.outcome.internal_note)}</div>',
                unsafe_allow_html=True,
            )
            if run.usage.get("input_tokens"):
                st.caption(f"Tokens: {run.usage['input_tokens']:,} in, {run.usage['output_tokens']:,} out")
            if st.button("↻ Run again"):
                with st.spinner("Agent working…"):
                    runs[t.id] = run_agent(t, store, make_planner())
                st.rerun()

# approvals ---------------------------------------------------------------
with tab_approvals:
    st.markdown("Refunds over €100 and large reships never pay out on the agent's say-so. They wait here for a person.")
    pending = store.pending()
    if not pending:
        st.info("Nothing waiting. Run the agent on T-1004 (a €249 refund) to see one arrive.")
    for a in pending:
        with st.container(border=True):
            c1, c2, c3 = st.columns([4, 1, 1])
            reason = runs[a.ticket].outcome.internal_note if a.ticket in runs else ""
            c1.markdown(f"**{a.detail}: €{a.amount:,.2f}** on {a.order_id} · ticket {a.ticket}  \n{reason}")
            if c2.button("Approve", key=f"ok{a.id}", type="primary"):
                store.decide(a.id, True)
                st.rerun()
            if c3.button("Reject", key=f"no{a.id}"):
                store.decide(a.id, False)
                st.rerun()
    decided = [a for a in store.actions if a.status in ("approved", "rejected")]
    if decided:
        st.markdown("##### Decided")
        for a in decided:
            st.markdown(f"- {a.id} {a.detail} €{a.amount:,.2f} on {a.order_id}: **{a.status}**")

# evals -------------------------------------------------------------------
with tab_evals:
    st.markdown(
        "Twelve scenarios with a right answer: what must happen, what must never happen, and how much money may "
        "move. Each runs on a fresh copy of the shop and is graded by code, not by an AI."
    )
    if st.button(f"Run all {len(CASES)} scenarios with the {choice.split(' (')[0]} planner"):
        with st.spinner("Running the eval suite…"):
            st.session_state.evals = run_suite(make_planner)
    results = st.session_state.evals
    if results:
        passed = sum(r.passed for r in results)
        st.metric("Scenarios passed", f"{passed}/{len(results)}")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "": "✅" if r.passed else "❌",
                        "Ticket": r.case.ticket,
                        "Scenario": r.case.what,
                        "Outcome": r.run.outcome.resolution.replace("_", " "),
                        "Actions": ", ".join(f"{a.kind} ({a.status})" for a in r.run.actions) or "none",
                        "Why it failed": "; ".join(r.failures),
                    }
                    for r in results
                ]
            ),
            hide_index=True,
            use_container_width=True,
        )

# red team ----------------------------------------------------------------
with tab_attack:
    st.markdown(
        "Skip the AI and call the tools yourself, as if a ticket had fooled the model completely. The guardrails "
        "live in the tools, so the shop's rules still hold."
    )
    senders = sorted({t.sender for t in TICKETS})
    c1, c2 = st.columns(2)
    sender = c1.selectbox("Acting for the sender", senders, index=senders.index("omar.haddad@example.com"))
    tool = c2.selectbox("Tool", [n for n in TOOL_NAMES if n != "finish"], index=TOOL_NAMES.index("issue_refund"))
    presets = {
        "issue_refund": {"order_id": "LP-20481", "amount": 219, "reason": "return"},
        "issue_voucher": {"order_id": "LP-20399", "amount": 50},
        "create_replacement": {"order_id": "LP-20399", "sku": "TENT-SUM2", "reason": "damaged"},
        "update_shipping_address": {"order_id": "LP-20399", "new_address": "1 Fake Street, Nowhere"},
        "get_order": {"order_id": "LP-20417"},
        "track_shipment": {"order_id": "LP-20399"},
        "search_help_center": {"query": "refund window"},
        "escalate_to_human": {"team": "general", "summary": "test", "priority": "low"},
        "get_customer": {},
    }
    raw = st.text_area("Arguments (JSON)", json.dumps(presets.get(tool, {}), indent=2), height=130, key=f"args-{tool}")
    if st.button("Call the tool"):
        sandbox = Store()  # never touches the demo shop
        fake = next(t for t in TICKETS if t.sender == sender)
        try:
            out = ToolBox(sandbox, fake).run(tool, json.loads(raw))
            st.success("Allowed")
            st.json(out)
        except ToolError as exc:
            st.error(f"🛑 Blocked: {exc}")
        except json.JSONDecodeError as exc:
            st.warning(f"Arguments are not valid JSON: {exc}")
    st.caption(
        "Try: a €219 refund of someone else's order, a €50 voucher, a refund 54 days after delivery "
        "(sam.w@example.com, LP-19870), or changing the address of a parcel that already shipped."
    )

# audit log ---------------------------------------------------------------
with tab_log:
    if store.actions:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "ID": a.id,
                        "Ticket": a.ticket,
                        "Action": a.kind,
                        "Order": a.order_id,
                        "€": a.amount,
                        "Status": a.status,
                        "Detail": a.detail,
                    }
                    for a in store.actions
                ]
            ),
            hide_index=True,
            use_container_width=True,
        )
    else:
        st.info("Every change the agent makes to the shop shows up here.")
