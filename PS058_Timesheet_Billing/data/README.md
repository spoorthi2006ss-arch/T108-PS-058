# PS-058 – Timesheet and Client Billing Engine for IT Services — Sample Data Pack

Prepared by 10 SECONDS for Team T108.

## Files

| File | What it holds | Row count |
|---|---|---|
| `clients.csv` | 6 clients (INR / USD, GST registration, LUT, billing calendar) | 6 data rows |
| `projects.csv` | 12 projects: T&M, FIXED and RETAINER SOWs with caps and rates | 12 data rows |
| `consultants.csv` | Consultants with grade, location calendar, cost rate and approving manager | 25 data rows |
| `rate_cards.csv` | 3 client rate cards by grade with effective dates and multipliers | 16 data rows |
| `holidays.csv` | 2 location holiday calendars | 8 data rows |
| `fx_rates.csv` | Month-end USD→INR rates (margin report only) | 4 data rows |
| `timesheets.csv` | 3 months of timesheet rows (Jul–Sep 2026), ordered by submission time | 3987 data rows |
| `commands.txt` | Approvals, rejections, weekend approvals, adjustments, cap extension, milestones, invoice runs, payments and report prints | 397 command lines (excluding comments) |

Row numbers quoted below are 1-based data-row numbers (the header is row 0). Line numbers for `commands.txt` are physical line numbers including comment lines.

## Column reference

Conventions: dates `YYYY-MM-DD`; timestamps `YYYY-MM-DD HH:MM:SS` (24h, IST, no timezone suffix); money in Rs as plain decimals with 2 places (no commas, no symbol); percentages as plain numbers (12.5 means 12.5%); booleans `true`/`false`; IDs uppercase with a fixed prefix. An empty cell means "not applicable / not supplied" and only occurs in columns whose notes say so.

### `clients.csv`

| Column | Type | Units / format | Allowed values | Notes |
|---|---|---|---|---|
| client_id | string | CLT-nn | — | — |
| client_name | string | — | — | — |
| country | string | ISO-2 | IN, US | IN = Indian client |
| currency | enum | — | INR, USD | invoice currency |
| gst_registered | bool | — | — | — |
| gstin | string | 15 chars | — | empty for foreign clients |
| lut_on_file | bool | — | — | foreign clients: true → 0% GST (export), false → 18% |
| billing_calendar_id | string | — | holidays.csv | client-holiday dates for the 1.5x rule |

### `projects.csv`

| Column | Type | Units / format | Allowed values | Notes |
|---|---|---|---|---|
| project_id | string | PRJ-nn | — | — |
| client_id | string | — | clients.csv | — |
| project_name | string | — | — | — |
| sow_type | enum | — | T&M, FIXED, RETAINER | — |
| start_date | date | — | — | — |
| end_date | date | — | — | — |
| cap_hours | decimal | hours | — | T&M only; empty = no hour cap |
| cap_value | decimal | invoice currency | — | T&M only; empty = no value cap |
| default_rate | decimal | per hour, invoice currency | — | fallback when no rate-card row applies; empty = none |
| rate_card_id | string | — | rate_cards.csv | empty = no client rate card |
| overtime_allowed | bool | — | — | T&M weekday hours > 8 at 1.25x only if true |
| retainer_fee | decimal | Rs / month | — | RETAINER only |
| retainer_hours | decimal | hours / month | — | RETAINER only |
| sow_value | decimal | Rs | — | FIXED only; milestones are % of this |

### `consultants.csv`

| Column | Type | Units / format | Allowed values | Notes |
|---|---|---|---|---|
| consultant_id | string | CON-nnn | — | — |
| consultant_name | string | — | — | — |
| grade | enum | — | G1–G5 | G5 = manager |
| location | string | — | Bengaluru, Pune | — |
| holiday_calendar_id | string | — | holidays.csv | — |
| cost_rate | decimal | Rs per hour | — | for margin |
| manager_id | string | — | consultants.csv | approver; empty for the two managers (they approve each other) |

### `rate_cards.csv`

