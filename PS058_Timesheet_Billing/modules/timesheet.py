"""Module 3: Timesheet Processing, Grouping, Daily Totals, and Duplicate Detection."""

from collections import defaultdict
from decimal import Decimal
from typing import Any


def load_timesheets_in_order(db) -> list[dict[str, Any]]:
    """Fetch all timesheet documents strictly in original CSV file order (seq_no)."""
    return list(db.timesheets.find({}, {"_id": 0}).sort("seq_no", 1))


def detect_duplicate_seq_nos(rows: list[dict[str, Any]]) -> set[int]:
    """
    Identify duplicate timesheet rows.

    The first occurrence of a row_id is kept; subsequent occurrences with the same
    row_id are flagged as duplicates so they are never counted in daily totals or billed twice.
    """
    seen_row_ids: set[str] = set()
    duplicate_seqs: set[int] = set()
    for row in rows:
        rid = row["row_id"]
        if rid in seen_row_ids:
            duplicate_seqs.add(row["seq_no"])
        else:
            seen_row_ids.add(rid)
    return duplicate_seqs


def group_by_consultant_week(
    rows: list[dict[str, Any]], duplicate_seqs: set[int] | None = None
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Group non-duplicate timesheet rows by (consultant_id, week_start)."""
    dups = duplicate_seqs or set()
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row["seq_no"] in dups:
            continue
        grouped[(row["consultant_id"], row["week_start"])].append(row)
    return grouped


def group_by_consultant_day(
    rows: list[dict[str, Any]], duplicate_seqs: set[int] | None = None
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Group non-duplicate timesheet rows by (consultant_id, work_date)."""
    dups = duplicate_seqs or set()
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row["seq_no"] in dups:
            continue
        grouped[(row["consultant_id"], row["work_date"])].append(row)
    return grouped


def summarize_daily_hours(day_rows: list[dict[str, Any]]) -> dict[str, Decimal]:
    """Compute daily totals split by task_type for a consultant's work_date."""
    totals = {
        "BILLABLE": Decimal("0.00"),
        "NON_BILLABLE": Decimal("0.00"),
        "LEAVE": Decimal("0.00"),
        "HOLIDAY": Decimal("0.00"),
        "TOTAL": Decimal("0.00"),
    }
    for row in day_rows:
        hrs = Decimal(row["hours"])
        ttype = row["task_type"]
        if ttype in totals:
            totals[ttype] += hrs
        totals["TOTAL"] += hrs
    return totals
