# PS-058 – Timesheet and Client Billing Engine for IT Services

Python + MongoDB backend engine for processing consultant timesheets, enforcing daily/submission/approval/cap rules, computing T&M, Fixed, and Retainer client invoices with GST and FX conversions, and generating monthly utilisation and profit-margin reports.

## Architecture & Rounding Policy

- **Database**: MongoDB (`PS058_Timesheet_Billing`) with 16 collections (`clients`, `projects`, `consultants`, `rate_cards`, `holidays`, `fx_rates`, `timesheets`, `commands`, `approvals`, `adjustments`, `invoices`, `invoice_lines`, `validation_results`, `payments`, `utilisation_reports`, `margin_reports`).
- **Arithmetic & Rounding**: All monetary calculations use `decimal.Decimal` with `ROUND_HALF_UP` (commercial half-up rounding):
  - Line amounts and USD invoice amounts are rounded to 2 decimal places (`6427.875 -> 6427.88`).
  - INR `invoice_total` is rounded to the nearest whole rupee (`0` decimal places, formatted with `.00`).

## Running the Engine

```bash
cd PS058_Timesheet_Billing
python3 main.py
```

Outputs are written to `output/`:
- `validation.csv`
- `invoices.csv`
- `invoice_lines.csv`
- `utilisation.csv`
- `margin.csv`

## Running Tests

```bash
cd PS058_Timesheet_Billing
pytest -v
```
