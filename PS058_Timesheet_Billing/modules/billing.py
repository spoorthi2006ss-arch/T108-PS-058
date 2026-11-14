"""Module 6: Billing Engine (Rates, Multipliers, Overtime, Weekends, Caps, Retainers, Rounding)."""

from collections import defaultdict
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from modules.entities import MasterDataStore


TWO_DP = Decimal("0.01")
ZERO_DP = Decimal("1")
ZERO = Decimal("0.00")
STANDARD_DAY_HOURS = Decimal("8.00")
RETAINER_CARRY_CAP_PCT = Decimal("0.20")
RETAINER_OVERAGE_MULT = Decimal("1.10")
VOLUME_DISCOUNT_PCT = Decimal("0.03")
EARLY_PAYMENT_CREDIT_PCT = Decimal("0.01")


def round_money(amount: Decimal, currency: str = "USD") -> Decimal:
    """
    Commercial half-up rounding:
    - Line amounts / USD amounts: 2 decimal places (ROUND_HALF_UP).
    - INR invoice_total: rounded to nearest rupee (ROUND_HALF_UP), formatted to 2 dp.
    """
    if currency == "INR_TOTAL":
        return amount.quantize(ZERO_DP, rounding=ROUND_HALF_UP).quantize(TWO_DP)
    return amount.quantize(TWO_DP, rounding=ROUND_HALF_UP)


def fmt_dec(val: Decimal, places: int = 2) -> str:
    q = Decimal("1") if places == 0 else Decimal(f"1.{'0' * places}")
    return f"{val.quantize(q, rounding=ROUND_HALF_UP)}"


def is_weekend_date(work_date: str) -> bool:
    """Return True if work_date is Saturday (5) or Sunday (6)."""
    return datetime.strptime(work_date, "%Y-%m-%d").weekday() >= 5


def classify_billable_rows(
    validation_docs: list[dict[str, Any]],
    store: MasterDataStore,
    weekend_approvals: set[tuple[str, str, str]],
) -> dict[int, list[dict[str, Any]]]:
    """
    Classify each valid BILLABLE row into rate/multiplier segments (splitting weekdays >8h
    into standard TIME vs OVERTIME/OT_FLAGGED, and applying weekend 1.5x if approved).

    Returns a mapping: seq_no -> list of billing segments for that row.
    """
    # Group valid billable rows by (consultant_id, work_date) in seq_no order
    day_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for doc in validation_docs:
        if doc["task_type"] == "BILLABLE" and doc["status"] in ("VALID", "LATE_NEXT_CYCLE"):
            day_groups[(doc["consultant_id"], doc["work_date"])].append(doc)

    row_segments: dict[int, list[dict[str, Any]]] = {}

    for (cid, work_date), day_rows in day_groups.items():
        day_rows.sort(key=lambda d: d["seq_no"])
        weekend = is_weekend_date(work_date)
        weekday_cum = ZERO

        for doc in day_rows:
            pid = doc["project_id"]
            project = store.get_project(pid)
            hours = Decimal(doc["hours"])

            # FIXED projects do not bill hourly; track hours without hourly rate segment
            if project["sow_type"] == "FIXED":
                row_segments[doc["seq_no"]] = [
                    {
                        "seq_no": doc["seq_no"],
                        "row_id": doc["row_id"],
                        "consultant_id": cid,
                        "project_id": pid,
                        "work_date": work_date,
                        "work_month": work_date[:7],
                        "billing_month": doc["billing_month"],
                        "line_type": "FIXED_LOG",
                        "rate": ZERO,
                        "multiplier": Decimal("1.00"),
                        "hours": hours,
                    }
                ]
                continue

            rate_info = store.resolve_rate(pid, cid, work_date)
            if rate_info is None:
                continue
            base_rate, wknd_mult, ot_mult = rate_info

            client_hol = store.is_client_holiday(pid, work_date)
            segments: list[dict[str, Any]] = []

            if weekend or client_hol:
                if (pid, cid, work_date) in weekend_approvals:
                    segments.append(
                        {
                            "seq_no": doc["seq_no"],
                            "row_id": doc["row_id"],
                            "consultant_id": cid,
                            "project_id": pid,
                            "work_date": work_date,
                            "work_month": work_date[:7],
                            "billing_month": doc["billing_month"],
                            "line_type": "WEEKEND",
                            "rate": base_rate,
                            "multiplier": wknd_mult,
                            "hours": hours,
                        }
                    )
                else:
                    segments.append(
                        {
                            "seq_no": doc["seq_no"],
                            "row_id": doc["row_id"],
                            "consultant_id": cid,
                            "project_id": pid,
                            "work_date": work_date,
                            "work_month": work_date[:7],
                            "billing_month": doc["billing_month"],
                            "line_type": "TIME",
                            "rate": base_rate,
                            "multiplier": Decimal("1.00"),
                            "hours": hours,
                        }
                    )
            else:
                # Standard weekday: first 8.00h at 1.00x, excess at 1.25x (OVERTIME) or 1.00x (OT_FLAGGED)
                remaining_std = max(ZERO, STANDARD_DAY_HOURS - weekday_cum)
                std_hrs = min(hours, remaining_std)
                extra_hrs = hours - std_hrs
                weekday_cum += hours

                if std_hrs > ZERO:
                    segments.append(
                        {
                            "seq_no": doc["seq_no"],
                            "row_id": doc["row_id"],
                            "consultant_id": cid,
                            "project_id": pid,
                            "work_date": work_date,
                            "work_month": work_date[:7],
                            "billing_month": doc["billing_month"],
                            "line_type": "TIME",
                            "rate": base_rate,
                            "multiplier": Decimal("1.00"),
                            "hours": std_hrs,
                        }
                    )
                if extra_hrs > ZERO:
                    if project["overtime_allowed"]:
                        segments.append(
                            {
                                "seq_no": doc["seq_no"],
                                "row_id": doc["row_id"],
                                "consultant_id": cid,
                                "project_id": pid,
                                "work_date": work_date,
                                "work_month": work_date[:7],
                                "billing_month": doc["billing_month"],
                                "line_type": "OVERTIME",
                                "rate": base_rate,
                                "multiplier": ot_mult,
                                "hours": extra_hrs,
                            }
                        )
                    else:
                        segments.append(
                            {
                                "seq_no": doc["seq_no"],
                                "row_id": doc["row_id"],
                                "consultant_id": cid,
                                "project_id": pid,
                                "work_date": work_date,
                                "work_month": work_date[:7],
                                "billing_month": doc["billing_month"],
                                "line_type": "OT_FLAGGED",
                                "rate": base_rate,
                                "multiplier": Decimal("1.00"),
                                "hours": extra_hrs,
                            }
                        )

            row_segments[doc["seq_no"]] = segments

    return row_segments


