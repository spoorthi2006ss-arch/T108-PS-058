"""Module 1 (cont.): Import original dataset CSVs and commands.txt into MongoDB."""

import csv
import os
from typing import Any


def _parse_bool(value: str) -> bool:
    return value.strip().lower() == "true"


def _read_csv_rows(filepath: str) -> list[dict[str, str]]:
    with open(filepath, mode="r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def import_all_data(db, data_dir: str, reset_transactional: bool = True) -> dict[str, int]:
    """
    Import all supplied CSV files and commands.txt into MongoDB idempotently.

    - Preserves original dataset values, IDs, and column names.
    - Uses upserts on natural keys so repeated runs do not duplicate master records.
    - Optionally resets derived/transactional collections before a fresh engine run
      so timesheets are never billed twice across re-executions.
    """
    if reset_transactional:
        for coll in (
            "timesheets",
            "commands",
            "approvals",
            "adjustments",
            "invoices",
            "invoice_lines",
            "validation_results",
            "payments",
            "utilisation_reports",
            "margin_reports",
        ):
            db[coll].delete_many({})

    counts: dict[str, int] = {}

    # 1. clients.csv
    clients = _read_csv_rows(os.path.join(data_dir, "clients.csv"))
    for row in clients:
        doc: dict[str, Any] = {
            "client_id": row["client_id"],
            "client_name": row["client_name"],
            "country": row["country"],
            "currency": row["currency"],
            "gst_registered": _parse_bool(row["gst_registered"]),
            "gstin": row["gstin"],
            "lut_on_file": _parse_bool(row["lut_on_file"]),
            "billing_calendar_id": row["billing_calendar_id"],
        }
        db.clients.replace_one({"client_id": doc["client_id"]}, doc, upsert=True)
    counts["clients"] = len(clients)

    # 2. projects.csv
    projects = _read_csv_rows(os.path.join(data_dir, "projects.csv"))
    for row in projects:
        doc = {
            "project_id": row["project_id"],
            "client_id": row["client_id"],
            "project_name": row["project_name"],
            "sow_type": row["sow_type"],
            "start_date": row["start_date"],
            "end_date": row["end_date"],
            "cap_hours": row["cap_hours"],
            "cap_value": row["cap_value"],
            "default_rate": row["default_rate"],
            "rate_card_id": row["rate_card_id"],
            "overtime_allowed": _parse_bool(row["overtime_allowed"]),
            "retainer_fee": row["retainer_fee"],
            "retainer_hours": row["retainer_hours"],
            "sow_value": row["sow_value"],
            # Dynamic tracking fields updated during command processing
            "cap_extensions": [],
            "milestones": [],
            "weekend_approvals": [],
        }
        db.projects.replace_one({"project_id": doc["project_id"]}, doc, upsert=True)
    counts["projects"] = len(projects)

    # 3. consultants.csv
    consultants = _read_csv_rows(os.path.join(data_dir, "consultants.csv"))
    for row in consultants:
        doc = {
            "consultant_id": row["consultant_id"],
            "consultant_name": row["consultant_name"],
            "grade": row["grade"],
            "location": row["location"],
            "holiday_calendar_id": row["holiday_calendar_id"],
            "cost_rate": row["cost_rate"],
            "manager_id": row["manager_id"],
        }
        db.consultants.replace_one(
            {"consultant_id": doc["consultant_id"]}, doc, upsert=True
        )
    counts["consultants"] = len(consultants)

    # 4. rate_cards.csv
    rate_cards = _read_csv_rows(os.path.join(data_dir, "rate_cards.csv"))
    for row in rate_cards:
        doc = {
            "rate_card_id": row["rate_card_id"],
            "client_id": row["client_id"],
            "currency": row["currency"],
            "grade": row["grade"],
            "hourly_rate": row["hourly_rate"],
            "effective_from": row["effective_from"],
            "effective_to": row["effective_to"],
            "weekend_multiplier": row["weekend_multiplier"],
            "overtime_multiplier": row["overtime_multiplier"],
        }
        db.rate_cards.replace_one(
            {
                "rate_card_id": doc["rate_card_id"],
                "grade": doc["grade"],
                "effective_from": doc["effective_from"],
            },
            doc,
            upsert=True,
        )
    counts["rate_cards"] = len(rate_cards)

    # 5. holidays.csv
    holidays = _read_csv_rows(os.path.join(data_dir, "holidays.csv"))
    for row in holidays:
        doc = {
            "calendar_id": row["calendar_id"],
            "holiday_date": row["holiday_date"],
            "holiday_name": row["holiday_name"],
        }
        db.holidays.replace_one(
            {"calendar_id": doc["calendar_id"], "holiday_date": doc["holiday_date"]},
            doc,
            upsert=True,
        )
    counts["holidays"] = len(holidays)

    # 6. fx_rates.csv
    fx_rates = _read_csv_rows(os.path.join(data_dir, "fx_rates.csv"))
    for row in fx_rates:
        doc = {
            "month": row["month"],
            "currency": row["currency"],
            "inr_per_unit": row["inr_per_unit"],
        }
        db.fx_rates.replace_one(
            {"month": doc["month"], "currency": doc["currency"]}, doc, upsert=True
        )
    counts["fx_rates"] = len(fx_rates)

    # 7. timesheets.csv (preserve exact file order using 1-based seq_no)
    timesheets = _read_csv_rows(os.path.join(data_dir, "timesheets.csv"))
    ts_docs = []
    for idx, row in enumerate(timesheets, start=1):
        ts_docs.append(
            {
                "seq_no": idx,
                "row_id": row["row_id"],
                "consultant_id": row["consultant_id"],
                "project_id": row["project_id"],
                "work_date": row["work_date"],
                "task_type": row["task_type"],
                "task_code": row["task_code"],
                "hours": row["hours"],
                "week_start": row["week_start"],
                "submitted_ts": row["submitted_ts"],
                "billed": False,
                "billed_invoice_id": "",
            }
        )
    if ts_docs:
        db.timesheets.insert_many(ts_docs)
    counts["timesheets"] = len(ts_docs)

    # 8. commands.txt (ignore blank lines & # comments; preserve empty arguments)
    cmd_docs = []
    cmd_path = os.path.join(data_dir, "commands.txt")
    with open(cmd_path, mode="r", encoding="utf-8") as handle:
        seq = 0
        for physical_line_no, raw_line in enumerate(handle, start=1):
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            seq += 1
            parts = stripped.split("|")
            cmd_docs.append(
                {
                    "seq_no": seq,
                    "physical_line": physical_line_no,
                    "command": parts[0],
                    "args": parts[1:],
                    "raw": stripped,
                    "processed": False,
                }
            )
    if cmd_docs:
        db.commands.insert_many(cmd_docs)
    counts["commands"] = len(cmd_docs)

    return counts
