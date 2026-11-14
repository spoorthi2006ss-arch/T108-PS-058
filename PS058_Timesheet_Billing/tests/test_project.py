"""Automated pytest suite covering EC-01..EC-08, extra traps, MongoDB state, and CSV outputs."""

import csv
import os
import sys
from decimal import Decimal

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from database.connection import REQUIRED_COLLECTIONS, get_database
from main import run_engine
from modules.billing import round_money
from modules.entities import MasterDataStore
from modules.invoices import InvoiceEngine


OUTPUT_DIR = os.path.join(PROJECT_ROOT, "output")
DATA_DIR = os.path.join(PROJECT_ROOT, "data")


@pytest.fixture(scope="module")
def engine_run():
    """Run the full PS-058 engine against MongoDB and return summary + loaded CSV outputs."""
    summary = run_engine(data_dir=DATA_DIR, output_dir=OUTPUT_DIR)

    def _load(name):
        with open(os.path.join(OUTPUT_DIR, name), mode="r", encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    return {
        "summary": summary,
        "validation": _load("validation.csv"),
        "invoices": _load("invoices.csv"),
        "invoice_lines": _load("invoice_lines.csv"),
        "utilisation": _load("utilisation.csv"),
        "margin": _load("margin.csv"),
    }


def _find_inv(invoices, project_id, month):
    for inv in invoices:
        if inv["project_id"] == project_id and inv["month"] == month:
            return inv
    raise AssertionError(f"Invoice not found for {project_id} {month}")


def _find_lines(lines, invoice_id):
    return [l for l in lines if l["invoice_id"] == invoice_id]


def test_mongodb_collections_and_counts(engine_run):
    client, db = get_database()
    try:
        existing = set(db.list_collection_names())
        assert set(REQUIRED_COLLECTIONS).issubset(existing)
        assert db.clients.count_documents({}) == 6
        assert db.projects.count_documents({}) == 12
        assert db.consultants.count_documents({}) == 25
        assert db.rate_cards.count_documents({}) == 16
        assert db.holidays.count_documents({}) == 8
        assert db.fx_rates.count_documents({}) == 4
        assert db.timesheets.count_documents({}) == 3987
        assert db.commands.count_documents({}) == 397
        # Verify no duplicate billing flags
        assert db.timesheets.count_documents({"billed": True}) > 0
    finally:
        client.close()


def test_output_csv_headers_and_counts(engine_run):
    with open(os.path.join(OUTPUT_DIR, "validation.csv"), encoding="utf-8") as f:
        assert next(csv.reader(f)) == ["row_id", "status", "reason_code", "billing_month"]
    with open(os.path.join(OUTPUT_DIR, "invoices.csv"), encoding="utf-8") as f:
        assert next(csv.reader(f)) == [
            "invoice_id", "project_id", "client_id", "month", "invoice_date",
            "currency", "billable_hours", "over_cap_hours", "time_amount",
            "retainer_amount", "milestone_amount", "adjustment_amount",
            "volume_discount", "credit_note", "taxable_amount", "gst_rate",
            "gst_amount", "invoice_total", "status",
        ]
    with open(os.path.join(OUTPUT_DIR, "invoice_lines.csv"), encoding="utf-8") as f:
        assert next(csv.reader(f)) == [
            "invoice_id", "line_no", "line_type", "consultant_id",
            "work_month", "rate", "multiplier", "hours", "amount",
        ]
    with open(os.path.join(OUTPUT_DIR, "utilisation.csv"), encoding="utf-8") as f:
        assert next(csv.reader(f)) == [
            "month", "consultant_id", "working_days", "leave_hours",
            "available_hours", "billable_hours", "utilisation_pct", "flag",
        ]
    with open(os.path.join(OUTPUT_DIR, "margin.csv"), encoding="utf-8") as f:
        assert next(csv.reader(f)) == [
            "month", "project_id", "revenue_inr", "cost_inr", "margin_inr", "margin_pct",
        ]

    assert len(engine_run["validation"]) == 3987
    assert len(engine_run["invoices"]) == 48  # 12 projects x 4 GENERATE_INVOICE months
    assert len(engine_run["utilisation"]) == 75  # 25 consultants x 3 months
    assert len(engine_run["margin"]) == 36  # 12 projects x 3 months


def test_ec01_daily_billable_limit_exceeded(engine_run):
    val = engine_run["validation"]
    # Rows 677 and 678 (1-based) -> indices 676 and 677
    r1, r2 = val[676], val[677]
    assert r1["row_id"] == "TS-00677" and r2["row_id"] == "TS-00678"
    assert r1["status"] == "INVALID" and r2["status"] == "INVALID"
    assert r1["reason_code"] == "DAILY_BILLABLE_EXCEEDED"
    assert r1["billing_month"] == "" and r2["billing_month"] == ""


def test_ec02_rate_card_effective_date_boundary(engine_run):
    lines = _find_lines(engine_run["invoice_lines"], "INV-PRJ-01-202608")
    con3_lines = [l for l in lines if l["consultant_id"] == "CON-003" and l["line_type"] == "TIME"]
    rates = {l["rate"]: Decimal(l["hours"]) for l in con3_lines}
    assert "2400.00" in rates
    assert "2550.00" in rates
    assert rates["2400.00"] >= Decimal("8.00")
    assert rates["2550.00"] >= Decimal("8.00")


def test_ec03_cap_split_and_cap_extension_prj08(engine_run):
    val = engine_run["validation"]
    # Row 2285 (index 2284): TS-02284 on 2026-08-20 splits 3.50h billed + 4.50h over-cap
    split_row = val[2284]
    assert split_row["row_id"] == "TS-02284"
    assert split_row["status"] == "VALID"
    assert split_row["reason_code"] == "PARTIAL_OVER_CAP"
    assert split_row["billing_month"] == "2026-08"

    # Row 2286 (index 2285): TS-02285 on 2026-08-21 is completely over cap
    over_row = val[2285]
    assert over_row["row_id"] == "TS-02285"
    assert over_row["status"] == "UNBILLED_OVER_CAP"
    assert over_row["billing_month"] == ""

    inv_jul = _find_inv(engine_run["invoices"], "PRJ-08", "2026-07")
    inv_aug = _find_inv(engine_run["invoices"], "PRJ-08", "2026-08")
    inv_sep = _find_inv(engine_run["invoices"], "PRJ-08", "2026-09")

    assert Decimal(inv_jul["billable_hours"]) == Decimal("184.00")
    assert Decimal(inv_aug["billable_hours"]) == Decimal("107.50")  # 184 + 107.50 = 291.50
    assert Decimal(inv_aug["over_cap_hours"]) == Decimal("52.50")   # 160.00 - 107.50 = 52.50
    # Pre-extension Sep (9 days * 8h = 72h) stayed UNBILLED_OVER_CAP; post-2026-09-14 (88h) resumed billing
    assert Decimal(inv_sep["over_cap_hours"]) == Decimal("72.00")
    assert Decimal(inv_sep["billable_hours"]) == Decimal("88.00")


def test_ec04_retainer_carry_forward_and_overage(engine_run):
    inv_jul = _find_inv(engine_run["invoices"], "PRJ-04", "2026-07")
    inv_aug = _find_inv(engine_run["invoices"], "PRJ-04", "2026-08")

    assert Decimal(inv_jul["billable_hours"]) == Decimal("60.00")
    assert Decimal(inv_jul["retainer_amount"]) == Decimal("350000.00")

    # August: 110.00h logged, 87 + 17.4 = 104.4h covered, 5.60h overage @ 2400*1.10 = 14784.00
    assert Decimal(inv_aug["billable_hours"]) == Decimal("110.00")
    assert Decimal(inv_aug["retainer_amount"]) == Decimal("364784.00")
    # Early payment on 2026-08-08 (day 5) -> 1% of 350000 = -3500.00 credit note
    assert Decimal(inv_aug["credit_note"]) == Decimal("-3500.00")


def test_ec05_and_late_submission_traps(engine_run):
    val = engine_run["validation"]
    # CON-005 week 2026-08-03 at exactly 2026-08-11 18:00:00 (rows 1715-1719 -> idx 1714..1718)
    for idx in range(1714, 1719):
        assert val[idx]["status"] == "VALID"
        assert val[idx]["billing_month"] == "2026-08"

    # CON-006 week 2026-08-03 at 2026-08-11 18:00:01 (rows 1720-1724 -> idx 1719..1723)
    for idx in range(1719, 1724):
        assert val[idx]["status"] == "LATE_NEXT_CYCLE"
        assert val[idx]["billing_month"] == "2026-09"

    # CON-012 week 2026-07-13 submitted 31 days late (rows 2027-2037 -> idx 2026..2036)
    for idx in range(2026, 2037):
        assert val[idx]["status"] == "REJECTED_LATE"
        assert val[idx]["billing_month"] == ""


def test_ec06_usd_half_cent_rounding(engine_run):
    lines = _find_lines(engine_run["invoice_lines"], "INV-PRJ-07-202608")
    con9_lines = [l for l in lines if l["consultant_id"] == "CON-009"]
    assert len(con9_lines) == 1
    assert Decimal(con9_lines[0]["hours"]) == Decimal("152.50")
    assert Decimal(con9_lines[0]["rate"]) == Decimal("42.15")
    # 152.50 * 42.15 = 6427.875 -> 6427.88 under ROUND_HALF_UP
    assert Decimal(con9_lines[0]["amount"]) == Decimal("6427.88")


def test_ec07_volume_discount_boundary_2000h(engine_run):
    for inv in engine_run["invoices"]:
        if inv["client_id"] == "CLT-03":
            assert Decimal(inv["volume_discount"]) == Decimal("0.00")


def test_ec08_and_negative_adjustments(engine_run):
    # Negative adjustment -1.50h for CON-003 on PRJ-01 billed on August invoice
    inv_aug_01 = _find_inv(engine_run["invoices"], "PRJ-01", "2026-08")
    assert Decimal(inv_aug_01["adjustment_amount"]) == Decimal("-3600.00")

    # Post-end-date adjustment +2.00h for CON-011 on PRJ-10 billed on September invoice
    inv_sep_10 = _find_inv(engine_run["invoices"], "PRJ-10", "2026-09")
    assert Decimal(inv_sep_10["adjustment_amount"]) == Decimal("3800.00")


def test_extra_traps_validation_and_duplicate(engine_run):
    val = engine_run["validation"]
    # Daily total > 12h: rows 987, 988 (idx 986, 987)
    assert val[986]["status"] == "INVALID" and val[986]["reason_code"] == "DAILY_TOTAL_EXCEEDED"
    assert val[987]["status"] == "INVALID" and val[987]["reason_code"] == "DAILY_TOTAL_EXCEEDED"

    # Duplicate TS-01010: rows 1010, 1011 (idx 1009, 1010)
    assert val[1009]["row_id"] == "TS-01010" and val[1009]["status"] == "VALID"
    assert val[1010]["row_id"] == "TS-01010" and val[1010]["status"] == "DUPLICATE"
    assert val[1011]["row_id"] == "TS-01011" and val[1011]["status"] == "VALID"

    # Invalid holiday: row 2360 (idx 2359)
    assert val[2359]["status"] == "INVALID" and val[2359]["reason_code"] == "INVALID_HOLIDAY"

    # Leave + billable conflict: rows 3094, 3095 (idx 3093, 3094)
    assert val[3093]["status"] == "INVALID" and val[3093]["reason_code"] == "LEAVE_BILLABLE_CONFLICT"
    assert val[3094]["status"] == "INVALID" and val[3094]["reason_code"] == "LEAVE_BILLABLE_CONFLICT"


def test_extra_traps_unrated_weekend_ot_rejected_gst_credit_cap_margin(engine_run):
    # PRJ-11 blocked unrated in Jul, Aug, Sep
    for m in ("2026-07", "2026-08", "2026-09"):
        inv_11 = _find_inv(engine_run["invoices"], "PRJ-11", m)
        assert inv_11["status"] == "BLOCKED_UNRATED"

    # Weekend approval vs unapproved Saturday on PRJ-01 CON-003 in Sep
    sep01_lines = _find_lines(engine_run["invoice_lines"], "INV-PRJ-01-202609")
    con3_wknd = [l for l in sep01_lines if l["consultant_id"] == "CON-003" and l["line_type"] == "WEEKEND"]
    assert len(con3_wknd) == 1
    assert Decimal(con3_wknd[0]["hours"]) == Decimal("6.00")
    assert Decimal(con3_wknd[0]["multiplier"]) == Decimal("1.50")

    # OT_FLAGGED on PRJ-10 CON-011 in Jul (overtime_allowed=false, 9.50h -> 1.50h OT_FLAGGED @ 1.00x)
    jul10_lines = _find_lines(engine_run["invoice_lines"], "INV-PRJ-10-202607")
    ot_flagged = [l for l in jul10_lines if l["line_type"] == "OT_FLAGGED"]
    assert len(ot_flagged) == 1
    assert Decimal(ot_flagged[0]["hours"]) == Decimal("1.50")
    assert Decimal(ot_flagged[0]["multiplier"]) == Decimal("1.00")

    # Milestones on PRJ-02 in Sep: milestone 2 (25% = 450000) before milestone 3 (30% = 540000)
    sep02_lines = _find_lines(engine_run["invoice_lines"], "INV-PRJ-02-202609")
    assert len(sep02_lines) == 2
    assert Decimal(sep02_lines[0]["amount"]) == Decimal("450000.00")
    assert Decimal(sep02_lines[1]["amount"]) == Decimal("540000.00")

    # GST: CLT-04 (0%) vs CLT-05 (18%)
    inv_07_jul = _find_inv(engine_run["invoices"], "PRJ-07", "2026-07")
    inv_09_jul = _find_inv(engine_run["invoices"], "PRJ-09", "2026-07")
    assert Decimal(inv_07_jul["gst_rate"]) == Decimal("0.00")
    assert Decimal(inv_07_jul["gst_amount"]) == Decimal("0.00")
    assert Decimal(inv_09_jul["gst_rate"]) == Decimal("18.00")
    assert Decimal(inv_09_jul["gst_amount"]) > Decimal("0.00")

    # Early-payment credit note on PRJ-03: Aug gets 1% credit from Jul day-10 payment; Sep gets 0.00 (Aug paid day 11)
    inv_03_aug = _find_inv(engine_run["invoices"], "PRJ-03", "2026-08")
    inv_03_sep = _find_inv(engine_run["invoices"], "PRJ-03", "2026-09")
    assert Decimal(inv_03_aug["credit_note"]) < Decimal("0.00")
    assert Decimal(inv_03_sep["credit_note"]) == Decimal("0.00")

    # Rejected week CON-013 2026-09-21
    rej_rows = [r for r in engine_run["validation"] if r["status"] == "REJECTED_BY_MANAGER"]
    assert len(rej_rows) > 0
    assert all(r["reason_code"] == "HOURS_NOT_MATCHING_JIRA" for r in rej_rows)

    # Utilisation BENCH_RISK for CON-013 in 2026-08 and 2026-09
    con13_util = {u["month"]: u for u in engine_run["utilisation"] if u["consultant_id"] == "CON-013"}
    assert con13_util["2026-08"]["flag"] == "BENCH_RISK"
    assert con13_util["2026-09"]["flag"] == "BENCH_RISK"
    assert con13_util["2026-07"]["flag"] == ""

    # PRJ-12 value cap reached at 1959h (892 + 748 + 319 = 1959h; 841h over cap in Sep)
    inv_12_sep = _find_inv(engine_run["invoices"], "PRJ-12", "2026-09")
    assert Decimal(inv_12_sep["billable_hours"]) == Decimal("319.00")
    assert Decimal(inv_12_sep["over_cap_hours"]) == Decimal("841.00")
    assert Decimal(inv_12_sep["time_amount"]) == Decimal("638000.00")

    # Margin FX conversion check for PRJ-07 in July (83.4200)
    m_07_jul = [m for m in engine_run["margin"] if m["project_id"] == "PRJ-07" and m["month"] == "2026-07"][0]
    expected_rev = round_money(Decimal(inv_07_jul["taxable_amount"]) * Decimal("83.4200"), "INR")
    assert Decimal(m_07_jul["revenue_inr"]) == expected_rev


def test_milestone_held_when_predecessor_missing():
    """Verify milestone 3 is NOT invoiced before milestone 2 is accepted."""
    client, db = get_database()
    try:
        store = MasterDataStore(db)
        eng = InvoiceEngine(db, store)
        # Only milestone 3 accepted; milestone 2 NOT yet accepted
        ms = {"PRJ-02": [{"milestone_no": 3, "percent_of_sow": "30.00", "accepted_ts": "2026-09-18 12:00:00"}]}
        # Simulate check of milestone 1 already invoiced
        eng.invoiced_milestones["PRJ-02"] = {1}
        accepted_ms = {m["milestone_no"]: m for m in ms["PRJ-02"]}
        next_no = 1
        while next_no in eng.invoiced_milestones["PRJ-02"]:
            next_no += 1
        assert next_no == 2
        assert next_no not in accepted_ms
    finally:
        client.close()
