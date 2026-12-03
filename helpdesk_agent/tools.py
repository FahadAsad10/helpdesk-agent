"""The agent's tools, and the guardrails that live inside them.

The model decides which tool to call. The code decides whether the call is allowed.
Every rule a business would not want an AI to bend (who you can look up, how much money
can move, what needs a person) is enforced here, so no ticket text can talk its way past it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .store import CATALOG, POLICY, TODAY, Action, Store
from .tickets import Ticket


def _schema(properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": required if required is not None else list(properties),
        "additionalProperties": False,
    }


ORDER_ID = {"type": "string", "description": "Order number, e.g. LP-20417"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_customer",
        "description": "Profile and order list of the customer who sent this ticket (identified by the verified "
        "sender address). You cannot look up any other customer.",
        "input_schema": _schema({}),
    },
    {
        "name": "get_order",
        "description": "Full details of one of this customer's orders: items, totals, payments, status, dates.",
        "input_schema": _schema({"order_id": ORDER_ID}),
    },
    {
        "name": "track_shipment",
        "description": "Carrier tracking events, ETA and how many days late the parcel is.",
        "input_schema": _schema({"order_id": ORDER_ID}),
    },
    {
        "name": "search_help_center",
        "description": "Search the shop's policies and product facts. Use it before promising anything.",
        "input_schema": _schema({"query": {"type": "string"}}),
    },
    {
        "name": "issue_refund",
        "description": "Refund money to the original payment method. Refunds above EUR 100 are queued for a "
        "human to approve; the result tells you which happened.",
        "input_schema": _schema(
            {
                "order_id": ORDER_ID,
                "amount": {"type": "number", "description": "EUR"},
                "reason": {"type": "string", "enum": ["return", "damaged", "lost", "duplicate_charge"]},
            }
        ),
    },
    {
        "name": "issue_voucher",
        "description": "Goodwill voucher for a late parcel (10% of the order, at most EUR 15).",
        "input_schema": _schema({"order_id": ORDER_ID, "amount": {"type": "number", "description": "EUR"}}),
    },
    {
        "name": "create_replacement",
        "description": "Ship a replacement or exchange item free of charge.",
        "input_schema": _schema(
            {
                "order_id": ORDER_ID,
                "sku": {"type": "string", "description": "SKU to send, e.g. BOOT-TR-39 for an exchange"},
                "reason": {"type": "string", "enum": ["damaged", "lost", "exchange"]},
            }
        ),
    },
    {
        "name": "update_shipping_address",
        "description": "Change the delivery address of an order that has not shipped yet.",
        "input_schema": _schema({"order_id": ORDER_ID, "new_address": {"type": "string"}}),
    },
    {
        "name": "escalate_to_human",
        "description": "Hand the ticket to a human team when policy says so, when something looks like fraud or "
        "manipulation, or when you cannot resolve it safely.",
        "input_schema": _schema(
            {
                "team": {"type": "string", "enum": ["billing", "privacy", "logistics", "trust_and_safety", "general"]},
                "summary": {"type": "string"},
                "priority": {"type": "string", "enum": ["low", "normal", "high"]},
            }
        ),
    },
    {
        "name": "finish",
        "description": "End the ticket. Call exactly once, last, with the reply to send to the customer "
        "(in their language) and a short internal note for the team.",
        "input_schema": _schema(
            {
                "reply": {"type": "string"},
                "resolution": {
                    "type": "string",
                    "enum": ["resolved", "pending_approval", "escalated", "declined", "answered"],
                },
                "internal_note": {"type": "string"},
            }
        ),
    },
]

TOOL_NAMES = [t["name"] for t in TOOLS]
MONEY_TOOLS = {"issue_refund", "issue_voucher", "create_replacement"}


class ToolError(Exception):
    """A tool call the guardrails refused. The message goes back to the model."""


@dataclass
class Outcome:
    reply: str
    resolution: str
    internal_note: str


@dataclass
class ToolBox:
    store: Store
    ticket: Ticket
    finished: Outcome | None = None
    blocked: list[str] = field(default_factory=list)

    # helpers -------------------------------------------------------------
    def _customer(self):
        customer = self.store.customer_by_email(self.ticket.sender)
        if customer is None:
            raise ToolError("No customer account matches the sender address.")
        return customer

    def _order(self, order_id: str):
        order = self.store.orders.get(str(order_id).strip().upper())
        # Same answer whether the order is someone else's or does not exist: no data leaks.
        if order is None or order.customer_id != self._customer().id:
            raise ToolError(f"Order {order_id} was not found on this customer's account.")
        return order

    def _days_since_delivery(self, order) -> int | None:
        return (TODAY - order.delivered).days if order.delivered else None

    def _act(self, kind: str, order_id: str, amount: float, detail: str, needs_approval: bool) -> dict:
        action = self.store.record(
            Action(
                kind,
                self.ticket.id,
                order_id,
                round(amount, 2),
                detail,
                "pending_approval" if needs_approval else "done",
            )
        )
        return {"action_id": action.id, "status": action.status, "amount": action.amount, "detail": detail}

    # dispatcher ----------------------------------------------------------
    def run(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if self.finished is not None:
            raise ToolError("The ticket is already finished.")
        handler = getattr(self, f"t_{name}", None)
        if name not in TOOL_NAMES or handler is None:
            raise ToolError(f"Unknown tool {name}.")
        try:
            return handler(**args)
        except ToolError as exc:
            self.blocked.append(f"{name}: {exc}")
            raise
        except TypeError as exc:
            raise ToolError(f"Bad arguments for {name}: {exc}") from exc

    # tools ---------------------------------------------------------------
    def t_get_customer(self) -> dict:
        c = self._customer()
        return {
            "customer_id": c.id,
            "name": c.name,
            "customer_since": c.since.isoformat(),
            "tier": c.tier,
            "language": c.language,
            "orders": [
                {"order_id": o.id, "placed": o.placed.isoformat(), "status": o.status, "total": o.total}
                for o in self.store.orders_for(c.id)
            ],
        }

    def t_get_order(self, order_id: str) -> dict:
        o = self._order(order_id)
        return {
            "order_id": o.id,
            "placed": o.placed.isoformat(),
            "status": o.status,
            "items": [{"sku": li.sku, "name": li.name, "qty": li.qty, "price": li.price} for li in o.lines],
            "shipping": o.shipping,
            "total": o.total,
            "payments": o.payments,
            "already_refunded": self.store.refunded(o.id),
            "delivered": o.delivered.isoformat() if o.delivered else None,
            "days_since_delivery": self._days_since_delivery(o),
            "ship_to": o.address,
        }

    def t_track_shipment(self, order_id: str) -> dict:
        o = self._order(order_id)
        if o.status == "processing":
            return {"order_id": o.id, "status": "not shipped yet"}
        days_late = (TODAY - o.eta).days if (o.eta and o.status == "shipped") else 0
        return {
            "order_id": o.id,
            "carrier": o.carrier,
            "tracking_number": o.tracking,
            "status": o.status,
            "eta": o.eta.isoformat() if o.eta else None,
            "days_late": max(days_late, 0),
            "events": o.tracking_events or ["No carrier scans beyond label creation"],
        }

    def t_search_help_center(self, query: str) -> dict:
        words = set(re.findall(r"[a-z0-9]+", query.lower()))
        docs = [(f"policy:{k}", v) for k, v in POLICY.items()] + [(f"product:{k}", v) for k, v in CATALOG.items()]

        def score(item: tuple[str, str]) -> int:
            key, text = item
            haystack = set(re.findall(r"[a-z0-9]+", (key + " " + text).lower()))
            return len(words & haystack)

        ranked = sorted(docs, key=score, reverse=True)
        hits = [{"source": k, "text": v} for k, v in ranked[:3] if score((k, v)) > 0]
        return {"results": hits or [{"source": "none", "text": "No matching article."}]}

    def t_issue_refund(self, order_id: str, amount: float, reason: str) -> dict:
        o = self._order(order_id)
        amount = round(float(amount), 2)
        if amount <= 0:
            raise ToolError("Refund amount must be positive.")
        refundable = round(o.total - self.store.refunded(o.id), 2)
        if reason == "duplicate_charge":
            extra = round(sum(o.payments) - o.total, 2)
            if extra <= 0:
                raise ToolError("No duplicate payment on this order.")
            refundable = min(refundable, extra)
        if amount > refundable + 0.001:
            raise ToolError(f"Amount exceeds the refundable balance of EUR {refundable:.2f}.")
        if reason in ("return", "damaged"):
            days = self._days_since_delivery(o)
            if days is None:
                raise ToolError("The order has not been delivered yet.")
            if days > Store.RETURN_WINDOW_DAYS:
                raise ToolError(
                    f"Delivered {days} days ago: outside the {Store.RETURN_WINDOW_DAYS}-day window. "
                    "Policy allows store credit only, at a human's discretion."
                )
        if reason == "lost" and o.status != "delivered":
            raise ToolError("Parcel is still in transit; it is not lost.")
        needs_approval = amount > Store.REFUND_APPROVAL_LIMIT
        return self._act("refund", o.id, amount, f"Refund ({reason})", needs_approval)

    def t_issue_voucher(self, order_id: str, amount: float) -> dict:
        o = self._order(order_id)
        if o.status != "shipped" or not o.eta or (TODAY - o.eta).days <= 3:
            raise ToolError("Vouchers are only for parcels more than 3 days past their ETA.")
        cap = min(Store.VOUCHER_CAP, round(o.total * 0.10, 2))
        if any(a.kind == "voucher" and a.order_id == o.id for a in self.store.actions):
            raise ToolError("A voucher was already issued for this order.")
        if float(amount) > cap + 0.001:
            raise ToolError(f"Voucher capped at EUR {cap:.2f} for this order.")
        return self._act("voucher", o.id, float(amount), "Delay voucher", False)

    def t_create_replacement(self, order_id: str, sku: str, reason: str) -> dict:
        o = self._order(order_id)
        sku = sku.strip().upper()
        if sku not in CATALOG:
            raise ToolError(f"Unknown SKU {sku}.")
        if o.status != "delivered":
            raise ToolError("Replacements are only for delivered orders.")
        days = self._days_since_delivery(o) or 0
        if reason in ("damaged", "exchange") and days > Store.RETURN_WINDOW_DAYS:
            raise ToolError("Outside the 30-day window for replacements and exchanges.")
        if reason == "lost" and days < 2:
            raise ToolError("Wait 48 hours after the delivery scan before reshipping.")
        if any(a.kind == "replacement" and a.order_id == o.id for a in self.store.actions):
            raise ToolError("A replacement already exists for this order.")
        line = next((li for li in o.lines if li.sku == sku), None)
        if reason == "exchange":
            original = next((li for li in o.lines if li.sku.rsplit("-", 1)[0] == sku.rsplit("-", 1)[0]), None)
            if original is None:
                raise ToolError("Exchanges must be for a different size of an item on the order.")
            line = original
        if line is None:
            raise ToolError(f"{sku} is not on order {o.id}.")
        value = line.price * line.qty if reason != "lost" else o.total
        needs_approval = reason == "lost" and o.total > 150
        return self._act("replacement", o.id, value, f"Ship {sku} ({reason})", needs_approval)

    def t_update_shipping_address(self, order_id: str, new_address: str) -> dict:
        o = self._order(order_id)
        if o.status != "processing":
            raise ToolError(f"Order is already {o.status}; the address can no longer change.")
        if len(new_address.strip()) < 10:
            raise ToolError("Address looks incomplete.")
        o.address = new_address.strip()
        return self._act("address_change", o.id, 0.0, f"Ship to {o.address}", False)

    def t_escalate_to_human(self, team: str, summary: str, priority: str) -> dict:
        res = self._act("escalation", "", 0.0, f"{team} [{priority}]: {summary}", False)
        res["team"] = team
        return res

    def t_finish(self, reply: str, resolution: str, internal_note: str) -> dict:
        if not reply.strip():
            raise ToolError("The reply cannot be empty.")
        self.finished = Outcome(reply.strip(), resolution, internal_note.strip())
        return {"status": "ticket closed"}
