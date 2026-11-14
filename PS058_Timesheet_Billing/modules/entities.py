"""Module 2: Employee, Client, Project, Rate Card, Holiday, and FX Management."""

from decimal import Decimal
from typing import Any


class MasterDataStore:
    """Loads and resolves master entities and relationships from MongoDB."""

    def __init__(self, db):
        self.db = db
        self.clients: dict[str, dict[str, Any]] = {}
        self.projects: dict[str, dict[str, Any]] = {}
        self.consultants: dict[str, dict[str, Any]] = {}
        self.rate_cards: list[dict[str, Any]] = []
        self.holidays: set[tuple[str, str]] = set()
        self.fx_rates: dict[tuple[str, str], Decimal] = {}
        self.reload()

    def reload(self) -> None:
        self.clients = {
            doc["client_id"]: doc for doc in self.db.clients.find({}, {"_id": 0})
        }
        self.projects = {
            doc["project_id"]: doc for doc in self.db.projects.find({}, {"_id": 0})
        }
        self.consultants = {
            doc["consultant_id"]: doc
            for doc in self.db.consultants.find({}, {"_id": 0})
        }
        self.rate_cards = list(self.db.rate_cards.find({}, {"_id": 0}))
        self.holidays = {
            (doc["calendar_id"], doc["holiday_date"])
            for doc in self.db.holidays.find({}, {"_id": 0})
        }
        self.fx_rates = {
            (doc["month"], doc["currency"]): Decimal(doc["inr_per_unit"])
            for doc in self.db.fx_rates.find({}, {"_id": 0})
        }

    def get_consultant(self, consultant_id: str) -> dict[str, Any] | None:
        return self.consultants.get(consultant_id)

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        return self.projects.get(project_id)

    def get_client(self, client_id: str) -> dict[str, Any] | None:
        return self.clients.get(client_id)

    def get_project_client(self, project_id: str) -> dict[str, Any] | None:
        project = self.get_project(project_id)
        if not project:
            return None
        return self.get_client(project["client_id"])

    def is_consultant_holiday(self, consultant_id: str, work_date: str) -> bool:
        consultant = self.get_consultant(consultant_id)
        if not consultant:
            return False
        return (consultant["holiday_calendar_id"], work_date) in self.holidays

    def is_client_holiday(self, project_id: str, work_date: str) -> bool:
        client = self.get_project_client(project_id)
        if not client:
            return False
        return (client["billing_calendar_id"], work_date) in self.holidays

    def resolve_rate(
        self, project_id: str, consultant_id: str, work_date: str
    ) -> tuple[Decimal, Decimal, Decimal] | None:
        """
        Resolve (hourly_rate, weekend_multiplier, overtime_multiplier) for a
        (project, consultant, work_date) combination.

        Returns None if no rate card row matches and project.default_rate is empty.
        Effective dates (effective_from, effective_to) are both inclusive.
        """
        project = self.get_project(project_id)
        consultant = self.get_consultant(consultant_id)
        if not project or not consultant:
            return None

        rate_card_id = project.get("rate_card_id", "")
        grade = consultant["grade"]

        if rate_card_id:
            for rc in self.rate_cards:
                if rc["rate_card_id"] != rate_card_id or rc["grade"] != grade:
                    continue
                eff_from = rc["effective_from"]
                eff_to = rc.get("effective_to", "")
                if eff_from <= work_date and (not eff_to or work_date <= eff_to):
                    return (
                        Decimal(rc["hourly_rate"]),
                        Decimal(rc["weekend_multiplier"]),
                        Decimal(rc["overtime_multiplier"]),
                    )

        default_rate = project.get("default_rate", "")
        if default_rate:
            return (
                Decimal(default_rate),
                Decimal("1.50"),
                Decimal("1.25"),
            )

        return None

    def get_fx_rate(self, month: str, currency: str) -> Decimal:
        if currency == "INR":
            return Decimal("1")
        rate = self.fx_rates.get((month, currency))
        if rate is None:
            raise KeyError(f"Missing FX rate for ({month}, {currency})")
        return rate

    def get_gst_rate(self, client_id: str) -> Decimal:
        """
        GST rule:
        - Indian GST-registered client (country == 'IN' and gst_registered): 18%
        - Foreign client with lut_on_file == True: 0% (export under LUT)
        - Foreign client with lut_on_file == False: 18%
        """
        client = self.get_client(client_id)
        if not client:
            return Decimal("0.00")
        if client["country"] == "IN":
            return Decimal("18.00") if client["gst_registered"] else Decimal("0.00")
        return Decimal("0.00") if client["lut_on_file"] else Decimal("18.00")
