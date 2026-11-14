"""Module 1: MongoDB Database Connection and Schema/Index Initialization."""

import os
from pymongo import MongoClient, ASCENDING
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError


DEFAULT_MONGO_URI = "mongodb://127.0.0.1:27017/"
DEFAULT_DB_NAME = "PS058_Timesheet_Billing"

REQUIRED_COLLECTIONS = [
    "clients",
    "projects",
    "consultants",
    "rate_cards",
    "holidays",
    "fx_rates",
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
]


def get_mongo_client(mongo_uri: str | None = None, timeout_ms: int = 5000) -> MongoClient:
    """Create and verify a PyMongo client connection."""
    uri = mongo_uri or os.environ.get("MONGO_URI", DEFAULT_MONGO_URI)
    try:
        client = MongoClient(uri, serverSelectionTimeoutMS=timeout_ms)
        client.admin.command("ping")
        return client
    except (ConnectionFailure, ServerSelectionTimeoutError) as exc:
        raise ConnectionError(
            f"Unable to connect to MongoDB at '{uri}'. Ensure mongod is running. Details: {exc}"
        ) from exc


def get_database(
    mongo_uri: str | None = None,
    db_name: str | None = None,
    timeout_ms: int = 5000,
):
    """Connect to MongoDB, return the database handle, and ensure collections/indexes exist."""
    client = get_mongo_client(mongo_uri=mongo_uri, timeout_ms=timeout_ms)
    name = db_name or os.environ.get("MONGO_DB_NAME", DEFAULT_DB_NAME)
    db = client[name]
    ensure_collections_and_indexes(db)
    return client, db


def ensure_collections_and_indexes(db) -> None:
    """Create all 16 required collections (if missing) and define unique/query indexes."""
    existing = set(db.list_collection_names())
    for coll_name in REQUIRED_COLLECTIONS:
        if coll_name not in existing:
            db.create_collection(coll_name)

    # Master data unique indexes
    db.clients.create_index([("client_id", ASCENDING)], unique=True)
    db.projects.create_index([("project_id", ASCENDING)], unique=True)
    db.consultants.create_index([("consultant_id", ASCENDING)], unique=True)
    db.rate_cards.create_index(
        [
            ("rate_card_id", ASCENDING),
            ("grade", ASCENDING),
            ("effective_from", ASCENDING),
        ],
        unique=True,
    )
    db.holidays.create_index(
        [("calendar_id", ASCENDING), ("holiday_date", ASCENDING)], unique=True
    )
    db.fx_rates.create_index(
        [("month", ASCENDING), ("currency", ASCENDING)], unique=True
    )

    # Timesheets: preserve file order via unique seq_no; row_id is indexed non-uniquely
    # because the dataset contains a planted duplicate row_id (TS-01010).
    db.timesheets.create_index([("seq_no", ASCENDING)], unique=True)
    db.timesheets.create_index([("row_id", ASCENDING)])
    db.timesheets.create_index(
        [("consultant_id", ASCENDING), ("work_date", ASCENDING)]
    )
    db.timesheets.create_index([("project_id", ASCENDING), ("work_date", ASCENDING)])

    # Commands and transactional collections
    db.commands.create_index([("seq_no", ASCENDING)], unique=True)
    db.approvals.create_index(
        [("consultant_id", ASCENDING), ("week_start", ASCENDING)], unique=True
    )
    db.adjustments.create_index([("command_seq", ASCENDING)], unique=True)
    db.validation_results.create_index([("seq_no", ASCENDING)], unique=True)
    db.validation_results.create_index([("row_id", ASCENDING)])

    # Invoices, lines, payments, and reports
    db.invoices.create_index([("invoice_id", ASCENDING)], unique=True)
    db.invoices.create_index([("project_id", ASCENDING), ("month", ASCENDING)], unique=True)
    db.invoice_lines.create_index(
        [("invoice_id", ASCENDING), ("line_no", ASCENDING)], unique=True
    )
    db.payments.create_index(
        [("project_id", ASCENDING), ("invoice_month", ASCENDING)], unique=True
    )
    db.utilisation_reports.create_index(
        [("month", ASCENDING), ("consultant_id", ASCENDING)], unique=True
    )
    db.margin_reports.create_index(
        [("month", ASCENDING), ("project_id", ASCENDING)], unique=True
    )
