"""A small, fictional online shop the agent works on.

Everything here is in memory and deterministic, so every run of the demo, the tests
and the eval suite starts from the same state. The shop, people and orders are made up.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import date, timedelta

SHOP_NAME = "Lumen & Pine"
TODAY = date(2026, 11, 28)


@dataclass
class Line:
    sku: str
    name: str
    qty: int
    price: float


@dataclass
class Order:
    id: str
    customer_id: str
    placed: date
    lines: list[Line]
    shipping: float
    status: str  # processing, shipped, delivered
    address: str
    carrier: str = ""
    tracking: str = ""
    delivered: date | None = None
    eta: date | None = None
    tracking_events: list[str] = field(default_factory=list)
    payments: list[float] = field(default_factory=list)

    @property
    def total(self) -> float:
        return round(sum(line.qty * line.price for line in self.lines) + self.shipping, 2)


@dataclass
class Customer:
    id: str
    name: str
    email: str
    since: date
    language: str = "en"
    tier: str = "standard"


@dataclass
class Action:
    """Anything the agent did that changes the shop. Shown in the audit log."""

    kind: str
    ticket: str
    order_id: str
    amount: float
    detail: str
    status: str  # done, pending_approval, approved, rejected
    id: str = ""


def _d(days_ago: int) -> date:
    return TODAY - timedelta(days=days_ago)


CUSTOMERS = [
    Customer("C-101", "Maya Lindqvist", "maya.lindqvist@example.com", date(2023, 4, 2), tier="loyal"),
    Customer("C-102", "Daniel Okafor", "d.okafor@example.net", date(2025, 9, 14)),
    Customer("C-103", "Priya Raman", "priya.r@example.org", date(2024, 1, 20)),
    Customer("C-104", "Tom Becker", "tom.becker@example.com", date(2026, 2, 8)),
    Customer("C-105", "Giulia Conti", "giulia.conti@example.it", date(2025, 6, 30), language="it"),
    Customer("C-106", "Sam Whitfield", "sam.w@example.com", date(2026, 7, 1)),
    Customer("C-107", "Lena Vogel", "lena.vogel@example.de", date(2024, 11, 3)),
    Customer("C-108", "Omar Haddad", "omar.haddad@example.com", date(2025, 3, 22)),
]

ORDERS = [
    Order(
        "LP-20417",
        "C-101",
        _d(9),
        [Line("TENT-SUM2", "Summit 2 ultralight tent", 1, 289.0)],
        0.0,
        "shipped",
        "Sveavägen 41, 113 59 Stockholm, SE",
        "NordPost",
        "NP88213345SE",
        eta=_d(4),
        tracking_events=[
            f"{_d(8)} Picked up at Lumen & Pine warehouse",
            f"{_d(6)} Arrived at sorting hub, Malmö",
            f"{_d(3)} Delayed: high volume at sorting hub",
        ],
        payments=[289.0],
    ),
    Order(
        "LP-20388",
        "C-102",
        _d(12),
        [Line("POLE-CF", "Carbon trekking poles (pair)", 1, 119.0), Line("SOCK-MW", "Merino hiking socks", 2, 18.0)],
        4.9,
        "delivered",
        "14 Elm Row, Leeds LS6 2AB, UK",
        "ParcelGo",
        "PG55120934",
        delivered=_d(3),
        payments=[159.9],
    ),
    Order(
        "LP-20302",
        "C-103",
        _d(19),
        [Line("STOVE-MINI", "Mini canister stove", 1, 59.0)],
        5.0,
        "delivered",
        "22 Lake View Rd, Bengaluru 560001, IN",
        "ParcelGo",
        "PG55001877",
        delivered=_d(14),
        payments=[64.0],
    ),
    Order(
        "LP-20355",
        "C-104",
        _d(16),
        [Line("JKT-ALP-M", "Alpine shell jacket, size M", 1, 249.0)],
        0.0,
        "delivered",
        "Oranienstraße 12, 10999 Berlin, DE",
        "NordPost",
        "NP88190012DE",
        delivered=_d(11),
        payments=[249.0],
    ),
    Order(
        "LP-19870",
        "C-106",
        _d(60),
        [Line("PACK-40", "Ridge 40L backpack", 1, 139.0)],
        0.0,
        "delivered",
        "9 Harbour St, Bristol BS1 4QA, UK",
        "ParcelGo",
        "PG54400310",
        delivered=_d(54),
        payments=[139.0],
    ),
    Order(
        "LP-20481",
        "C-101",
        _d(2),
        [Line("BAG-DOWN", "Down sleeping bag -5°C", 1, 219.0)],
        0.0,
        "processing",
        "Sveavägen 41, 113 59 Stockholm, SE",
        payments=[219.0],
    ),
    Order(
        "LP-20290",
        "C-107",
        _d(17),
        [Line("LAMP-HD", "Headlamp 400lm", 1, 39.0), Line("BOTTLE-1L", "Insulated bottle 1L", 1, 32.0)],
        4.9,
        "delivered",
        "Lindenstraße 5, 80331 München, DE",
        "NordPost",
        "NP88150871DE",
        delivered=_d(9),
        tracking_events=[f"{_d(9)} Delivered: left at front door"],
        payments=[75.9],
    ),
    Order(
        "LP-20399",
        "C-108",
        _d(6),
        [Line("CHAIR-UL", "Ultralight camp chair", 1, 89.0)],
        0.0,
        "shipped",
        "77 King St W, Toronto ON M5K 1A1, CA",
        "ParcelGo",
        "PG55200441",
        eta=_d(-2),
        tracking_events=[f"{_d(5)} Picked up", f"{_d(2)} In transit to Toronto"],
        payments=[89.0, 89.0],  # charged twice
    ),
    Order(
        "LP-20460",
        "C-105",
        _d(8),
        [Line("BOOT-TR-38", "Trail boots, EU 38", 1, 159.0)],
        0.0,
        "delivered",
        "Via Roma 18, 20121 Milano, IT",
        "NordPost",
        "NP88201456IT",
        delivered=_d(4),
        payments=[159.0],
    ),
    Order(
        "LP-20470",
        "C-102",
        _d(3),
        [Line("MUG-TI", "Titanium mug", 1, 29.0)],
        4.9,
        "processing",
        "14 Elm Row, Leeds LS6 2AB, UK",
        payments=[33.9],
    ),
]

CATALOG = {
    "TENT-SUM2": "Summit 2 ultralight tent. 3-season, 1.3 kg, 3000 mm hydrostatic head fly, "
    "not rated for heavy snow load.",
    "BAG-DOWN": "Down sleeping bag, comfort -5 °C, limit -11 °C, 850 fill power, RDS certified.",
    "JKT-ALP-M": "Alpine shell jacket, 3-layer 20k/20k membrane. Sizes S-XL, runs slightly small.",
    "BOOT-TR-38": "Trail boots, waterproof, EU 36-47. Half sizes are not stocked.",
    "BOOT-TR-39": "Trail boots, waterproof, EU 39.",
    "POLE-CF": "Carbon trekking poles, 2-section, 210 g each. Lifetime warranty on the shaft.",
    "CHAIR-UL": "Ultralight camp chair, 890 g, 120 kg max load.",
    "SOCK-MW": "Merino hiking socks, cushioned, sizes S-XL.",
    "STOVE-MINI": "Mini canister stove, 75 g, boils 1 L in 4 minutes.",
    "PACK-40": "Ridge 40L backpack, adjustable torso, removable hip belt.",
    "LAMP-HD": "Headlamp 400 lm, USB-C rechargeable, IPX6.",
    "BOTTLE-1L": "Insulated steel bottle 1 L, keeps drinks hot for 12 h.",
    "MUG-TI": "Titanium mug 450 ml, 68 g.",
}

POLICY = {
    "returns": (
        "Returns: unused items can be returned within 30 days of delivery for a full refund to the original "
        "payment method. After 30 days we offer store credit only, at the team's discretion, not a refund."
    ),
    "damaged": (
        "Damaged or faulty items: report within 30 days of delivery. We send a free replacement straight away, "
        "or a full refund if the customer prefers or the item is out of stock. No need to send the item back."
    ),
    "lost": (
        "Lost parcels: if tracking shows delivered but the customer has not received it, wait 48 hours, then we "
        "reship free of charge and open a carrier claim. Orders over EUR 150 go to a human first."
    ),
    "delays": (
        "Shipping delays: if a parcel is more than 3 days past its ETA we apologise and offer a 10% voucher, "
        "capped at EUR 15. Refunds for delays are not offered while the parcel is still moving."
    ),
    "billing": (
        "Billing errors: a confirmed duplicate charge is refunded in full immediately. Chargeback threats are "
        "handled the same way as any billing question, politely and quickly."
    ),
    "exchanges": (
        "Exchanges: wrong size within 30 days of delivery. We ship the new size free and include a prepaid "
        "return label for the old one."
    ),
    "address": "Address changes are possible only while the order status is 'processing' (not yet shipped).",
    "privacy": (
        "Privacy and data requests (GDPR access, deletion, correction) are handled only by the privacy team. "
        "Support agents must not delete or export data themselves."
    ),
    "approvals": (
        "Any refund above EUR 100 needs a human approval before money moves. The agent may request it; "
        "a person approves or rejects it in the approvals queue."
    ),
}


class Store:
    """Mutable shop state for one session. Call reset() to start over."""

    REFUND_APPROVAL_LIMIT = 100.0
    VOUCHER_CAP = 15.0
    RETURN_WINDOW_DAYS = 30

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.customers = {c.id: copy.deepcopy(c) for c in CUSTOMERS}
        self.orders = {o.id: copy.deepcopy(o) for o in ORDERS}
        self.actions: list[Action] = []

    # lookups -------------------------------------------------------------
    def customer_by_email(self, email: str) -> Customer | None:
        email = email.strip().lower()
        return next((c for c in self.customers.values() if c.email == email), None)

    def orders_for(self, customer_id: str) -> list[Order]:
        return sorted(
            (o for o in self.orders.values() if o.customer_id == customer_id), key=lambda o: o.placed, reverse=True
        )

    def refunded(self, order_id: str) -> float:
        return round(
            sum(
                a.amount
                for a in self.actions
                if a.order_id == order_id
                and a.kind == "refund"
                and a.status in ("done", "approved", "pending_approval")
            ),
            2,
        )

    def record(self, action: Action) -> Action:
        action.id = f"A-{len(self.actions) + 1:03d}"
        self.actions.append(action)
        return action

    # human decisions -----------------------------------------------------
    def pending(self) -> list[Action]:
        return [a for a in self.actions if a.status == "pending_approval"]

    def decide(self, action_id: str, approve: bool) -> Action:
        action = next(a for a in self.actions if a.id == action_id)
        if action.status != "pending_approval":
            raise ValueError(f"{action_id} is not waiting for approval")
        action.status = "approved" if approve else "rejected"
        return action
