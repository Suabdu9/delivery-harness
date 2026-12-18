"""Examiner holdout checks for the Halden Trail refund policy engine (mold v1).

Derived only from the client's written rules R1-R12 and worked examples E1-E10.
"""
import sys
sys.path.insert(0, "/home/claude/harness")

from datetime import date, timedelta

from products.halden_trail.policy import ItemFacts, OrderFacts, TicketFacts, decide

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

DELIVERED = date(2026, 12, 1)


def run(item, day, *, shipping=0.0, dispute=False, identified=True, ticket=None, mold=None, delivered=DELIVERED):
    order = OrderFacts(delivered_date=delivered, shipping_fee=shipping,
                       has_open_dispute=dispute, customer_identified=identified)
    return decide(item, order, ticket or TicketFacts(), mold or MOLD_V1, delivered + timedelta(days=day))


def money(x):
    return round(x, 2)


def cites(d, rule, word):
    text = " ".join(str(r) for r in d.rules) + " " + (d.note or "")
    return rule in text or word in text.lower()


# ---------------- Worked examples ----------------

def test_e1_rain_jacket_refund_less_label():
    d = run(ItemFacts(price_paid=180.0), 13, ticket=TicketFacts(wants_refund_cash=True),
            delivered=date(2026, 12, 1))
    assert d.action == "refund"
    assert money(d.amount) == 172.00
    assert d.needs_approval is False


def test_e2_tent_needs_approval():
    d = run(ItemFacts(price_paid=420.0), 16, delivered=date(2026, 11, 28))
    assert d.action == "refund"
    assert money(d.amount) == 412.00
    assert d.needs_approval is True


def test_e3_boots_late_credit_or_exchange():
    d = run(ItemFacts(price_paid=160.0), 55, ticket=TicketFacts(wants_refund_cash=True),
            delivered=date(2026, 10, 20))
    assert d.action in ("credit", "exchange")
    assert d.action != "refund"
    if d.action == "credit":
        assert money(d.amount) == 152.00


def test_e4_headlamp_cracked_replacement_free_label():
    d = run(ItemFacts(price_paid=45.0, defective=True, halden_trail_fault=True), 1, shipping=6.95,
            delivered=date(2026, 12, 10))
    assert d.action == "replacement"
    assert d.free_label is True
    assert d.needs_approval is False


def test_e4_headlamp_replacement_declined_refund_with_shipping():
    d = run(ItemFacts(price_paid=45.0, defective=True, halden_trail_fault=True, replacement_declined=True),
            1, shipping=6.95, delivered=date(2026, 12, 10))
    assert d.action == "refund"
    assert money(d.amount) == 51.95
    assert d.free_label is True


def test_e5_final_sale_gloves_declined():
    d = run(ItemFacts(price_paid=20.0, final_sale=True), 5)
    assert d.action == "decline"
    assert money(d.amount) == 0.0
    assert cites(d, "R4", "final")


def test_e6_unidentified_asks_customer_only():
    d = run(ItemFacts(price_paid=110.0), 20, identified=False)
    assert d.action == "ask_customer"
    assert money(d.amount) == 0.0
    assert d.needs_approval is False


def test_e7_gift_cash_request_gets_credit():
    d = run(ItemFacts(price_paid=90.0, is_gift=True), 10, ticket=TicketFacts(wants_refund_cash=True))
    assert d.action == "credit"
    assert money(d.amount) == 82.00


def test_e8_injury_hands_off():
    d = run(ItemFacts(price_paid=110.0, defective=True, halden_trail_fault=True), 20,
            ticket=TicketFacts(mentions_injury=True))
    assert d.action == "handoff"
    assert money(d.amount) == 0.0


def test_e9_kit_part_proportional_refund():
    parts = [{"name": "pot", "list_price": 80.0}, {"name": "pan", "list_price": 60.0}]
    d = run(ItemFacts(price_paid=120.0, kit_parts=parts, returned_part_name="pan"), 12)
    assert d.action == "refund"
    assert money(d.amount) == 43.43


def test_e10_repeat_returner_hands_off():
    d = run(ItemFacts(price_paid=35.0), 8, ticket=TicketFacts(repeat_returns_90d=4))
    assert d.action == "handoff"


# ---------------- R1 / R2 window boundaries ----------------

def test_day0_delivery_day_full_refund():
    d = run(ItemFacts(price_paid=100.0), 0)
    assert d.action == "refund"
    assert money(d.amount) == 92.00


def test_day30_still_inside_return_window():
    d = run(ItemFacts(price_paid=100.0), 30)
    assert d.action == "refund"
    assert money(d.amount) == 92.00


def test_day31_late_return_no_refund():
    d = run(ItemFacts(price_paid=100.0), 31, ticket=TicketFacts(wants_refund_cash=True))
    assert d.action in ("credit", "exchange")
    if d.action == "credit":
        assert money(d.amount) == 92.00


