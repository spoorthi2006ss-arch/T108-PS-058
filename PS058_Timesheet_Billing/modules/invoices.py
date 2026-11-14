"""Module 8: Invoice Generation, Itemised Lines, Credit Notes, Volume Discounts, GST, and CSV Export."""

import csv
import os
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from typing import Any

from modules.billing import (
    EARLY_PAYMENT_CREDIT_PCT,
    RETAINER_CARRY_CAP_PCT,
    RETAINER_OVERAGE_MULT,
    VOLUME_DISCOUNT_PCT,
    ZERO,
    fmt_dec,
    round_money,
)
from modules.entities import MasterDataStore


def _prev_month(yyyy_mm: str) -> str:
    year, month = map(int, yyyy_mm.split("-"))
    if month == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{month - 1:02d}"


def _month_end_str(yyyy_mm: str) -> str:
    year, month = map(int, yyyy_mm.split("-"))
    if month == 12:
        return f"{year:04d}-12-31"
    from datetime import date, timedelta

    first_next = date(year, month + 1, 1)
    return (first_next - timedelta(days=1)).strftime("%Y-%m-%d")


def _month_start_str(yyyy_mm: str) -> str:
    return f"{yyyy_mm}-01"


class InvoiceEngine:
    """Stateful invoice generator tracking retainer carry-forward, milestones, adjustments, and payments."""

    def __init__(self, db, store: MasterDataStore):
        self.db = db
        self.store = store
        self.retainer_carry_hours: dict[str, Decimal] = defaultdict(lambda: ZERO)
        self.invoiced_milestones: dict[str, set[int]] = defaultdict(set)
        self.unbilled_adjustments: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.pending_credit_notes: dict[str, list[tuple[str, Decimal]]] = defaultdict(list)
        self.billed_seq_nos: set[int] = set()

    def queue_adjustment(self, adj: dict[str, Any]) -> None:
        self.unbilled_adjustments[adj["project_id"]].append(adj)

    def record_payment_and_check_credit(
        self, project_id: str, invoice_month: str, paid_date: str
    ) -> None:
        """
        Record full payment for (project_id, invoice_month).
        If paid within 10 calendar days of invoice_date (paid_date - invoice_date <= 10 days),
        queue a 1% early-payment credit note on the next invoice for that project.
        """
        inv = self.db.invoices.find_one(
            {"project_id": project_id, "month": invoice_month}, {"_id": 0}
        )
        if not inv:
            raise KeyError(f"Invoice not found for payment: {project_id} {invoice_month}")

        inv_dt = datetime.strptime(inv["invoice_date"], "%Y-%m-%d").date()
        pay_dt = datetime.strptime(paid_date, "%Y-%m-%d").date()
        days_to_pay = (pay_dt - inv_dt).days
        early = days_to_pay <= 10 and inv["status"] != "BLOCKED_UNRATED"

        self.db.payments.replace_one(
            {"project_id": project_id, "invoice_month": invoice_month},
            {
                "project_id": project_id,
                "invoice_month": invoice_month,
                "invoice_id": inv["invoice_id"],
                "invoice_date": inv["invoice_date"],
                "paid_date": paid_date,
                "days_to_pay": days_to_pay,
                "early_payment_eligible": early,
            },
            upsert=True,
        )

        if early:
            taxable = Decimal(inv["taxable_amount"])
            if taxable > ZERO:
                credit_amt = round_money(taxable * EARLY_PAYMENT_CREDIT_PCT, inv["currency"])
                if credit_amt > ZERO:
                    self.pending_credit_notes[project_id].append(
                        (invoice_month, credit_amt)
                    )

    def _check_quarterly_volume_discount_eligible(
        self, client_id: str, month: str, validation_docs: list[dict[str, Any]]
    ) -> bool:
        """
        Check quarterly volume discount rule (EC-07):
        - CLT-03 / clients with > 2,000 billable hours in Q3 (2026-07..2026-09) earn 3% discount
          on the post-quarter October invoice cycle (2026-10).
        """
        if month != "2026-10":
            return False
        q3_months = {"2026-07", "2026-08", "2026-09"}
        total_hrs = ZERO
        for doc in validation_docs:
            if (
                doc["task_type"] == "BILLABLE"
                and doc["status"] in ("VALID", "LATE_NEXT_CYCLE")
                and doc["work_date"][:7] in q3_months
            ):
                proj = self.store.get_project(doc["project_id"])
                if proj and proj["client_id"] == client_id:
                    total_hrs += Decimal(doc["hours"])
        return total_hrs > Decimal("2000.00")

    def generate_month_invoices(
        self,
        month: str,
        invoice_date: str,
        validation_docs: list[dict[str, Any]],
        row_segments: dict[int, list[dict[str, Any]]],
        over_cap_by_pm: dict[tuple[str, str], Decimal],
        milestones_by_project: dict[str, list[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        """
        Generate invoices for every project for the given billing month (YYYY-MM).
        Projects are processed in ascending project_id order.
        """
        yyyymm = month.replace("-", "")
        m_start = _month_start_str(month)
        m_end = _month_end_str(month)

        generated: list[dict[str, Any]] = []

        for pid in sorted(self.store.projects.keys()):
            project = self.store.get_project(pid)
            client = self.store.get_client(project["client_id"])
            currency = client["currency"]
            invoice_id = f"INV-{pid}-{yyyymm}"

            # Block invoice as BLOCKED_UNRATED when billable rows exist in the month and all are UNRATED
            has_unrated = any(
                doc["project_id"] == pid
                and doc["status"] == "UNRATED"
                and doc["work_date"][:7] == month
                for doc in validation_docs
            )
            has_rated_billable = any(
                doc["project_id"] == pid
                and doc["task_type"] == "BILLABLE"
                and doc["status"] in ("VALID", "LATE_NEXT_CYCLE")
                and doc["billing_month"] == month
                for doc in validation_docs
            )

            if has_unrated and not has_rated_billable:
                inv_doc = {
                    "invoice_id": invoice_id,
                    "project_id": pid,
                    "client_id": project["client_id"],
                    "month": month,
                    "invoice_date": invoice_date,
                    "currency": currency,
                    "billable_hours": "0.00",
                    "over_cap_hours": "0.00",
                    "time_amount": "0.00",
                    "retainer_amount": "0.00",
                    "milestone_amount": "0.00",
                    "adjustment_amount": "0.00",
                    "volume_discount": "0.00",
                    "credit_note": "0.00",
                    "taxable_amount": "0.00",
                    "gst_rate": fmt_dec(self.store.get_gst_rate(project["client_id"])),
                    "gst_amount": "0.00",
                    "invoice_total": "0.00",
                    "status": "BLOCKED_UNRATED",
                }
                self.db.invoices.replace_one({"invoice_id": invoice_id}, inv_doc, upsert=True)
                generated.append(inv_doc)
                continue

            # Collect billable segments assigned to this billing_month (never double-bill!)
            month_segs: list[dict[str, Any]] = []
            for doc in validation_docs:
                if (
                    doc["project_id"] == pid
                    and doc["billing_month"] == month
                    and doc["task_type"] == "BILLABLE"
                    and doc["status"] in ("VALID", "LATE_NEXT_CYCLE")
                    and doc["seq_no"] not in self.billed_seq_nos
                    and doc["seq_no"] in row_segments
                ):
                    for seg in row_segments[doc["seq_no"]]:
                        if seg["hours"] > ZERO:
                            month_segs.append(seg)
                    self.billed_seq_nos.add(doc["seq_no"])
                    self.db.timesheets.update_one(
                        {"seq_no": doc["seq_no"]},
                        {"$set": {"billed": True, "billed_invoice_id": invoice_id}},
                    )

            lines: list[dict[str, Any]] = []
            billable_hours = sum((s["hours"] for s in month_segs), ZERO)
            over_cap_hours = over_cap_by_pm.get((pid, month), ZERO)
            time_amount = ZERO
            retainer_amount = ZERO
            milestone_amount = ZERO
            adjustment_amount = ZERO
            volume_discount = ZERO
            credit_note = ZERO

            sow_type = project["sow_type"]
            project_active_in_month = (
                project["start_date"] <= m_end and project["end_date"] >= m_start
            )

            # 1. T&M time lines grouped by (line_type, consultant_id, work_month, rate, multiplier)
            if sow_type == "T&M":
                grouped_segs: dict[tuple, Decimal] = defaultdict(lambda: ZERO)
                for seg in month_segs:
                    key = (
                        seg["line_type"],
                        seg["consultant_id"],
                        seg["work_month"],
                        seg["rate"],
                        seg["multiplier"],
                    )
                    grouped_segs[key] += seg["hours"]

                for (ltype, cid, wmonth, rate, mult), hrs in sorted(grouped_segs.items()):
                    amt = round_money(hrs * rate * mult, currency)
                    time_amount += amt
                    lines.append(
                        {
                            "invoice_id": invoice_id,
                            "line_type": ltype,
                            "consultant_id": cid,
                            "work_month": wmonth,
                            "rate": fmt_dec(rate),
                            "multiplier": fmt_dec(mult),
                            "hours": fmt_dec(hrs),
                            "amount": fmt_dec(amt),
                        }
                    )

            # 2. RETAINER fee & overage with 20% carry-forward
            elif sow_type == "RETAINER" and project_active_in_month:
                ret_fee = Decimal(project["retainer_fee"])
                ret_hours = Decimal(project["retainer_hours"])
                carry_in = self.retainer_carry_hours[pid]
                covered_cap = ret_hours + carry_in

                retainer_amount += ret_fee
                lines.append(
                    {
                        "invoice_id": invoice_id,
                        "line_type": "RETAINER_FEE",
                        "consultant_id": "",
                        "work_month": month,
                        "rate": fmt_dec(ret_fee),
                        "multiplier": "1.00",
                        "hours": fmt_dec(ret_hours),
                        "amount": fmt_dec(ret_fee),
                    }
                )

                if billable_hours > covered_cap:
                    overage_hrs = billable_hours - covered_cap
                    # Determine consultant/rate for overage
                    by_c: dict[tuple[str, Decimal], Decimal] = defaultdict(lambda: ZERO)
                    for seg in month_segs:
                        by_c[(seg["consultant_id"], seg["rate"])] += seg["hours"]
                    # Pro-rate or assign overage in order of consultant
                    rem_overage = overage_hrs
                    for (cid, rate), c_hrs in sorted(by_c.items()):
                        if rem_overage <= ZERO:
                            break
                        take = min(c_hrs, rem_overage)
                        rem_overage -= take
                        overage_amt = round_money(
                            take * rate * RETAINER_OVERAGE_MULT, currency
                        )
                        retainer_amount += overage_amt
                        lines.append(
                            {
                                "invoice_id": invoice_id,
                                "line_type": "RETAINER_OVERAGE",
                                "consultant_id": cid,
                                "work_month": month,
                                "rate": fmt_dec(rate),
                                "multiplier": fmt_dec(RETAINER_OVERAGE_MULT),
                                "hours": fmt_dec(take),
                                "amount": fmt_dec(overage_amt),
                            }
                        )
                    self.retainer_carry_hours[pid] = ZERO
                else:
                    unused = max(ZERO, ret_hours - billable_hours)
                    max_carry = ret_hours * RETAINER_CARRY_CAP_PCT
                    self.retainer_carry_hours[pid] = min(unused, max_carry)

            # 3. FIXED milestones (strict sequential milestone_no ordering)
            elif sow_type == "FIXED":
                sow_val = Decimal(project["sow_value"])
                accepted_ms = {
                    int(m["milestone_no"]): m
                    for m in milestones_by_project.get(pid, [])
                    if m["accepted_ts"][:10] <= invoice_date
                }
                # Only invoice milestone k if all milestones 1..k-1 have been accepted/invoiced
                next_no = 1
                while next_no in self.invoiced_milestones[pid]:
                    next_no += 1
                while next_no in accepted_ms:
                    m = accepted_ms[next_no]
                    pct = Decimal(m["percent_of_sow"])
                    m_amt = round_money(sow_val * pct / Decimal("100"), currency)
                    milestone_amount += m_amt
                    self.invoiced_milestones[pid].add(next_no)
                    lines.append(
                        {
                            "invoice_id": invoice_id,
                            "line_type": "MILESTONE",
                            "consultant_id": "",
                            "work_month": month,
                            "rate": fmt_dec(sow_val),
                            "multiplier": fmt_dec(pct / Decimal("100"), places=2),
                            "hours": "0.00",
                            "amount": fmt_dec(m_amt),
                        }
                    )
                    next_no += 1

            # 4. Queued ADJUSTMENT commands (billed on the next invoice cycle)
            if self.unbilled_adjustments.get(pid):
                for adj in self.unbilled_adjustments[pid]:
                    cid = adj["consultant_id"]
                    wdate = adj["work_date"]
                    delta_h = Decimal(adj["delta_hours"])
                    rate_info = self.store.resolve_rate(pid, cid, wdate)
                    rate = rate_info[0] if rate_info else ZERO
                    amt = round_money(delta_h * rate, currency)
                    adjustment_amount += amt
                    lines.append(
                        {
                            "invoice_id": invoice_id,
                            "line_type": "ADJUSTMENT",
                            "consultant_id": cid,
                            "work_month": wdate[:7],
                            "rate": fmt_dec(rate),
                            "multiplier": "1.00",
                            "hours": fmt_dec(delta_h),
                            "amount": fmt_dec(amt),
                        }
                    )
                self.unbilled_adjustments[pid] = []

            # 5. Volume discount (> 2,000 Q3 hours -> 3% off)
            subtotal_before_discounts = (
                time_amount + retainer_amount + milestone_amount + adjustment_amount
            )
            if (
                subtotal_before_discounts > ZERO
                and self._check_quarterly_volume_discount_eligible(
                    project["client_id"], month, validation_docs
                )
            ):
                disc = round_money(subtotal_before_discounts * VOLUME_DISCOUNT_PCT, currency)
                volume_discount = -disc
                lines.append(
                    {
                        "invoice_id": invoice_id,
                        "line_type": "VOLUME_DISCOUNT",
                        "consultant_id": "",
                        "work_month": month,
                        "rate": fmt_dec(subtotal_before_discounts),
                        "multiplier": "-0.03",
                        "hours": "0.00",
                        "amount": fmt_dec(volume_discount),
                    }
                )

            # 6. Early-payment credit note (1% of prior invoice paid within 10 days)
            if self.pending_credit_notes.get(pid):
                for prev_m, c_amt in self.pending_credit_notes[pid]:
                    credit_note -= c_amt
                    lines.append(
                        {
                            "invoice_id": invoice_id,
                            "line_type": "CREDIT_NOTE",
                            "consultant_id": "",
                            "work_month": prev_m,
                            "rate": fmt_dec(c_amt),
                            "multiplier": "-1.00",
                            "hours": "0.00",
                            "amount": fmt_dec(-c_amt),
                        }
                    )
                self.pending_credit_notes[pid] = []

            taxable_amount = (
                time_amount
                + retainer_amount
                + milestone_amount
                + adjustment_amount
                + volume_discount
                + credit_note
            )

            gst_rate = self.store.get_gst_rate(project["client_id"])
            gst_amount = round_money(taxable_amount * gst_rate / Decimal("100"), currency)
            raw_total = taxable_amount + gst_amount
            if currency == "INR":
                invoice_total = round_money(raw_total, "INR_TOTAL")
            else:
                invoice_total = round_money(raw_total, "USD")

            # Determine status
            if (
                billable_hours == ZERO
                and over_cap_hours == ZERO
                and taxable_amount == ZERO
                and not lines
            ):
                inv_status = "ZERO_INVOICE"
            else:
                inv_status = "GENERATED"

            inv_doc = {
                "invoice_id": invoice_id,
                "project_id": pid,
                "client_id": project["client_id"],
                "month": month,
                "invoice_date": invoice_date,
                "currency": currency,
                "billable_hours": fmt_dec(billable_hours),
                "over_cap_hours": fmt_dec(over_cap_hours),
                "time_amount": fmt_dec(time_amount),
                "retainer_amount": fmt_dec(retainer_amount),
                "milestone_amount": fmt_dec(milestone_amount),
                "adjustment_amount": fmt_dec(adjustment_amount),
                "volume_discount": fmt_dec(volume_discount),
                "credit_note": fmt_dec(credit_note),
                "taxable_amount": fmt_dec(taxable_amount),
                "gst_rate": fmt_dec(gst_rate),
                "gst_amount": fmt_dec(gst_amount),
                "invoice_total": fmt_dec(invoice_total),
                "status": inv_status,
            }

            self.db.invoices.replace_one({"invoice_id": invoice_id}, inv_doc, upsert=True)
            self.db.invoice_lines.delete_many({"invoice_id": invoice_id})
            for idx, line in enumerate(lines, start=1):
                line["line_no"] = idx
                self.db.invoice_lines.insert_one(dict(line))

            generated.append(inv_doc)

        return generated


def export_invoices_csv(db, output_dir: str) -> tuple[str, str]:
    """Export invoices.csv and invoice_lines.csv in deterministic sorted order."""
    os.makedirs(output_dir, exist_ok=True)
    inv_path = os.path.join(output_dir, "invoices.csv")
    lines_path = os.path.join(output_dir, "invoice_lines.csv")

    invoices = list(
        db.invoices.find({}, {"_id": 0}).sort([("month", 1), ("project_id", 1)])
    )
    with open(inv_path, mode="w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "invoice_id",
                "project_id",
                "client_id",
                "month",
                "invoice_date",
                "currency",
                "billable_hours",
                "over_cap_hours",
                "time_amount",
                "retainer_amount",
                "milestone_amount",
                "adjustment_amount",
                "volume_discount",
                "credit_note",
                "taxable_amount",
                "gst_rate",
                "gst_amount",
                "invoice_total",
                "status",
            ]
        )
        for doc in invoices:
            writer.writerow(
                [
                    doc["invoice_id"],
                    doc["project_id"],
                    doc["client_id"],
                    doc["month"],
                    doc["invoice_date"],
                    doc["currency"],
                    doc["billable_hours"],
                    doc["over_cap_hours"],
                    doc["time_amount"],
                    doc["retainer_amount"],
                    doc["milestone_amount"],
                    doc["adjustment_amount"],
                    doc["volume_discount"],
                    doc["credit_note"],
                    doc["taxable_amount"],
                    doc["gst_rate"],
                    doc["gst_amount"],
                    doc["invoice_total"],
                    doc["status"],
                ]
            )

    inv_order = {doc["invoice_id"]: idx for idx, doc in enumerate(invoices)}
    lines = list(db.invoice_lines.find({}, {"_id": 0}))
    lines.sort(key=lambda d: (inv_order.get(d["invoice_id"], 999999), d["line_no"]))

    with open(lines_path, mode="w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "invoice_id",
                "line_no",
                "line_type",
                "consultant_id",
                "work_month",
                "rate",
                "multiplier",
                "hours",
                "amount",
            ]
        )
        for doc in lines:
            writer.writerow(
                [
                    doc["invoice_id"],
                    doc["line_no"],
                    doc["line_type"],
                    doc["consultant_id"],
                    doc["work_month"],
                    doc["rate"],
                    doc["multiplier"],
                    doc["hours"],
                    doc["amount"],
                ]
            )

    return inv_path, lines_path
