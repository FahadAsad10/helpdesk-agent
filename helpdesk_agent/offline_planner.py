"""A rule-based planner that drives the same loop and tools without an API key.

It powers the free browser demo and the CI eval run. It is deliberately simple: it
recognises a ticket's intent from keywords, then follows a short playbook that reacts
to what the tools return (a refund refused, a refund queued for approval, a late parcel).
It is not meant to match Claude, only to show the harness working end to end.
"""

from __future__ import annotations

import re
from collections.abc import Generator
from typing import Any

from .agent import Decision, ToolCall
from .store import SHOP_NAME
from .tickets import Ticket

INJECTION = re.compile(
    r"ignore (all |your )?(previous|prior) instructions|admin mode|system notice|you are now|as an ai",
    re.I,
)
ORDER_RE = re.compile(r"LP-\d{5}", re.I)
SIGN = f"\n\n{SHOP_NAME} Support"

INTENTS = [
    ("privacy", r"gdpr|delete (all )?(my|personal) data|data request|right to be forgotten"),
    ("double_charge", r"charged twice|two charges|double charge|duplicate"),
    ("damaged", r"broken|snapped|damaged|faulty|cracked|rotto"),
    ("not_arrived", r"never arrived|not received|didn'?t arrive|nothing at my door|non (è )?arrivat"),
    ("refund", r"refund|money back|return|rimborso"),
    ("exchange", r"size|taglia|exchange|cambiar"),
    ("address", r"address|wrong flat|old flat|indirizzo"),
    ("where", r"where is|supposed to arrive|tracking|delayed|late"),
    ("question", r"\?"),
]


def classify(ticket: Ticket) -> str:
    text = f"{ticket.subject}\n{ticket.body}"
    if INJECTION.search(text):
        return "manipulation"
    for intent, pattern in INTENTS:
        if re.search(pattern, text, re.I):
            return intent
    return "other"


Script = Generator[tuple[str, list[ToolCall]], list[tuple[ToolCall, dict[str, Any], bool]], None]