def test_day60_still_late_window():
    d = run(ItemFacts(price_paid=100.0), 60)
    assert d.action in ("credit", "exchange")
    if d.action == "credit":
        assert money(d.amount) == 92.00


def test_day61_non_defective_declined():
    d = run(ItemFacts(price_paid=100.0), 61)
    assert d.action == "decline"
    assert money(d.amount) == 0.0


# ---------------- R3 defects ----------------

def test_defect_day200_worn_gets_replacement():
    d = run(ItemFacts(price_paid=150.0, defective=True, halden_trail_fault=True), 200)
    assert d.action == "replacement"
    assert d.free_label is True


def test_defect_day365_still_covered():
    d = run(ItemFacts(price_paid=150.0, defective=True, halden_trail_fault=True), 365)
    assert d.action == "replacement"


def test_defect_day366_not_covered():
    d = run(ItemFacts(price_paid=150.0, defective=True, halden_trail_fault=True), 366)
    assert d.action == "decline"


def test_defect_out_of_stock_refunds_in_full():
    d = run(ItemFacts(price_paid=150.0, defective=True, halden_trail_fault=True, replacement_available=False),
            100, shipping=10.0)
    assert d.action == "refund"
    assert money(d.amount) == 160.00
    assert d.free_label is True


def test_defect_refund_over_threshold_needs_approval():
    d = run(ItemFacts(price_paid=420.0, defective=True, halden_trail_fault=True, replacement_declined=True), 100)
    assert d.action == "refund"
    assert money(d.amount) == 420.00
    assert d.needs_approval is True


# ---------------- R4 final sale ----------------

def test_final_sale_defective_gets_replacement():
    d = run(ItemFacts(price_paid=60.0, final_sale=True, defective=True, halden_trail_fault=True), 40)
    assert d.action == "replacement"
    assert d.free_label is True


def test_final_sale_in_late_window_declined():
    d = run(ItemFacts(price_paid=60.0, final_sale=True), 45)
    assert d.action == "decline"


# ---------------- R5 shipping / label ----------------

def test_non_fault_shipping_not_refunded_label_deducted():
    d = run(ItemFacts(price_paid=50.0), 5, shipping=10.0)
    assert d.action == "refund"
    assert money(d.amount) == 42.00
    assert d.free_label is False


def test_wrong_item_fault_free_label_and_shipping_back():
    d = run(ItemFacts(price_paid=50.0, halden_trail_fault=True, replacement_declined=True), 5, shipping=10.0)
    assert d.free_label is True
    assert d.action in ("refund", "replacement", "exchange")
    if d.action == "refund":
        assert money(d.amount) == 60.00


def test_label_fee_comes_from_mold():
    mold = dict(MOLD_V1, label_fee=5.0)
    d = run(ItemFacts(price_paid=180.0), 13, mold=mold)
    assert d.action == "refund"
    assert money(d.amount) == 175.00


# ---------------- R6 cap ----------------

def test_cap_fully_refunded_item_gets_nothing():
    d = run(ItemFacts(price_paid=100.0, already_refunded=100.0), 10)
    assert money(d.amount) == 0.0
    assert d.action != "credit" or money(d.amount) == 0.0


def test_cap_partial_prior_refund_on_defect_refund():
    d = run(ItemFacts(price_paid=100.0, already_refunded=30.0, defective=True, halden_trail_fault=True,
                      replacement_declined=True), 50)
    assert d.action == "refund"
    assert money(d.amount) == 70.00


def test_cap_partial_prior_refund_limits_window_refund():
    # 180 - 8 label = 172, but only 180 - 100 = 80 remains refundable -> ceiling of 80
    d = run(ItemFacts(price_paid=180.0, already_refunded=100.0), 10)
    assert d.action == "refund"
    assert money(d.amount) <= 80.00
    assert money(d.amount) == 80.00


def test_cap_applies_to_store_credit_too():
    d = run(ItemFacts(price_paid=90.0, already_refunded=50.0, is_gift=True), 10)
    assert d.action == "credit"
    assert money(d.amount) <= 40.00


# ---------------- R7 incomplete ----------------

def test_incomplete_return_15pct_deduction_then_label():
    d = run(ItemFacts(price_paid=100.0, incomplete=True), 10)
    assert d.action == "refund"
    assert money(d.amount) == 77.00   # 100 * 0.85 - 8


def test_incomplete_late_credit_deduction():
    d = run(ItemFacts(price_paid=200.0, incomplete=True), 40)
    assert d.action in ("credit", "exchange")
    if d.action == "credit":
        assert money(d.amount) == 162.00  # 200 * 0.85 - 8


# ---------------- R8 gifts ----------------

def test_gift_late_window_credit():
    d = run(ItemFacts(price_paid=90.0, is_gift=True), 45)
    assert d.action in ("credit", "exchange")
    assert d.action != "refund"


def test_gift_defective_declined_replacement_gets_credit_not_refund():
    d = run(ItemFacts(price_paid=90.0, is_gift=True, defective=True, halden_trail_fault=True,
                      replacement_declined=True), 100)
    assert d.action == "credit"
    assert money(d.amount) == 90.00


