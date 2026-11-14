"""Module 10: Project-wise Monthly Profit Margin Report (with USD->INR FX Conversion)."""

import csv
import os
from collections import defaultdict
from decimal import Decimal
from typing import Any

from modules.billing import ZERO, fmt_dec, round_money
from modules.entities import MasterDataStore


COUNTABLE_COST_STATUSES = {
    "VALID",
    "LATE_NEXT_CYCLE",
    "UNBILLED_OVER_CAP",
    "UNRATED",
}


def generate_margin_for_month(
    db,
    store: MasterDataStore,
    month: str,
    validation_docs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Compute and store project-wise monthly profit margin in INR.
    USD invoice revenue is converted to INR using the month-end rate in fx_rates.csv.
    """
    cost_by_project: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for doc in validation_docs:
        if doc["work_date"][:7] != month:
            continue
        if doc["task_type"] not in ("BILLABLE", "NON_BILLABLE"):
            continue
        if doc["status"] not in COUNTABLE_COST_STATUSES:
            continue
        pid = doc["project_id"]
        if not pid:
            continue
        consultant = store.get_consultant(doc["consultant_id"])
        if not consultant:
            continue
        hrs = Decimal(doc["hours"])
        cost_rate = Decimal(consultant["cost_rate"])
        cost_by_project[pid] += round_money(hrs * cost_rate, "INR")

    rows: list[dict[str, Any]] = []
    for pid in sorted(store.projects.keys()):
        inv = db.invoices.find_one({"project_id": pid, "month": month}, {"_id": 0})
        if inv and inv["status"] != "BLOCKED_UNRATED":
            taxable = Decimal(inv["taxable_amount"])
            currency = inv["currency"]
            fx_rate = store.get_fx_rate(month, currency)
            revenue_inr = round_money(taxable * fx_rate, "INR")
        else:
            revenue_inr = ZERO

        cost_inr = round_money(cost_by_project[pid], "INR")
        margin_inr = round_money(revenue_inr - cost_inr, "INR")
        if revenue_inr > ZERO:
            margin_pct = round_money((margin_inr / revenue_inr) * Decimal("100"), "INR")
        else:
            margin_pct = ZERO

        doc_out = {
            "month": month,
            "project_id": pid,
            "revenue_inr": fmt_dec(revenue_inr),
            "cost_inr": fmt_dec(cost_inr),
            "margin_inr": fmt_dec(margin_inr),
            "margin_pct": fmt_dec(margin_pct),
        }
        db.margin_reports.replace_one(
            {"month": month, "project_id": pid}, doc_out, upsert=True
        )
        rows.append(doc_out)

    return rows


def export_margin_csv(db, output_dir: str) -> str:
    """Export margin.csv sorted by (month, project_id)."""
    os.makedirs(output_dir, exist_ok=True)
    out_path = os.path.join(output_dir, "margin.csv")
    docs = list(
        db.margin_reports.find({}, {"_id": 0}).sort([("month", 1), ("project_id", 1)])
    )
    with open(out_path, mode="w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["month", "project_id", "revenue_inr", "cost_inr", "margin_inr", "margin_pct"]
        )
        for doc in docs:
            writer.writerow(
                [
                    doc["month"],
                    doc["project_id"],
                    doc["revenue_inr"],
                    doc["cost_inr"],
                    doc["margin_inr"],
                    doc["margin_pct"],
                ]
            )
    return out_path
