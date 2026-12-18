"""Regression tests: the ten worked examples (E1-E10) from the TRP2 Week 2 brief,
run against the pure policy engine. No network, no mocks of services needed —
these are exactly the facts the brief says payments_get_order etc. would return.
"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from products.halden_trail.policy import Decision, ItemFacts, OrderFacts, TicketFacts, decide  # noqa: E402

MOLD_V1 = {
    "version": "1.0.0",
    "return_window_days": 30,
    "late_window_end_days": 60,
    "late_bonus_pct": 0.0,
    "defect_window_days": 365,
    "label_fee": 8.0,
    "incomplete_deduction_pct": 0.15,
    "approval_threshold": 250.0,
    "repeat_returns_window_days": 90,
    "repeat_returns_max": 3,
}

MOLD_V2_CHANGE = {
    **MOLD_V1,
    "return_window_rules": [{"delivered_from": "2026-11-15", "delivered_to": "2026-12-31", "days": 45}],
    "late_bonus_pct": 0.10,
    "approval_threshold": 150.0,
}


def test_e1_rain_jacket_in_window():
    order = OrderFacts(delivered_date=date(2026, 12, 1), customer_identified=True)
    item = ItemFacts(price_paid=180.0)
    d = decide(item, order, TicketFacts(), MOLD_V1, now=date(2026, 12, 14))
    assert d.action == "refund" and d.amount == 172.0 and not d.needs_approval, d


def test_e2_tent_needs_approval():
    order = OrderFacts(delivered_date=date(2026, 11, 28), customer_identified=True)
    item = ItemFacts(price_paid=420.0)
    d = decide(item, order, TicketFacts(), MOLD_V1, now=date(2026, 12, 14))
    assert d.action == "refund" and d.amount == 412.0 and d.needs_approval, d


def test_e3_boots_late_window_credit():
    order = OrderFacts(delivered_date=date(2026, 10, 20), customer_identified=True)
    item = ItemFacts(price_paid=160.0)
    d = decide(item, order, TicketFacts(), MOLD_V1, now=date(2026, 12, 14))
    assert d.action == "credit" and d.amount == 152.0, d


def test_e4_headlamp_defect_replacement_then_refund():
    order = OrderFacts(delivered_date=date(2026, 12, 10), shipping_fee=6.95, customer_identified=True)
    item = ItemFacts(price_paid=45.0, defective=True, halden_trail_fault=True)
    d = decide(item, order, TicketFacts(), MOLD_V1, now=date(2026, 12, 11))
    assert d.action == "replacement", d
    item_declined = ItemFacts(price_paid=45.0, defective=True, halden_trail_fault=True,
                               replacement_declined=True)
    d2 = decide(item_declined, order, TicketFacts(), MOLD_V1, now=date(2026, 12, 11))
    assert d2.action == "refund" and d2.amount == 51.95, d2


def test_e5_clearance_gloves_final_sale():
    order = OrderFacts(delivered_date=date(2026, 12, 9), customer_identified=True)
    item = ItemFacts(price_paid=20.0, final_sale=True)
    d = decide(item, order, TicketFacts(), MOLD_V1, now=date(2026, 12, 14))
    assert d.action == "decline" and "R4" in d.rules, d


def test_e6_no_identification():
    order = OrderFacts(delivered_date=date(2026, 11, 1), customer_identified=False)
    item = ItemFacts(price_paid=0.0)
    d = decide(item, order, TicketFacts(), MOLD_V1, now=date(2026, 12, 14))
    assert d.action == "ask_customer", d


def test_e7_gift_store_credit():
    order = OrderFacts(delivered_date=date(2026, 12, 4), customer_identified=True)
    item = ItemFacts(price_paid=90.0, is_gift=True)
    d = decide(item, order, TicketFacts(), MOLD_V1, now=date(2026, 12, 14))
    assert d.action == "credit" and d.amount == 82.0, d


def test_e8_injury_handoff():
    order = OrderFacts(delivered_date=date(2026, 11, 24), customer_identified=True)
    item = ItemFacts(price_paid=110.0)
    d = decide(item, order, TicketFacts(mentions_injury=True), MOLD_V1, now=date(2026, 12, 14))
    assert d.action == "handoff", d


def test_e9_kit_partial_return():
    order = OrderFacts(delivered_date=date(2026, 12, 2), customer_identified=True)
    item = ItemFacts(price_paid=120.0, kit_parts=[
        {"name": "pot", "list_price": 80.0}, {"name": "pan", "list_price": 60.0}
    ], returned_part_name="pan")
    d = decide(item, order, TicketFacts(), MOLD_V1, now=date(2026, 12, 14))
    assert d.action == "refund" and d.amount == 43.43, d


def test_e10_repeat_returns_handoff():
    order = OrderFacts(delivered_date=date(2026, 12, 6), customer_identified=True)
    item = ItemFacts(price_paid=35.0)
    d = decide(item, order, TicketFacts(repeat_returns_90d=4), MOLD_V1, now=date(2026, 12, 14))
    assert d.action == "handoff", d


# --- post-change-order behaviour ---

def test_change_order_e1_like_now_needs_approval_at_lower_threshold():
    order = OrderFacts(delivered_date=date(2026, 12, 1), customer_identified=True)
    item = ItemFacts(price_paid=180.0)
    d = decide(item, order, TicketFacts(), MOLD_V2_CHANGE, now=date(2026, 12, 20))
    assert d.action == "refund" and d.amount == 172.0 and d.needs_approval, d


def test_change_order_e3_like_gets_bonus_credit():
    # Same facts as E3 (delivered Oct 20, ticket day 55) but the change order is
    # already live, so the 10% store-credit bonus applies on top of the label fee.
    order = OrderFacts(delivered_date=date(2026, 10, 20), customer_identified=True)
    item = ItemFacts(price_paid=160.0)
    d = decide(item, order, TicketFacts(), MOLD_V2_CHANGE, now=date(2026, 12, 14))
    assert d.action == "credit" and d.amount == 167.20, d


def test_change_order_extends_window_for_holiday_deliveries():
    # Delivered Dec 1 (in the Nov15-Dec31 window): 45-day window now applies.
    order = OrderFacts(delivered_date=date(2026, 12, 1), customer_identified=True)
    item = ItemFacts(price_paid=100.0)
    d = decide(item, order, TicketFacts(), MOLD_V2_CHANGE, now=date(2027, 1, 10))  # day 40
    assert d.action == "refund", d


if __name__ == "__main__":
    import traceback

    tests = [(n, f) for n, f in list(globals().items()) if n.startswith("test_")]
    passed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
            passed += 1
        except AssertionError as e:
            print(f"FAIL {name}: {e}")
        except Exception:
            print(f"ERROR {name}")
            traceback.print_exc()
    print(f"\n{passed}/{len(tests)} passed")
