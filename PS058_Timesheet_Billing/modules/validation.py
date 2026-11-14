"""Module 4: Timesheet Validation against business rules and manager decisions."""

import csv
import os
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from modules.entities import MasterDataStore
from modules.timesheet import (
    detect_duplicate_seq_nos,
    group_by_consultant_day,
    load_timesheets_in_order,
    summarize_daily_hours,
)


MAX_DAILY_BILLABLE = Decimal("10.00")
MAX_DAILY_TOTAL = Decimal("12.00")
LATE_REJECTION_DAYS = 30


def next_month_str(yyyy_mm: str) -> str:
    """Return the next calendar month in YYYY-MM format."""
    year, month = map(int, yyyy_mm.split("-"))
    if month == 12:
        return f"{year + 1:04d}-01"
    return f"{year:04d}-{month + 1:02d}"


def submission_deadline(week_start: str) -> datetime:
    """Submission deadline is Tuesday 18:00:00 of the week following week_start (Monday + 8 days)."""
    ws = datetime.strptime(week_start, "%Y-%m-%d")
    return ws + timedelta(days=8, hours=18)


def validate_all_timesheets(
    db,
    store: MasterDataStore,
    approvals_map: dict[tuple[str, str], dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Run base validation across every timesheet row in original file order.

    Returns a list of validation dicts (one per timesheet row, ordered by seq_no)
    and persists them into db.validation_results.
    """
    rows = load_timesheets_in_order(db)
    duplicate_seqs = detect_duplicate_seq_nos(rows)
    by_day = group_by_consultant_day(rows, duplicate_seqs)

    # Precompute daily invalid flags across non-duplicate rows
    day_error: dict[tuple[str, str], str] = {}
    for day_key, day_rows in by_day.items():
        totals = summarize_daily_hours(day_rows)
        if totals["LEAVE"] > Decimal("0") and totals["BILLABLE"] > Decimal("0"):
            day_error[day_key] = "LEAVE_BILLABLE_CONFLICT"
        elif totals["BILLABLE"] > MAX_DAILY_BILLABLE:
            day_error[day_key] = "DAILY_BILLABLE_EXCEEDED"
        elif totals["TOTAL"] > MAX_DAILY_TOTAL:
            day_error[day_key] = "DAILY_TOTAL_EXCEEDED"

    results: list[dict[str, Any]] = []
    for row in rows:
        seq_no = row["seq_no"]
        row_id = row["row_id"]
        cid = row["consultant_id"]
        pid = row["project_id"]
        work_date = row["work_date"]
        task_type = row["task_type"]
        week_start = row["week_start"]
        submitted_ts = row["submitted_ts"]

        status = "VALID"
        reason_code = ""
        billing_month = ""

        # 1. Duplicate check
        if seq_no in duplicate_seqs:
            status = "DUPLICATE"
            reason_code = "DUPLICATE_ROW"
        else:
            consultant = store.get_consultant(cid)
            project = store.get_project(pid) if pid else None

            # 2. Reference / date / holiday validity
            if not consultant:
                status = "INVALID"
                reason_code = "UNKNOWN_CONSULTANT"
            elif task_type in ("BILLABLE", "NON_BILLABLE") and not project:
                status = "INVALID"
                reason_code = "INVALID_PROJECT"
            elif task_type in ("BILLABLE", "NON_BILLABLE") and (
                work_date < project["start_date"] or work_date > project["end_date"]
            ):
                status = "INVALID"
                reason_code = "OUTSIDE_PROJECT_DATES"
            elif task_type == "HOLIDAY" and not store.is_consultant_holiday(cid, work_date):
                status = "INVALID"
                reason_code = "INVALID_HOLIDAY"
            # 3. Daily leave / hour limits
            elif (cid, work_date) in day_error:
                status = "INVALID"
                reason_code = day_error[(cid, work_date)]
            else:
                # 4. Submission deadline check
                sub_dt = datetime.strptime(submitted_ts, "%Y-%m-%d %H:%M:%S")
                deadline_dt = submission_deadline(week_start)
                if sub_dt > deadline_dt + timedelta(days=LATE_REJECTION_DAYS):
                    status = "REJECTED_LATE"
                    reason_code = "LATE_OVER_30_DAYS"
                else:
                    # 5. Manager approval / rejection check
                    app = approvals_map.get((cid, week_start))
                    if app and app["status"] == "REJECTED":
                        status = "REJECTED_BY_MANAGER"
                        reason_code = app.get("reason") or "REJECTED"
                    elif not app or app["status"] != "APPROVED":
                        status = "INVALID"
                        reason_code = "UNAPPROVED_WEEK"
                    else:
                        is_late_next = sub_dt > deadline_dt
                        if task_type == "BILLABLE":
                            # 6. Rate lookup check for hourly-rated SOWs
                            if project["sow_type"] in ("T&M", "RETAINER"):
                                rate_info = store.resolve_rate(pid, cid, work_date)
                                if rate_info is None:
                                    status = "UNRATED"
                                    reason_code = "MISSING_RATE"
                            if status != "UNRATED":
                                if is_late_next:
                                    status = "LATE_NEXT_CYCLE"
                                    reason_code = "LATE_SUBMISSION"
                                    billing_month = next_month_str(work_date[:7])
                                else:
                                    status = "VALID"
                                    reason_code = ""
                                    billing_month = work_date[:7]
                        else:
                            # Valid NON_BILLABLE / LEAVE / HOLIDAY rows
                            if is_late_next:
                                status = "LATE_NEXT_CYCLE"
                                reason_code = "LATE_SUBMISSION"
                            else:
                                status = "VALID"
                                reason_code = ""
                            billing_month = ""

        results.append(
            {
                "seq_no": seq_no,
                "row_id": row_id,
                "consultant_id": cid,
                "project_id": pid,
                "work_date": work_date,
                "task_type": task_type,
                "hours": row["hours"],
                "week_start": week_start,
                "status": status,
                "reason_code": reason_code,
                "billing_month": billing_month,
            }
        )

    db.validation_results.delete_many({})
    if results:
        db.validation_results.insert_many([dict(r) for r in results])
    return results


def update_validation_cap_statuses(
    db, cap_updates: dict[int, tuple[str, str, str]]
) -> None:
    """
    Persist cap-induced validation status updates (PARTIAL_OVER_CAP, UNBILLED_OVER_CAP)
    back into db.validation_results.
    """
    for seq_no, (status, reason_code, billing_month) in cap_updates.items():
        db.validation_results.update_one(
            {"seq_no": seq_no},
            {
                "$set": {
                    "status": status,
                    "reason_code": reason_code,
                    "billing_month": billing_month,
                }
            },
        )


def export_validation_csv(db, output_dir: str) -> str:
    """Export validation.csv strictly in original file order (seq_no)."""
    os.makedirs(output_dir, exist_ok=True)
    out_path = os.path.join(output_dir, "validation.csv")
    docs = list(db.validation_results.find({}, {"_id": 0}).sort("seq_no", 1))
    with open(out_path, mode="w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["row_id", "status", "reason_code", "billing_month"])
        for doc in docs:
            writer.writerow(
                [
                    doc["row_id"],
                    doc["status"],
                    doc["reason_code"],
                    doc["billing_month"],
                ]
            )
    return out_path