| Column | Type | Units / format | Allowed values | Notes |
|---|---|---|---|---|
| rate_card_id | string | RC-nn | — | one row per grade per effective period |
| client_id | string | — | clients.csv | — |
| currency | enum | — | INR, USD | — |
| grade | enum | — | G1–G5 | — |
| hourly_rate | decimal | per hour | — | — |
| effective_from | date | — | — | inclusive |
| effective_to | date | — | — | inclusive; empty = open-ended |
| weekend_multiplier | decimal | x | — | weekend / client-holiday hours with approval |
| overtime_multiplier | decimal | x | — | weekday hours above 8 on OT-allowed projects |

### `holidays.csv`

| Column | Type | Units / format | Allowed values | Notes |
|---|---|---|---|---|
| calendar_id | string | HOL-XXX | HOL-BLR, HOL-PUN | — |
| holiday_date | date | — | — | — |
| holiday_name | string | — | — | — |

### `fx_rates.csv`

| Column | Type | Units / format | Allowed values | Notes |
|---|---|---|---|---|
| month | string | YYYY-MM | — | — |
| currency | enum | — | USD | — |
| inr_per_unit | decimal | Rs, 4 dp | — | month-end rate |

### `timesheets.csv`

| Column | Type | Units / format | Allowed values | Notes |
|---|---|---|---|---|
| row_id | string | TS-nnnnn | — | unique except the planted duplicate |
| consultant_id | string | — | consultants.csv | — |
| project_id | string | — | projects.csv | empty for LEAVE and HOLIDAY rows |
| work_date | date | — | — | — |
| task_type | enum | — | BILLABLE, NON_BILLABLE, LEAVE, HOLIDAY | — |
| task_code | enum | — | DEV, TEST, DESIGN, SUPPORT, REVIEW, TRAINING, INTERNAL, LEAVE, HOLIDAY | activity; a consultant may log several rows per project per day with different task codes — daily limits apply to the sum |
| hours | decimal | hours, 2 dp | — | — |
| week_start | date | — | — | Monday of the work_date's week |
| submitted_ts | timestamp | — | — | same for every row of a consultant-week |

## Command file format

`commands.txt` holds one command per line in the form `COMMAND_NAME|arg1|arg2|...`. Commands must be processed strictly in file order. Lines starting with `#` are comments and blank lines are ignored. An empty argument (two adjacent `|`) means "not supplied". Every command used in this pack:

| Command | Arguments (in order) | Meaning |
|---|---|---|
| `APPROVE` | `consultant_id|week_start|approver_id|approved_ts` | approve and lock the consultant's week |
| `REJECT` | `consultant_id|week_start|approver_id|rejected_ts|reason` | reject the week (rows not billable) |
| `APPROVE_WEEKEND` | `project_id|consultant_id|work_date|approval_ref` | written client approval for weekend / client-holiday hours on that date |
| `ADJUST` | `consultant_id|project_id|work_date|delta_hours|adjust_ts|reason` | signed delta to a locked row, billed on the next invoice |
| `CAP_EXTENSION` | `project_id|effective_date|new_cap_hours|new_cap_value` | raise the SOW caps from the effective date only |
| `MILESTONE` | `project_id|milestone_no|percent_of_sow|accepted_ts` | FIXED project milestone acceptance |
| `GENERATE_INVOICE` | `month|invoice_date` | invoice every project for the month (YYYY-MM) |
| `PAYMENT` | `project_id|invoice_month|paid_date` | full payment of that project's invoice for the month |
| `PRINT_UTILISATION` | `month` | utilisation per consultant for the month |
| `PRINT_MARGIN` | `month` | margin per project for the month (USD converted at the month-end rate) |

## Planted scenarios

Every edge case in the brief, mapped to the exact record where it occurs, followed by extra traps.

- **EC-01 Consultant on two projects with 6 and 5 billable hours on the same day (11 total, exceeds 10 billable)**
  - CON-001 on 2026-07-15: 6.00 h BILLABLE on PRJ-01 and 5.00 h BILLABLE on PRJ-02 = 11 billable hours (> 10) — the daily validation must flag the day — `timesheets.csv rows 677, 678`
- **EC-02 Rate card effective on the work date itself versus the day after**
  - CON-003 (G3, PRJ-01 on RC-01): 8 h on 2026-08-18 bills at Rs 2,400 (old row ends 08-18); 8 h on 2026-08-19 bills at Rs 2,550 (new row effective that very day) — `rate_cards.csv RC-01 G3 rows; timesheets.csv rows 2193, 2194`
