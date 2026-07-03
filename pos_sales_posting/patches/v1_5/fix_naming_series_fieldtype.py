"""Convert naming_series from Series to Select and sync DB columns."""

import frappe

from pos_sales_posting.constants import (
	ENTRY_NAMING_SERIES,
	PROCESS_NAMING_SERIES,
	SCHEDULE_NAMING_SERIES,
)
from pos_sales_posting.patches.v1_4.sync_doctype_schema import _backfill, _sync_doctype


def execute():
	_updates = (
		("Process POS Sales Posting", PROCESS_NAMING_SERIES),
		("POS Sales Posting Entry", ENTRY_NAMING_SERIES),
		("POS Auto Posting Schedule", SCHEDULE_NAMING_SERIES),
	)
	for doctype, series in _updates:
		frappe.db.set_value(
			"DocField",
			{"parent": doctype, "fieldname": "naming_series"},
			{
				"fieldtype": "Select",
				"options": series,
				"read_only": 1,
			},
		)
		_sync_doctype(doctype)
		_backfill(doctype, series)

	frappe.clear_cache()
	frappe.db.commit()