def apply_tm_project_caps(
    validation_docs: list[dict[str, Any]],
    row_segments: dict[int, list[dict[str, Any]]],
    store: MasterDataStore,
    cap_extensions_by_project: dict[str, list[dict[str, Any]]],
) -> tuple[dict[int, tuple[str, str, str]], dict[tuple[str, str], Decimal]]:
    """
    Enforce T&M project cap_hours and cap_value chronologically across work dates,
    respecting CAP_EXTENSION effective dates.

    Mutates segment hours/billed status in row_segments and returns:
    - cap_updates: seq_no -> (new_status, new_reason_code, new_billing_month)
    - over_cap_by_pm: (project_id, month) -> total over_cap_hours for that month
    """
    cap_updates: dict[int, tuple[str, str, str]] = {}
    over_cap_by_pm: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)

    # Group valid T&M billable rows by project_id
    by_project: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for doc in validation_docs:
        if (
            doc["task_type"] == "BILLABLE"
            and doc["status"] in ("VALID", "LATE_NEXT_CYCLE")
            and doc["seq_no"] in row_segments
        ):
            pid = doc["project_id"]
            project = store.get_project(pid)
            if project and project["sow_type"] == "T&M":
                by_project[pid].append(doc)

    for pid, docs in by_project.items():
        project = store.get_project(pid)
        base_cap_h = Decimal(project["cap_hours"]) if project.get("cap_hours") else None
        base_cap_v = Decimal(project["cap_value"]) if project.get("cap_value") else None
        extensions = sorted(
            cap_extensions_by_project.get(pid, []),
            key=lambda e: e["effective_date"],
        )

        # Sort chronologically by billing_month, work_date, seq_no
        docs.sort(key=lambda d: (d["billing_month"], d["work_date"], d["seq_no"]))

        cum_billed_hours = ZERO
        cum_billed_value = ZERO

        for doc in docs:
            work_date = doc["work_date"]
            eff_cap_h = base_cap_h
            eff_cap_v = base_cap_v
            for ext in extensions:
                if work_date >= ext["effective_date"]:
                    if ext.get("new_cap_hours"):
                        eff_cap_h = Decimal(ext["new_cap_hours"])
                    if ext.get("new_cap_value"):
                        eff_cap_v = Decimal(ext["new_cap_value"])

            if eff_cap_h is None and eff_cap_v is None:
                continue

            segs = row_segments[doc["seq_no"]]
            total_row_hrs = sum((s["hours"] for s in segs), ZERO)
            billed_row_hrs = ZERO
            over_row_hrs = ZERO
            kept_segs: list[dict[str, Any]] = []
            hit_reason = "CAP_REACHED"

            for seg in segs:
                seg_hrs = seg["hours"]
                unit_val = seg["rate"] * seg["multiplier"]

                allowed_hrs = seg_hrs
                if eff_cap_h is not None:
                    rem_h = max(ZERO, eff_cap_h - cum_billed_hours)
                    if rem_h < allowed_hrs:
                        allowed_hrs = rem_h
                        hit_reason = "HOUR_CAP_REACHED"
                if eff_cap_v is not None and unit_val > ZERO:
                    rem_v = max(ZERO, eff_cap_v - cum_billed_value)
                    max_h_by_val = (rem_v / unit_val).quantize(TWO_DP, rounding=ROUND_HALF_UP)
                    if max_h_by_val < allowed_hrs:
                        allowed_hrs = max_h_by_val
                        hit_reason = "VALUE_CAP_REACHED"

                if allowed_hrs > ZERO:
                    kept_seg = dict(seg)
                    kept_seg["hours"] = allowed_hrs
                    kept_segs.append(kept_seg)
                    cum_billed_hours += allowed_hrs
                    cum_billed_value += allowed_hrs * unit_val
                    billed_row_hrs += allowed_hrs

                over_hrs = seg_hrs - allowed_hrs
                if over_hrs > ZERO:
                    over_row_hrs += over_hrs

            row_segments[doc["seq_no"]] = kept_segs

            if over_row_hrs > ZERO:
                over_month = doc["billing_month"] or work_date[:7]
                over_cap_by_pm[(pid, over_month)] += over_row_hrs
                if billed_row_hrs == ZERO:
                    cap_updates[doc["seq_no"]] = (
                        "UNBILLED_OVER_CAP",
                        hit_reason,
                        "",
                    )
                else:
                    cap_updates[doc["seq_no"]] = (
                        doc["status"],
                        "PARTIAL_OVER_CAP",
                        doc["billing_month"],
                    )

    return cap_updates, over_cap_by_pm