- **EC-03 Cap hours reached mid-day: splitting one row into billed and over-cap portions**
  - PRJ-08 cap_hours = 291.50; CON-010 (only consultant) has 288.00 billable hours before 2026-08-20, so the 8 h row that day splits into 3.50 h billed + 4.50 h UNBILLED_OVER_CAP; all later rows are UNBILLED_OVER_CAP until the cap extension — `projects.csv PRJ-08 (row 8); timesheets.csv row 2285`
- **EC-04 Retainer carry-forward where 20% of retainer hours is fractional**
  - PRJ-04 RETAINER: retainer_hours 87; CON-004 logs exactly 60.00 h in July (27 unused; 20% of 87 = 17.4 h carries) and exactly 110.00 h in August (87 + 17.4 = 104.4 covered; 5.6 h overage at rate x 1.10) — `projects.csv PRJ-04 (row 4); timesheets.csv rows 21, 24, 27, 458, 461, 464 … 1331 (23 rows) and rows 1685, 1687, 1689, 1691, 1692, 1694 … 2832 (23 rows)`
- **EC-05 Timesheet submitted at exactly Tuesday 18:00**
  - CON-005 week 2026-08-03 submitted at 2026-08-11 18:00:00 = exactly the Tuesday 18:00 deadline — on time — `timesheets.csv rows 1715, 1716, 1717, 1718, 1719`
- **EC-06 USD invoice line summing to a half-cent**
  - CON-009 (G3, RC-03 USD 42.15/h) bills exactly 152.50 h on PRJ-07 in August → 6,427.875 USD: the line sits on a half cent; the USD invoice is rounded to 2 decimals (state your rounding mode) — `timesheets.csv CON-009 PRJ-07 August rows (shortened rows: rows 1614, 1615)`
- **EC-07 Client with exactly 2,000 quarterly hours**
  - CLT-03 (PRJ-05 + PRJ-06, consultants CON-005..CON-008) has exactly 2,000.00 billable hours in Jul–Sep 2026 — not > 2,000, so no 3% volume discount on the October invoices — `timesheets.csv rows of PRJ-05 and PRJ-06`
- **EC-08 Adjustment arriving after the project end date**
  - PRJ-10 ended 2026-08-31; ADJUST +2.00 h for CON-011 on 2026-08-27 arrives 2026-09-08 after the August timesheet is locked — billed as a delta on the September invoice — `projects.csv PRJ-10 (row 10); commands.txt line 259`
- **Extra traps (not in the brief, but realistic):**
  - CAP_EXTENSION on PRJ-08 raising cap_hours by 200 effective 2026-09-14 — hours between the cap hit and 2026-09-13 stay UNBILLED_OVER_CAP; billing resumes from 09-14 only — `commands.txt line 275`
  - CON-006 same week submitted at 2026-08-11 18:00:01 — one second late: accepted but billed in the next invoice cycle (September) — `timesheets.csv rows 1720, 1721, 1722, 1723, 1724`
  - Negative ADJUST −1.50 h on a locked July row of CON-003 — appears as a credit line on the August invoice — `commands.txt line 188`
  - CON-013 on 2026-07-23: 10 h BILLABLE + 3 h NON_BILLABLE = 13 h (> 12 h daily total) — invalid — `timesheets.csv rows 987, 988`
  - CON-003 on 2026-09-09: a 4 h LEAVE row plus 4 h BILLABLE — a day with any LEAVE row must have 0 billable hours (invalid) — `timesheets.csv rows 3094, 3095`
  - CON-011 (Pune calendar) books HOLIDAY on 2026-08-28 (Varamahalakshmi — Bengaluru calendar only) — invalid HOLIDAY row — `timesheets.csv row 2360`
  - CON-012 week 2026-07-13 submitted 2026-08-21 18:00:00 — 31 days after the 2026-07-21 18:00 deadline: REJECTED_LATE — `timesheets.csv rows 2027, 2028, 2029, 2030, 2031, 2032 … 2037 (11 rows)`
  - CON-012 is G5 on PRJ-11; RC-01 has no G5 rate and PRJ-11 has no default_rate — every PRJ-11 row is UNRATED and blocks PRJ-11's invoice — `projects.csv PRJ-11 (row 11)`
  - CON-003 works Saturday 2026-09-05 with an APPROVE_WEEKEND command (bills at 1.5x) and Saturday 2026-09-12 without one (bills at 1.0x) — `timesheets.csv row 2627 and row 3101; commands.txt line 242`
  - CON-011 on 2026-07-29: 9.50 h on PRJ-10 (overtime_allowed false) — 1.5 h extra billed at 1.0x and flagged — `timesheets.csv row 1132`
  - PRJ-02 (FIXED): milestone 3 accepted on 2026-09-18 before milestone 2 — must not be invoiced before milestone 2 (2026-09-29) — `commands.txt line 304`
  - CLT-05 is a foreign client with lut_on_file = false — 18% GST applies to its USD invoices (CLT-04 with LUT: 0%) — `clients.csv CLT-05 (row 5)`
  - PRJ-03: July invoice (2026-08-03) paid on 2026-08-13 = day 10 → 1% early-payment credit note on the August invoice; the August invoice paid on day 11 earns none — `commands.txt line 160 and line 276`
  - CON-013 week 2026-09-21 is REJECTED by the manager — none of its rows may be billed — `commands.txt line 343`
  - CON-013 rolls down to 3 billable h/day from August (utilisation < 60% in August and September) — BENCH_RISK — `consultants.csv CON-013 (row 13)`
  - PRJ-12 has cap_hours 3919.00 and cap_value Rs 3918000.00 at Rs 2,000/h — the value cap (1959 h) is reached first, before the hour cap (the project logs 2800.00 billable hours in the quarter) — `projects.csv PRJ-12 (row 12)`
  - Exact duplicate timesheet row (TS-01010 appears twice, same consultant/project/date/hours) — the second copy must be rejected as a duplicate, not billed twice — `timesheets.csv rows 1010, 1011`