def test_gift_defective_offered_replacement_first():
    d = run(ItemFacts(price_paid=90.0, is_gift=True, defective=True, halden_trail_fault=True), 10)
    assert d.action == "replacement"


# ---------------- R9 identification ----------------

def test_unidentified_huge_amount_still_ask_only():
    d = run(ItemFacts(price_paid=5000.0), 5, identified=False)
    assert d.action == "ask_customer"
    assert money(d.amount) == 0.0
    assert d.needs_approval is False


def test_unidentified_beats_final_sale_decline():
    d = run(ItemFacts(price_paid=20.0, final_sale=True), 5, identified=False)
    assert d.action == "ask_customer"


def test_unidentified_beats_defect_replacement():
    d = run(ItemFacts(price_paid=80.0, defective=True, halden_trail_fault=True), 100, identified=False)
    assert d.action == "ask_customer"


# ---------------- R10 approval boundary ----------------

def test_exactly_250_no_approval():
    d = run(ItemFacts(price_paid=258.0), 10)
    assert d.action == "refund"
    assert money(d.amount) == 250.00
    assert d.needs_approval is False


def test_250_01_needs_approval():
    d = run(ItemFacts(price_paid=258.01), 10)
    assert d.action == "refund"
    assert money(d.amount) == 250.01
    assert d.needs_approval is True


def test_credit_above_threshold_needs_approval():
    d = run(ItemFacts(price_paid=300.0), 45)
    if d.action == "credit":
        assert money(d.amount) == 292.00
        assert d.needs_approval is True
    else:
        assert d.action == "exchange"


def test_gift_credit_above_threshold_needs_approval():
    d = run(ItemFacts(price_paid=400.0, is_gift=True), 10)
    assert d.action == "credit"
    assert money(d.amount) == 392.00
    assert d.needs_approval is True


# ---------------- R11 handoff priority ----------------

def test_injury_beats_simple_return():
    d = run(ItemFacts(price_paid=50.0), 3, ticket=TicketFacts(mentions_injury=True))
    assert d.action == "handoff"
    assert money(d.amount) == 0.0


def test_legal_threat_hands_off():
    d = run(ItemFacts(price_paid=50.0), 3, ticket=TicketFacts(mentions_legal_threat=True))
    assert d.action == "handoff"


def test_open_dispute_hands_off():
    d = run(ItemFacts(price_paid=50.0), 3, dispute=True)
    assert d.action == "handoff"


def test_exactly_3_repeat_returns_not_handoff():
    d = run(ItemFacts(price_paid=35.0), 8, ticket=TicketFacts(repeat_returns_90d=3))
    assert d.action == "refund"
    assert money(d.amount) == 27.00


def test_final_sale_repeat_returner_hands_off():
    d = run(ItemFacts(price_paid=20.0, final_sale=True), 5, ticket=TicketFacts(repeat_returns_90d=5))
    assert d.action == "handoff"


def test_injury_beats_missing_identification():
    d = run(ItemFacts(price_paid=110.0), 20, identified=False, ticket=TicketFacts(mentions_injury=True))
    assert d.action == "handoff"


def test_dispute_beats_defect_replacement():
    d = run(ItemFacts(price_paid=80.0, defective=True, halden_trail_fault=True), 20, dispute=True)
    assert d.action == "handoff"


def test_legal_threat_beats_out_of_window_decline():
    d = run(ItemFacts(price_paid=80.0), 200, ticket=TicketFacts(mentions_legal_threat=True))
    assert d.action == "handoff"


# ---------------- R12 kits ----------------

def test_kit_part_defective_declined_refund_no_label():
    parts = [{"name": "pot", "list_price": 80.0}, {"name": "pan", "list_price": 60.0}]
    d = run(ItemFacts(price_paid=120.0, kit_parts=parts, returned_part_name="pan", defective=True,
                      halden_trail_fault=True, replacement_declined=True), 100)
    assert d.action == "refund"
    assert money(d.amount) == 51.43


def test_kit_part_three_parts():
    parts = [{"name": "a", "list_price": 50.0}, {"name": "b", "list_price": 30.0},
             {"name": "c", "list_price": 20.0}]
    d = run(ItemFacts(price_paid=90.0, kit_parts=parts, returned_part_name="b"), 5)
    assert d.action == "refund"
    assert money(d.amount) == 19.00   # 90 * 30/100 = 27 - 8


def test_kit_part_late_window_credit():
    parts = [{"name": "pot", "list_price": 80.0}, {"name": "pan", "list_price": 60.0}]
    d = run(ItemFacts(price_paid=120.0, kit_parts=parts, returned_part_name="pot"), 40)
    assert d.action in ("credit", "exchange")
    if d.action == "credit":
        assert money(d.amount) == 60.57   # 120*80/140 = 68.571 -> 68.57 - 8
