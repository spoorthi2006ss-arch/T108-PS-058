"""Main entry point for PS-058 Timesheet and Client Billing Engine."""

import os
import sys

# Ensure project root is on sys.path regardless of working directory
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from commands.command_processor import CommandProcessor
from database.connection import get_database
from database.import_data import import_all_data
from modules.entities import MasterDataStore
from modules.invoices import export_invoices_csv
from modules.margin import export_margin_csv
from modules.utilisation import export_utilisation_csv
from modules.validation import export_validation_csv


def run_engine(
    data_dir: str | None = None,
    output_dir: str | None = None,
    mongo_uri: str | None = None,
    db_name: str | None = None,
) -> dict:
    """Execute the full PS-058 Timesheet & Billing workflow and export all 5 CSV files."""
    resolved_data_dir = data_dir or os.path.join(BASE_DIR, "data")
    resolved_output_dir = output_dir or os.path.join(BASE_DIR, "output")

    # 1. Connect to MongoDB and initialize collections/indexes
    client, db = get_database(mongo_uri=mongo_uri, db_name=db_name)
    try:
        # 2. Import original CSVs and commands.txt into MongoDB
        import_counts = import_all_data(db, resolved_data_dir, reset_transactional=True)

        # 3. Load master entity store
        store = MasterDataStore(db)

        # 4-8. Process commands strictly in file order (validation, billing, invoices, utilisation, margin)
        processor = CommandProcessor(db, store)
        proc_summary = processor.process_all()

        # 9. Export all five required evaluation CSVs
        val_csv = export_validation_csv(db, resolved_output_dir)
        inv_csv, lines_csv = export_invoices_csv(db, resolved_output_dir)
        util_csv = export_utilisation_csv(db, resolved_output_dir)
        margin_csv = export_margin_csv(db, resolved_output_dir)

        return {
            "import_counts": import_counts,
            "processing": proc_summary,
            "outputs": {
                "validation": val_csv,
                "invoices": inv_csv,
                "invoice_lines": lines_csv,
                "utilisation": util_csv,
                "margin": margin_csv,
            },
        }
    finally:
        client.close()


def main() -> None:
    result = run_engine()
    print("=" * 64)
    print("PS-058 Timesheet and Client Billing Engine - Execution Complete")
    print("=" * 64)
    print("Imported records:", result["import_counts"])
    print("Commands processed:", result["processing"]["commands_processed"])
    print("Invoices generated:", result["processing"]["invoices_generated"])
    print("Payments recorded:", result["processing"]["payments_recorded"])
    print("Utilisation months:", result["processing"]["utilisation_months"])
    print("Margin months:", result["processing"]["margin_months"])
    print("Exported output files:")
    for key, path in result["outputs"].items():
        print(f"  - {key}: {path}")


if __name__ == "__main__":
    main()