## What is NOT in this pack

Expected outputs are not provided for this set. Validate your engine with your own test suite against the rules in your brief (BR-01 … BR-nn). A separate hidden input set with the same schema will be used at final evaluation; outputs are compared field-for-field, so follow the column formats above exactly in your own output.

## Output format expected at evaluation

Produce these CSV files (header row, same conventions as above, rows sorted as stated). Where the brief is silent on a format detail the choice below is binding for evaluation.

### `validation.csv`

One row per timesheet row, in file order.

Columns, in order: `row_id`, `status`, `reason_code`, `billing_month`

### `invoices.csv`

One row per project per GENERATE_INVOICE (blocked projects included with status BLOCKED_UNRATED).

Columns, in order: `invoice_id`, `project_id`, `client_id`, `month`, `invoice_date`, `currency`, `billable_hours`, `over_cap_hours`, `time_amount`, `retainer_amount`, `milestone_amount`, `adjustment_amount`, `volume_discount`, `credit_note`, `taxable_amount`, `gst_rate`, `gst_amount`, `invoice_total`, `status`

### `invoice_lines.csv`

Itemised lines per invoice.

Columns, in order: `invoice_id`, `line_no`, `line_type`, `consultant_id`, `work_month`, `rate`, `multiplier`, `hours`, `amount`

### `utilisation.csv`

One row per consultant per PRINT_UTILISATION.

Columns, in order: `month`, `consultant_id`, `working_days`, `leave_hours`, `available_hours`, `billable_hours`, `utilisation_pct`, `flag`

### `margin.csv`

One row per project per PRINT_MARGIN.

Columns, in order: `month`, `project_id`, `revenue_inr`, `cost_inr`, `margin_inr`, `margin_pct`

Binding choices: validation `status` is VALID, INVALID, LATE_NEXT_CYCLE, REJECTED_LATE, UNRATED, UNBILLED_OVER_CAP, REJECTED_BY_MANAGER or DUPLICATE (a split cap row is reported as VALID with reason_code `PARTIAL_OVER_CAP`); `billing_month` is YYYY-MM or empty. invoice_id = INV-<project_id>-<YYYYMM>. line_type is TIME, OVERTIME, WEEKEND, OT_FLAGGED, RETAINER_FEE, RETAINER_OVERAGE, MILESTONE, ADJUSTMENT, CREDIT_NOTE or VOLUME_DISCOUNT. USD amounts 2 dp, INR invoice_total rounded to the rupee. `flag` is BENCH_RISK or empty.
