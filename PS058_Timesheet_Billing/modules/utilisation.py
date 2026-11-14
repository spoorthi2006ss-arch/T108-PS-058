"""Module 9: Monthly Consultant Utilisation Report and BENCH_RISK Flagging."""

import calendar
import csv
import os
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from modules.billing import ZERO, fmt_dec, round_money
from modules.entities import MasterDataStore


BENCH_RISK_THRESHOLD = Decimal("60.00")
HOURS_PER_WORKING_DAY = Decimal("8.00")
COUNTABLE_UTIL_STATUSES = {
    "VALID",
    "LATE_NEXT_CYCLE",
    "UNBILLED_OVER_CAP",
    "UNRATED",
}


def count_working_days(
    store: MasterDataStore, consultant_id: str, month: str
) -> int:
    """Count weekdays (Mon-Fri) in month excluding consultant location holidays."""
    year, mon = map(int, month.split("-"))
    _, num_days = calendar.monthrange(year, mon)
    working_days = 0
    for day in range(1, num_days + 1):
        d = date(year, mon, day)
        if d.weekday() < 5:  # Mon..Fri
            d_str = d.strftime("%Y-%m-%d")
            if not store.is_consultant_holiday(consultant_id, d_str):
                working_days += 1
    return working_days


def generate_utilisation_for_month(
    db,
    store: MasterDataStore,
    month: str,
    validation_docs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Compute and store monthly utilisation report rows for every consultant."""
    leave_by_con: dict[str, Decimal] = defaultdict(lambda: ZERO)
    billable_by_con: dict[str, Decimal] = defaultdict(lambda: ZERO)

    for doc in validation_docs:
        if doc["work_date"][:7] != month:
            continue
        cid = doc["consultant_id"]
        status = doc["status"]
        hrs = Decimal(doc["hours"])

        if doc["task_type"] == "LEAVE" and status in ("VALID", "LATE_NEXT_CYCLE"):
            leave_by_con[cid] += hrs
        elif doc["task_type"] == "BILLABLE" and status in COUNTABLE_UTIL_STATUSES:
            billable_by_con[cid] += hrs

    rows: list[dict[str, Any]] = []
    for cid in sorted(store.consultants.keys()):
        w_days = count_working_days(store, cid, month)
        leave_hrs = leave_by_con[cid]
        avail_hrs = max(ZERO, Decimal(w_days) * HOURS_PER_WORKING_DAY - leave_hrs)
        bill_hrs = billable_by_con[cid]

        if avail_hrs > ZERO:
            util_pct = round_money((bill_hrs / avail_hrs) * Decimal("100"), "USD")
        else:
            util_pct = ZERO

        flag = "BENCH_RISK" if util_pct < BENCH_RISK_THRESHOLD else ""

        doc_out = {
            "month": month,
            "consultant_id": cid,
            "working_days": w_days,
            "leave_hours": fmt_dec(leave_hrs),
            "available_hours": fmt_dec(avail_hrs),
            "billable_hours": fmt_dec(bill_hrs),
            "utilisation_pct": fmt_dec(util_pct),
            "flag": flag,
        }
        db.utilisation_reports.replace_one(
            {"month": month, "consultant_id": cid}, doc_out, upsert=True
        )
        rows.append(doc_out)

    return rows


def export_utilisation_csv(db, output_dir: str) -> str:
    """Export utilisation.csv sorted by (month, consultant_id)."""
    os.makedirs(output_dir, exist_ok=True)
    out_path = os.path.join(output_dir, "utilisation.csv")
    docs = list(
        db.utilisation_reports.find({}, {"_id": 0}).sort(
            [("month", 1), ("consultant_id", 1)]
        )
    )
    with open(out_path, mode="w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "month",
                "consultant_id",
                "working_days",
                "leave_hours",
                "available_hours",
                "billable_hours",
                "utilisation_pct",
                "flag",
            ]
        )
        for doc in docs:
            writer.writerow(
                [
                    doc["month"],
                    doc["consultant_id"],
                    doc["working_days"],
                    doc["leave_hours"],
                    doc["available_hours"],
                    doc["billable_hours"],
                    doc["utilisation_pct"],
                    doc["flag"],
                ]
            )
    return out_path
