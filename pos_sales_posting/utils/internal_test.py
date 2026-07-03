#!/usr/bin/env python3
"""Internal end-to-end test for POS Sales Posting on a Frappe site."""

from __future__ import annotations

import frappe

from pos_sales_posting.constants import PROCESS_NAMING_SERIES
from pos_sales_posting.utils.posting_engine import process_store
from pos_sales_posting.utils.warehouse import get_warehouses_for_posting


def run(business_date: str = "2026-06-29", warehouse: str | None = None):
	frappe.set_user("Administrator")
	results = {"steps": [], "ok": True}

	# 1. Schema
	for dt in ("Process POS Sales Posting", "POS Sales Posting Entry"):
		if not frappe.db.has_column(dt, "naming_series"):
			results["steps"].append(f"FAIL: {dt} missing naming_series column")
			results["ok"] = False
			return results
	results["steps"].append("PASS: naming_series columns exist")

	# 2. Warehouses
	warehouses = get_warehouses_for_posting(auto_enable_from_modern_pos=True)
	if not warehouses:
		results["steps"].append("FAIL: no posting warehouses")
		results["ok"] = False
		return results
	target_wh = warehouse or warehouses[0]
	results["steps"].append(f"PASS: warehouse {target_wh}")

	# 3. Create / reuse process
	process_name = frappe.db.get_value(
		"Process POS Sales Posting",
		{"business_date": business_date},
		"name",
		order_by="creation desc",
	)
	if process_name:
		proc = frappe.get_doc("Process POS Sales Posting", process_name)
	else:
		proc = frappe.new_doc("Process POS Sales Posting")
		proc.naming_series = PROCESS_NAMING_SERIES
		proc.business_date = business_date
		proc.insert(ignore_permissions=True)
		process_name = proc.name
	results["steps"].append(f"PASS: process {process_name}")

	# 4. Start process (create store rows; reset already re-queues if reusing)
	proc = frappe.get_doc("Process POS Sales Posting", process_name)
	if proc.status == "Queued":
		proc.start_process()
		frappe.db.commit()
	elif proc.status != "Running" or not proc.stores:
		proc.reset_process()
		frappe.db.commit()

	# Run worker inline (no queue dependency)
	process_store(process_name, target_wh, business_date)
	proc.reload()

	store = next((s for s in proc.stores if s.store == target_wh), None)
	if not store:
		results["steps"].append("FAIL: store row missing")
		results["ok"] = False
		return results

	if store.status not in ("Completed", "Pending"):
		results["steps"].append(
			f"FAIL: store status={store.status} remarks={store.remarks}"
		)
		results["ok"] = False
		return results

	if not store.pos_sales_posting_entry:
		results["steps"].append(
			f"FAIL: no posting entry (status={store.status}, remarks={store.remarks})"
		)
		results["ok"] = False
		return results

	entry = frappe.get_doc("POS Sales Posting Entry", store.pos_sales_posting_entry)
	results["steps"].append(
		f"PASS: entry {entry.name} status={entry.status} "
		f"sales={entry.total_sales} invoices={entry.count_sales_invoices}"
	)

	if entry.count_sales_invoices == 0 and entry.count_return_invoices == 0:
		results["steps"].append("WARN: entry has zero invoices for this date")

	# 5. Save process doc (Series regression)
	proc.naming_series = proc.naming_series or PROCESS_NAMING_SERIES
	proc.save(ignore_permissions=True)
	results["steps"].append("PASS: process save with naming_series")

	results["entry"] = entry.name
	results["process"] = process_name
	return results


if __name__ == "__main__":
	import json
	import sys

	site = sys.argv[1] if len(sys.argv) > 1 else "demo"
	date = sys.argv[2] if len(sys.argv) > 2 else "2026-06-29"
	frappe.init(site=site)
	frappe.connect()
	out = run(business_date=date)
	print(json.dumps(out, indent=2))
	frappe.destroy()
