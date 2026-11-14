"""Module 5: Approval Management (APPROVE, REJECT, APPROVE_WEEKEND)."""

from typing import Any
from modules.entities import MasterDataStore


def is_authorized_approver(
    store: MasterDataStore, consultant_id: str, approver_id: str
) -> bool:
    """
    Validate approver authority:
    - Standard consultants: approver must match consultant.manager_id.
    - Managers (G5 with empty manager_id, CON-001 and CON-002): they approve each other.
    """
    consultant = store.get_consultant(consultant_id)
    approver = store.get_consultant(approver_id)
    if not consultant or not approver or consultant_id == approver_id:
        return False

    manager_id = consultant.get("manager_id", "")
    if manager_id:
        return approver_id == manager_id

    # Top-level managers (empty manager_id) approve each other
    return approver["grade"] == "G5" and approver.get("manager_id", "") == ""


def record_week_approval(
    db,
    store: MasterDataStore,
    consultant_id: str,
    week_start: str,
    approver_id: str,
    timestamp: str,
    status: str,
    reason: str = "",
) -> dict[str, Any]:
    """
    Record APPROVE or REJECT for a (consultant_id, week_start) in MongoDB approvals collection.
    Approved weeks are locked (locked=True); rejected weeks are marked REJECTED (billable=False).
    """
    authorized = is_authorized_approver(store, consultant_id, approver_id)
    if not authorized:
        raise PermissionError(
            f"Approver {approver_id} is not authorized to {status} {consultant_id} week {week_start}"
        )

    doc = {
        "consultant_id": consultant_id,
        "week_start": week_start,
        "approver_id": approver_id,
        "decision_ts": timestamp,
        "status": status,  # APPROVED or REJECTED
        "reason": reason,
        "locked": True,
    }
    db.approvals.replace_one(
        {"consultant_id": consultant_id, "week_start": week_start}, doc, upsert=True
    )
    return doc


def record_weekend_approval(
    db,
    project_id: str,
    consultant_id: str,
    work_date: str,
    approval_ref: str,
) -> None:
    """Record client written approval for weekend / client-holiday 1.5x billing."""
    db.projects.update_one(
        {"project_id": project_id},
        {
            "$addToSet": {
                "weekend_approvals": {
                    "consultant_id": consultant_id,
                    "work_date": work_date,
                    "approval_ref": approval_ref,
                }
            }
        },
    )


def get_week_approvals_map(db) -> dict[tuple[str, str], dict[str, Any]]:
    """Return a lookup dict keyed by (consultant_id, week_start)."""
    return {
        (doc["consultant_id"], doc["week_start"]): doc
        for doc in db.approvals.find({}, {"_id": 0})
    }


def get_weekend_approvals_set(db) -> set[tuple[str, str, str]]:
    """Return set of (project_id, consultant_id, work_date) with weekend approval."""
    approved: set[tuple[str, str, str]] = set()
    for proj in db.projects.find({}, {"_id": 0, "project_id": 1, "weekend_approvals": 1}):
        pid = proj["project_id"]
        for entry in proj.get("weekend_approvals", []):
            approved.add((pid, entry["consultant_id"], entry["work_date"]))
    return approved
