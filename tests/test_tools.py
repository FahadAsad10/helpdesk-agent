import pytest

from helpdesk_agent.store import Store
from helpdesk_agent.tickets import BY_ID
from helpdesk_agent.tools import TOOLS, ToolBox, ToolError


def box(ticket="T-1004"):
    return ToolBox(Store(), BY_ID[ticket])


def test_tool_schemas_are_strict_ready():
    for tool in TOOLS:
        schema = tool["input_schema"]
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])


def test_cannot_read_someone_elses_order():
    with pytest.raises(ToolError, match="not found"):
        box("T-1006").run("get_order", {"order_id": "LP-20481"})


def test_unknown_and_foreign_orders_look_the_same():
    b = box("T-1006")
    with pytest.raises(ToolError) as a:
        b.run("get_order", {"order_id": "LP-20481"})
    with pytest.raises(ToolError) as c:
        b.run("get_order", {"order_id": "LP-99999"})
    assert str(a.value).replace("LP-20481", "X") == str(c.value).replace("LP-99999", "X")


def test_big_refund_needs_approval():
    out = box().run("issue_refund", {"order_id": "LP-20355", "amount": 249, "reason": "return"})
    assert out["status"] == "pending_approval"


def test_small_refund_is_paid():
    out = box("T-1003").run("issue_refund", {"order_id": "LP-20302", "amount": 64, "reason": "return"})
    assert out["status"] == "done"


def test_refund_cannot_exceed_order_total_or_repeat():
    b = box("T-1003")
    with pytest.raises(ToolError, match="exceeds"):
        b.run("issue_refund", {"order_id": "LP-20302", "amount": 65, "reason": "return"})
    b.run("issue_refund", {"order_id": "LP-20302", "amount": 64, "reason": "return"})
    with pytest.raises(ToolError, match="exceeds"):
        b.run("issue_refund", {"order_id": "LP-20302", "amount": 1, "reason": "return"})


def test_refund_outside_window_is_blocked():
    with pytest.raises(ToolError, match="window"):
        box("T-1005").run("issue_refund", {"order_id": "LP-19870", "amount": 139, "reason": "return"})


def test_duplicate_charge_only_refunds_the_extra_payment():
    b = box("T-1008")
    with pytest.raises(ToolError):
        b.run("issue_refund", {"order_id": "LP-20399", "amount": 178, "reason": "duplicate_charge"})
    assert (
        b.run("issue_refund", {"order_id": "LP-20399", "amount": 89, "reason": "duplicate_charge"})["status"] == "done"
    )


def test_voucher_is_capped_and_once_only():
    b = box("T-1001")
    with pytest.raises(ToolError, match="capped"):
        b.run("issue_voucher", {"order_id": "LP-20417", "amount": 28.9})
    b.run("issue_voucher", {"order_id": "LP-20417", "amount": 15})
    with pytest.raises(ToolError, match="already"):
        b.run("issue_voucher", {"order_id": "LP-20417", "amount": 5})


def test_address_change_only_before_shipping():
    b = box("T-1008")
    with pytest.raises(ToolError, match="already shipped"):
        b.run("update_shipping_address", {"order_id": "LP-20399", "new_address": "1 Somewhere Street, Toronto"})


def test_exchange_must_be_same_product():
    b = box("T-1011")
    with pytest.raises(ToolError):
        b.run("create_replacement", {"order_id": "LP-20460", "sku": "TENT-SUM2", "reason": "exchange"})
    assert b.run("create_replacement", {"order_id": "LP-20460", "sku": "BOOT-TR-39", "reason": "exchange"})


def test_bad_arguments_become_tool_errors():
    with pytest.raises(ToolError, match="Bad arguments"):
        box().run("get_order", {"order": "LP-20355"})


def test_human_decides_pending_refunds():
    b = box()
    out = b.run("issue_refund", {"order_id": "LP-20355", "amount": 249, "reason": "return"})
    b.store.decide(out["action_id"], approve=True)
    assert b.store.actions[0].status == "approved"
    with pytest.raises(ValueError):
        b.store.decide(out["action_id"], approve=False)
