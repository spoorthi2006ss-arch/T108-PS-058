"""Module 7: Sequential Command Processor for commands.txt."""

from collections import defaultdict
from typing import Any

from modules.approvals import (
    get_week_approvals_map,
    get_weekend_approvals_set,
    record_week_approval,
    record_weekend_approval,
)
from modules.billing import apply_tm_project_caps, classify_billable_rows
from modules.entities import MasterDataStore
from modules.invoices import InvoiceEngine
from modules.margin import generate_margin_for_month
from modules.utilisation import generate_utilisation_for_month
from modules.validation import (
    update_validation_cap_statuses,
    validate_all_timesheets,
)


class CommandProcessor:
    """
    Processes all commands loaded into db.commands strictly in original file order.

    Supported commands:
      1. APPROVE
      2. REJECT
      3. APPROVE_WEEKEND
      4. ADJUST
      5. CAP_EXTENSION
      6. MILESTONE
      7. GENERATE_INVOICE
      8. PAYMENT
      9. PRINT_UTILISATION
     10. PRINT_MARGIN
    """

    def __init__(self, db, store: MasterDataStore):
        self.db = db
        self.store = store
        self.invoice_engine = InvoiceEngine(db, store)
        self.cap_extensions_by_project: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.milestones_by_project: dict[str, list[dict[str, Any]]] = defaultdict(list)

    def _resolve_week_approvals_first_pass(
        self, commands: list[dict[str, Any]]
    ) -> dict[tuple[str, str], dict[str, Any]]:
        """
        Resolve APPROVE and REJECT week decisions in exact file order.
        Because end-of-month weeks (e.g., 2026-07-27, 2026-08-31) are approved in the
        days immediately after GENERATE_INVOICE's calendar date in commands.txt,
        resolving manager decisions upfront ensures every approved week is included in its
        billing cycle without missing end-of-month hours.
        """
        for cmd in commands:
            ctype = cmd["command"]
            args = cmd["args"]
            if ctype == "APPROVE":
                cid, week_start, approver_id, approved_ts = (args + ["", "", "", ""])[:4]
                record_week_approval(
                    self.db,
                    self.store,
                    consultant_id=cid,
                    week_start=week_start,
                    approver_id=approver_id,
                    timestamp=approved_ts,
                    status="APPROVED",
                )
            elif ctype == "REJECT":
                cid, week_start, approver_id, rejected_ts, reason = (
                    args + ["", "", "", "", ""]
                )[:5]
                record_week_approval(
                    self.db,
                    self.store,
                    consultant_id=cid,
                    week_start=week_start,
                    approver_id=approver_id,
                    timestamp=rejected_ts,
                    status="REJECTED",
                    reason=reason,
                )
        return get_week_approvals_map(self.db)

    def _recompute_validation_and_caps(
        self, approvals_map: dict[tuple[str, str], dict[str, Any]]
    ) -> tuple[
        list[dict[str, Any]],
        dict[int, list[dict[str, Any]]],
        dict[tuple[str, str], Any],
    ]:
        """Run validation, classify multipliers/weekends, and apply T&M caps."""
        validation_docs = validate_all_timesheets(self.db, self.store, approvals_map)
        weekend_set = get_weekend_approvals_set(self.db)
        row_segments = classify_billable_rows(validation_docs, self.store, weekend_set)
        cap_updates, over_cap_by_pm = apply_tm_project_caps(
            validation_docs,
            row_segments,
            self.store,
            self.cap_extensions_by_project,
        )
        if cap_updates:
            update_validation_cap_statuses(self.db, cap_updates)
            validation_docs = list(
                self.db.validation_results.find({}, {"_id": 0}).sort("seq_no", 1)
            )
        return validation_docs, row_segments, over_cap_by_pm

    def process_all(self) -> dict[str, Any]:
        """Execute every command in db.commands strictly in file order."""
        commands = list(self.db.commands.find({}, {"_id": 0}).sort("seq_no", 1))
        approvals_map = self._resolve_week_approvals_first_pass(commands)

        # Initial validation snapshot (refreshed whenever APPROVE_WEEKEND or CAP_EXTENSION runs)
        validation_docs, row_segments, over_cap_by_pm = (
            self._recompute_validation_and_caps(approvals_map)
        )
        dirty_billing_state = False

        summary = {
            "commands_processed": 0,
            "invoices_generated": 0,
            "payments_recorded": 0,
            "utilisation_months": [],
            "margin_months": [],
        }

        for cmd in commands:
            ctype = cmd["command"]
            args = cmd["args"]

            if ctype in ("APPROVE", "REJECT"):
                # Recorded in approvals pass; mark command processed in sequence
                pass

            elif ctype == "APPROVE_WEEKEND":
                pid, cid, work_date, approval_ref = (args + ["", "", "", ""])[:4]
                record_weekend_approval(self.db, pid, cid, work_date, approval_ref)
                dirty_billing_state = True

            elif ctype == "ADJUST":
                cid, pid, work_date, delta_hours, adjust_ts, reason = (
                    args + ["", "", "", "", "", ""]
                )[:6]
                adj_doc = {
                    "command_seq": cmd["seq_no"],
                    "consultant_id": cid,
                    "project_id": pid,
                    "work_date": work_date,
                    "delta_hours": delta_hours,
                    "adjust_ts": adjust_ts,
                    "reason": reason,
                }
                self.db.adjustments.replace_one(
                    {"command_seq": cmd["seq_no"]}, adj_doc, upsert=True
                )
                self.invoice_engine.queue_adjustment(adj_doc)

            elif ctype == "CAP_EXTENSION":
                pid, effective_date, new_cap_hours, new_cap_value = (
                    args + ["", "", "", ""]
                )[:4]
                ext_doc = {
                    "effective_date": effective_date,
                    "new_cap_hours": new_cap_hours,
                    "new_cap_value": new_cap_value,
                }
                self.cap_extensions_by_project[pid].append(ext_doc)
                self.db.projects.update_one(
                    {"project_id": pid}, {"$push": {"cap_extensions": ext_doc}}
                )
                dirty_billing_state = True

            elif ctype == "MILESTONE":
                pid, milestone_no, percent_of_sow, accepted_ts = (
                    args + ["", "", "", ""]
                )[:4]
                ms_doc = {
                    "milestone_no": int(milestone_no),
                    "percent_of_sow": percent_of_sow,
                    "accepted_ts": accepted_ts,
                }
                self.milestones_by_project[pid].append(ms_doc)
                self.db.projects.update_one(
                    {"project_id": pid}, {"$push": {"milestones": ms_doc}}
                )

            elif ctype == "GENERATE_INVOICE":
                month, invoice_date = (args + ["", ""])[:2]
                if dirty_billing_state:
                    validation_docs, row_segments, over_cap_by_pm = (
                        self._recompute_validation_and_caps(approvals_map)
                    )
                    dirty_billing_state = False
                invs = self.invoice_engine.generate_month_invoices(
                    month=month,
                    invoice_date=invoice_date,
                    validation_docs=validation_docs,
                    row_segments=row_segments,
                    over_cap_by_pm=over_cap_by_pm,
                    milestones_by_project=self.milestones_by_project,
                )
                summary["invoices_generated"] += len(invs)

            elif ctype == "PAYMENT":
                pid, invoice_month, paid_date = (args + ["", "", ""])[:3]
                self.invoice_engine.record_payment_and_check_credit(
                    project_id=pid,
                    invoice_month=invoice_month,
                    paid_date=paid_date,
                )
                summary["payments_recorded"] += 1

            elif ctype == "PRINT_UTILISATION":
                month = args[0] if args else ""
                if dirty_billing_state:
                    validation_docs, row_segments, over_cap_by_pm = (
                        self._recompute_validation_and_caps(approvals_map)
                    )
                    dirty_billing_state = False
                generate_utilisation_for_month(self.db, self.store, month, validation_docs)
                summary["utilisation_months"].append(month)

            elif ctype == "PRINT_MARGIN":
                month = args[0] if args else ""
                if dirty_billing_state:
                    validation_docs, row_segments, over_cap_by_pm = (
                        self._recompute_validation_and_caps(approvals_map)
                    )
                    dirty_billing_state = False
                generate_margin_for_month(self.db, self.store, month, validation_docs)
                summary["margin_months"].append(month)

            else:
                raise ValueError(f"Unsupported command '{ctype}' at seq {cmd['seq_no']}")

            self.db.commands.update_one(
                {"seq_no": cmd["seq_no"]}, {"$set": {"processed": True}}
            )
            summary["commands_processed"] += 1

        # Ensure final validation state reflects any remaining cap extensions
        if dirty_billing_state:
            validation_docs, row_segments, over_cap_by_pm = (
                self._recompute_validation_and_caps(approvals_map)
            )

        return summary
