# POS Sales Posting — ERPNext Custom App

> **Daily POS reconciliation, consolidated invoicing, and journal entry automation for Moosa Trading**

---

## Table of Contents

1. [Overview](#overview)
2. [Architecture](#architecture)
3. [Prerequisites](#prerequisites)
4. [Installation](#installation)
5. [Configuration](#configuration)
6. [Daily Workflow](#daily-workflow)
7. [DocType Reference](#doctype-reference)
8. [Custom Fields Added](#custom-fields-added)
9. [Background Jobs](#background-jobs)
10. [Troubleshooting](#troubleshooting)
11. [Development](#development)

---

## Overview

`pos_sales_posting` automates the daily back-office posting workflow for stores using **AnimoRetail POS** synced with **ERPNext**. Every morning, accounting users process the previous day's POS sales across all stores in a single click.

**What it automates:**
- Validates all cashier sessions are closed (Ready to Close)
- Aggregates sales, returns, VAT, and payment-mode totals per store
- Allows manual adjustment of actual collected amounts before posting
- Creates POS Closing Entry, consolidated Sales/Return Invoices, and Journal Entries (Deposit, Cash In/Out, Bank Commission)

---

## Architecture

```
Process POS Sales Posting (1 per business date)
  └── stores[] (child table — one row per store/warehouse)
        └── POS Sales Posting Entry (1 per store)
              └── payment_summary[] (one row per Mode of Payment)
                    └── On Post:
                          ├── POS Closing Entry
                          ├── Consolidated Sales Invoice
                          ├── Consolidated Return Invoice
                          ├── Deposit Journal Entry
                          ├── Cash Movement Journal Entry
                          └── Commission Journal Entry
```

**Background Processing:**
- Each store's calculation runs as a separate **RQ (Redis Queue)** job — long queue
- The Process form polls every 5 seconds and shows a real-time progress dashboard
- Failed jobs can be resumed without reprocessing completed stores

---

## Prerequisites

| Requirement | Version |
|-------------|---------|
| ERPNext     | v14 / v15 |
| Frappe      | v14 / v15 |
| Python      | 3.10+   |
| Redis       | 6+      |
| Node.js     | 16+     |

---

## Installation

### Step 1 — Get the app

```bash
# From your bench directory
cd /home/frappe/frappe-bench

bench get-app pos_sales_posting /path/to/pos_sales_posting
# OR from Git (once hosted):
# bench get-app pos_sales_posting https://github.com/yourorg/pos_sales_posting
```

### Step 2 — Install on your site

```bash
bench --site your-site.com install-app pos_sales_posting
```

This will:
- Migrate the database (create DocType tables)
- Run `patches.txt` → installs all custom fields automatically

### Step 3 — Build frontend assets

```bash
bench build --app pos_sales_posting
```

### Step 4 — Restart services

```bash
bench restart
# Or on production:
sudo supervisorctl restart all
```

### Step 5 — Verify installation

```bash
bench --site your-site.com list-apps
# Should show: pos_sales_posting
```

---

## Configuration

### A. Warehouse — Mark stores for posting

1. Go to **Stock > Warehouse**
2. Open each store warehouse
3. Enable **"Include in POS Sales Posting"** checkbox *(added by this app)*

### B. POS Profile — Configure per-store settings

For each store's POS Profile, fill in the **POS Sales Posting Settings** section:

| Field | Purpose |
|-------|---------|
| Default Customer | Customer used on consolidated invoices |
| Deposit Bank Account | Bank account for daily deposit JE |
| Shortage / Excess Account | Write-off account for cash differences |
| Cash Movement Clearing Account | Clearing account for Cash In/Out JE |
| Consolidated Sales Item | Item used on consolidated invoice line |
| VAT Output Account | Tax account for consolidated invoice |

### C. Mode of Payment — Bank commissions

For payment modes like Mada, Visa, Master, Tabby, Tamara:

1. Go to **Accounts > Mode of Payment**
2. Open the relevant MOP
3. Fill in the **Bank Commission** section *(added by this app)*:
   - **Commission %** — e.g. `1.5` for 1.5%
   - **Commission Account** — expense account for commission charges

### D. POS Opening Entry — Cashier fields

The following fields are added to **POS Opening Entry** (synced from AnimoRetail):

- `custom_ready_to_close` — cashier marks when session is closed
- `custom_opening_amount` — float amount in drawer at open
- `custom_closing_amount` — float amount in drawer at close
- `custom_deposit` — amount deposited to safe/bank
- `custom_cash_in` — cash added to drawer during shift
- `custom_cash_drop` — cash removed from drawer during shift

### E. Create Consolidated Sales Item

Create a non-stock item in ERPNext:

- **Item Code:** `POS-CONSOLIDATED-SALES`
- **Item Name:** `POS Consolidated Sales`
- **Item Group:** Services (or similar)
- Assign the same income account as the POS Profile

---

## Daily Workflow

### Morning routine (next-day posting)

```
1. [AnimoRetail] Cashiers complete sessions → mark Ready to Close
2. [ERPNext] Accounting user opens: POS Sales Posting > Process POS Sales Posting
3. Set Business Date = previous day → Save
4. Click [Start Process]
   → System creates one background job per store
   → Real-time dashboard shows progress
5. When stores complete → POS Sales Posting Entry records are created (one per store)
6. Open each POS Sales Posting Entry:
   → Review calculated totals vs. Z-Out report from store
   → Adjust "Actual Amount" per payment mode if needed
   → Difference (Shortage/Excess) is calculated automatically
   → Save
7. Click [▶ Start Post]
   → Background job creates:
      - POS Closing Entry
      - Consolidated Sales Invoice (submitted)
      - Consolidated Return Invoice (submitted)
      - Deposit Journal Entry (submitted)
      - Cash Movement Journal Entry (submitted, if Cash In/Out)
      - Commission Journal Entry (submitted, if commissions)
8. Status changes to Posted ✓
```

### If some stores fail

- The Process POS Sales Posting status becomes **Partially Completed**
- Click **Resume Process** to re-run only the failed/pending stores
- Or click **Close Process** to manually close it

---

## DocType Reference

### Process POS Sales Posting

| Field | Description |
|-------|-------------|
| Business Date | The date being processed |
| Status | Queued / Running / Completed / Partially Completed / Closed |
| Stores | Child table — one row per warehouse |

**Actions:**
- `Start Process` — Populate stores and enqueue jobs
- `Resume Process` — Re-queue incomplete stores
- `Close Process` — Manually close (marks as Partially Completed)

---

### Process POS Sales Posting Store (child)

| Field | Description |
|-------|-------------|
| Store | Warehouse link |
| Status | Queue / Running / Completed / Pending / Failed |
| Total Opening Entries | Total cashier sessions |
| Total Pending | Sessions not yet Ready to Close |
| POS Sales Posting Entry | Link to the created entry |
| Remarks | Error message if failed |

---

### POS Sales Posting Entry

| Section | Fields |
|---------|--------|
| Header | Process, Business Date, Store, POS Profile, Status |
| Sales Summary | Total Sales, Returns, Net Sales, Invoice counts |
| VAT Summary | Total VAT, Return VAT, Net VAT |
| Cash Flow | Opening, Closing, Deposit, Cash In, Cash Out |
| Payment Summary | Child table (see below) |
| Posted Documents | Links to all created documents |

**Actions:**
- `▶ Start Post` (Draft) — Queue the posting job
- `⟳ Retry Post` (Failed) — Re-queue after failure

---

### POS Sales Posting Payment Summary (child)

| Field | Description |
|-------|-------------|
| Mode of Payment | Cash / Mada / Visa / etc. |
| Expected Amount | Calculated from POS sessions |
| Actual Amount | **Editable** — enter actual from Z-Out report |
| Difference | Actual minus Expected (auto-calculated) |
| Bank Commission % | From Mode of Payment configuration |
| Commission Amount | Actual × Commission % (auto-calculated) |

---

## Custom Fields Added

The app automatically adds these custom fields on install:

### Warehouse
- `custom_include_in_pos_sales_posting` (Check)

### POS Profile  
- `custom_default_customer` (Link → Customer)
- `custom_deposit_bank_account` (Link → Account)
- `custom_shortage_excess_account` (Link → Account)
- `custom_cash_movement_account` (Link → Account)
- `custom_consolidated_item` (Link → Item)
- `custom_vat_account` (Link → Account)

### Mode of Payment
- `custom_commission_percentage` (Percent)
- `custom_commission_account` (Link → Account)

### POS Opening Entry
- `custom_store` (Link → Warehouse)
- `custom_ready_to_close` (Check)
- `custom_opening_amount` (Currency)
- `custom_closing_amount` (Currency)
- `custom_deposit` (Currency)
- `custom_cash_in` (Currency)
- `custom_cash_drop` (Currency)

### Sales Invoice
- `custom_store` (Link → Warehouse)
- `custom_pos_sales_posting_entry` (Link → POS Sales Posting Entry)

### Journal Entry
- `custom_pos_sales_posting_entry` (Link → POS Sales Posting Entry)

---

## Background Jobs

Jobs are submitted to the **long** Redis queue. To monitor:

```bash
# View RQ job status in ERPNext
Desk > Background Jobs

# Or from terminal
bench --site your-site.com show-pending-jobs
```

Jobs are named:
- `POS Sales Posting | PSP-YYYY-XXXX | Store Name`
- `POS Post | PSPE-YYYY-XXXX`

---

## Troubleshooting

### Stores stuck in "Running"

The scheduler automatically resets jobs stuck for >2 hours. To force-reset manually:

```python
# bench console
import frappe
frappe.db.set_value("POS Sales Posting Entry", "PSPE-XXXX", "status", "Failed")
frappe.db.commit()
```

### Custom fields not created

```bash
bench --site your-site.com execute pos_sales_posting.utils.install.create_custom_fields_for_app
bench --site your-site.com migrate
```

### Rebuild assets after code changes

```bash
bench build --app pos_sales_posting
bench --site your-site.com clear-cache
```

---

## Development

### Run tests

```bash
bench --site your-site.com run-tests --app pos_sales_posting
```

### Re-run patches manually

```bash
bench --site your-site.com run-patch pos_sales_posting.patches.v1_0.install_custom_fields
```

### Uninstall

```bash
bench --site your-site.com uninstall-app pos_sales_posting
bench remove-app pos_sales_posting
```

---

## Changelog

### v1.0.0 (Initial Release)
- Process POS Sales Posting with real-time store progress dashboard
- POS Sales Posting Entry with editable payment reconciliation
- Consolidated Sales/Return Invoice generation
- Deposit, Cash Movement, and Bank Commission Journal Entries
- Resume and Close process controls
- Stale-job auto-cleanup scheduler
- Full custom field installer

---

## Support

For issues, contact your ERPNext implementation partner or raise a GitHub issue.
# pos_sales_posting