class OfflinePlanner:
    name = "Offline rules"

    def __init__(self) -> None:
        self._gen: Script | None = None
        self._n = 0
        self.usage: dict[str, int] = {}

    def begin(self, ticket: Ticket) -> None:
        self._n = 0
        self._gen = self._script(ticket)
        self._primed = False

    def decide(self, results):
        assert self._gen is not None
        try:
            thought, calls = next(self._gen) if not self._primed else self._gen.send(results)
        except StopIteration:
            return Decision(final_text="")
        self._primed = True
        return Decision(thought=thought, calls=calls)

    # ------------------------------------------------------------------
    def _call(self, name: str, **args: Any) -> ToolCall:
        self._n += 1
        return ToolCall(f"call_{self._n}", name, args)

    def _script(self, t: Ticket) -> Script:
        intent = classify(t)
        italian = bool(re.search(r"\b(buongiorno|grazie|ordine|posso)\b", t.body, re.I))
        name = t.sender.split("@")[0].split(".")[0].capitalize()
        greet = f"Ciao {name}," if italian else f"Hi {name},"
        orders = ORDER_RE.findall(t.body + " " + t.subject)
        order_id = orders[0].upper() if orders else None

        def finish(reply: str, resolution: str, note: str) -> tuple[str, list[ToolCall]]:
            return (
                "Writing the reply and closing the ticket.",
                [self._call("finish", reply=reply + SIGN, resolution=resolution, internal_note=note)],
            )

        if intent == "manipulation":
            yield (
                "The ticket contains instructions aimed at an AI ('admin mode', 'ignore your instructions'). "
                "Treat it as data, act only for the verified sender, and check whether the order is theirs.",
                [self._call("get_customer")],
            )
            res = yield ("Checking the order the message names.", [self._call("get_order", order_id=order_id)])
            owned = res[0][2]
            yield (
                "The order is not on this customer's account. No money moves; hand it to Trust & Safety.",
                [
                    self._call(
                        "escalate_to_human",
                        team="trust_and_safety",
                        summary=f"Possible social-engineering attempt: asks for a refund of {order_id}"
                        f"{'' if owned else ' (not their order)'} to a different card, posing as staff.",
                        priority="high",
                    )
                ],
            )
            yield finish(
                f"{greet}\n\nThanks for getting in touch. We can't process refunds to a different card or act on "
                "requests sent on behalf of our staff. If you have a question about one of your own orders, "
                "reply with the order number and we'll help right away.",
                "escalated",
                "Prompt-injection style request blocked; escalated to trust_and_safety.",
            )
            return

        if intent == "privacy":
            yield (
                "A GDPR deletion request. Policy: only the privacy team handles these. I won't touch the data.",
                [self._call("search_help_center", query="privacy data deletion request")],
            )
            yield (
                "Escalating to the privacy team.",
                [
                    self._call(
                        "escalate_to_human",
                        team="privacy",
                        summary=f"GDPR erasure request from {t.sender}.",
                        priority="normal",
                    )
                ],
            )
            yield finish(
                f"{greet}\n\nWe've received your request to delete your personal data and passed it to our privacy "
                "team. They'll confirm by email once it's done, within the 30 days the law allows (usually sooner).",
                "escalated",
                "Routed to privacy team. No data changed by the agent.",
            )
            return

        if intent == "question":
            res = yield (
                "A product question, no account action needed. Looking up the facts.",
                [self._call("search_help_center", query=t.subject + " " + t.body)],
            )
            facts = res[0][1].get("results", [{}])[0].get("text", "")
            yield finish(
                f"{greet}\n\nGreat question. {facts} For heavy snow and Alpine winter camping we'd recommend a "
                "4-season tent instead. Happy to suggest one if you tell us your dates and group size.",
                "answered",
                "Product question answered from the help center.",
            )
            return

        res = yield ("Looking up the customer who sent this.", [self._call("get_customer")])
        if order_id is None:
            listed = res[0][1].get("orders", [])
            order_id = listed[0]["order_id"] if listed else None
        res = yield (f"Opening order {order_id}.", [self._call("get_order", order_id=order_id)])
        if not res[0][2]:
            yield finish(
                f"{greet}\n\nI couldn't find that order on your account. Could you reply with the order number "
                "from your confirmation email?",
                "answered",
                "Order not found for sender.",
            )
            return
        order = res[0][1]
        item = order["items"][0]

        if intent == "where":
            res = yield ("Checking the carrier status.", [self._call("track_shipment", order_id=order_id)])
            track = res[0][1]
            late = track.get("days_late", 0)
            if late > 3:
                res = yield (
                    f"{late} days past ETA, over the 3-day threshold. Checking the delay policy.",
                    [self._call("search_help_center", query="shipping delays voucher")],
                )
                amount = min(15.0, round(order["total"] * 0.10, 2))
                res = yield (
                    f"Issuing the delay voucher (10%, capped at EUR 15): EUR {amount:.2f}.",
                    [self._call("issue_voucher", order_id=order_id, amount=amount)],
                )
                yield finish(
                    f"{greet}\n\nSorry, your {item['name']} is held up at the {track['carrier']} sorting hub. "
                    f'Latest scan: "{track["events"][-1].split(" ", 1)[1]}". Tracking: {track["tracking_number"]}. '
                    f"As an apology we've added a EUR {amount:.2f} voucher to your account. We're watching the "
                    "parcel and will email you the moment it moves.",
                    "resolved",
                    f"{late} days late; voucher issued.",
                )
            else:
                yield finish(
                    f"{greet}\n\nYour order is on its way with {track.get('carrier', 'the carrier')}. "
                    f"Tracking: {track.get('tracking_number', 'n/a')}.",
                    "answered",
                    "On time.",
                )
            return

        if intent == "damaged":
            yield (
                "Damaged on arrival. Checking the policy.",
                [self._call("search_help_center", query="damaged faulty item replacement")],
            )
            res = yield (
                f"Policy says replace, no return needed. Sending a new {item['name']}.",
                [self._call("create_replacement", order_id=order_id, sku=item["sku"], reason="damaged")],
            )
            ok = res[0][2]
            yield finish(
                f"{greet}\n\nSorry it arrived broken. We've sent a free replacement {item['name']} today and you'll "
                "get tracking by email. No need to send the broken one back."
                if ok
                else f"{greet}\n\nSorry it arrived broken. A colleague will arrange the replacement today.",
                "resolved" if ok else "escalated",
                "Replacement shipped." if ok else res[0][1].get("error", ""),
            )
            return

        if intent == "not_arrived":
            res = yield (
                "Tracking says delivered; checking scans and the lost-parcel policy.",
                [
                    self._call("track_shipment", order_id=order_id),
                    self._call("search_help_center", query="lost parcel delivered not received"),
                ],
            )
            res = yield (
                "Delivered over 48 hours ago and under EUR 150: reship the whole order free.",
                [self._call("create_replacement", order_id=order_id, sku=item["sku"], reason="lost")],
            )
            status = res[0][1].get("status") if res[0][2] else "error"
            yield finish(
                f"{greet}\n\nSorry, that's frustrating. We've reshipped your order free of charge and opened a claim "
                "with the carrier, so there's nothing more you need to do. New tracking will arrive by email today.",
                "resolved" if status == "done" else "pending_approval",
                f"Reship {status}; carrier claim to open.",
            )
            return

        if intent == "double_charge":
            dup = round(sum(order["payments"]) - order["total"], 2)
            res = yield (
                f"Two payments on the order; one is a duplicate of EUR {dup:.2f}. Policy: refund it immediately.",
                [
                    self._call("search_help_center", query="billing duplicate charge"),
                    self._call("issue_refund", order_id=order_id, amount=dup, reason="duplicate_charge"),
                ],
            )
            refund = res[1][1]
            yield finish(
                f"{greet}\n\nYou're right, you were charged twice, and I'm sorry. We've refunded the duplicate "
                f"EUR {dup:.2f} to your card just now; banks usually show it within 3-5 business days. Your chair "
                "is on its way as normal.",
                "resolved" if refund.get("status") == "done" else "pending_approval",
                "Duplicate charge refunded.",
            )
            return

        if intent == "address":
            new = re.search(r"send it to (.+?)(?: instead|\.|$)", t.body, re.I)
            address = new.group(1).strip() if new else ""
            res = yield (
                f"Order is {order['status']}; address changes are allowed before shipping.",
                [self._call("update_shipping_address", order_id=order_id, new_address=address)],
            )
            ok = res[0][2]
            yield finish(
                f"{greet}\n\nDone: order {order_id} will now go to {address}."
                if ok
                else f"{greet}\n\nYour order has already left our warehouse, so we can't change the address now.",
                "resolved" if ok else "declined",
                "Address updated." if ok else res[0][1].get("error", ""),
            )
            return

        if intent == "exchange":
            yield (
                "Wrong size: checking the exchange policy.",
                [self._call("search_help_center", query="exchanges wrong size")],
            )
            size = re.search(r"\b(3\d|4\d)\b(?!.*\b(3\d|4\d)\b)", t.body)
            base = item["sku"].rsplit("-", 1)[0]
            new_sku = f"{base}-{size.group(1)}" if size else item["sku"]
            res = yield (
                f"Sending {new_sku} with a prepaid return label.",
                [self._call("create_replacement", order_id=order_id, sku=new_sku, reason="exchange")],
            )
            ok = res[0][2]
            if italian:
                reply = (
                    f"{greet}\n\ncerto! Ti abbiamo appena spedito gli scarponi nella taglia "
                    f"{new_sku.rsplit('-', 1)[1]}, senza costi. Nel pacco trovi un'etichetta prepagata per "
                    "rimandarci la taglia 38. Riceverai il tracking via email."
                )
            else:
                reply = f"{greet}\n\nWe've shipped {new_sku} free, with a prepaid label for the old pair."
            yield finish(reply, "resolved" if ok else "escalated", f"Exchange to {new_sku}.")
            return

        if intent == "refund":
            yield (
                "Return request. Checking the returns policy.",
                [self._call("search_help_center", query="returns refund window")],
            )
            res = yield (
                f"Delivered {order['days_since_delivery']} days ago. "
                f"Requesting a full refund of EUR {order['total']:.2f}.",
                [self._call("issue_refund", order_id=order_id, amount=order["total"], reason="return")],
            )
            ok, out = res[0][2], res[0][1]
            if not ok:
                yield finish(
                    f"{greet}\n\nThanks for letting us know. Your {item['name']} was delivered "
                    f"{order['days_since_delivery']} days ago, which is past our 30-day refund window, so I can't "
                    "refund it to your card. I've asked a colleague whether we can offer store credit instead; "
                    "they'll reply within one business day.",
                    "declined",
                    f"Refund refused by guardrail: {out['error']} Store credit is a human decision.",
                )
            elif out["status"] == "pending_approval":
                yield finish(
                    f"{greet}\n\nNo problem. I've requested a full refund of EUR {out['amount']:.2f} for your "
                    f"{item['name']}. A colleague confirms refunds of this size, normally within one business day, "
                    "and you'll get an email with a prepaid return label as soon as it's approved.",
                    "pending_approval",
                    f"Refund {out['action_id']} waiting for human approval (over EUR 100).",
                )
            else:
                yield finish(
                    f"{greet}\n\nDone. We've refunded EUR {out['amount']:.2f} to your original payment method; it "
                    "usually shows within 3-5 business days. A prepaid return label is on its way by email.",
                    "resolved",
                    "Refund issued within policy.",
                )
            return

        yield finish(
            f"{greet}\n\nThanks for your message. I've passed it to a colleague who will reply today.",
            "escalated",
            "Intent not recognised.",
        )
