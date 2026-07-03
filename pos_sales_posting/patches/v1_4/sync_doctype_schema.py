"""Sync POS Sales Posting DocType tables and backfill naming_series."""

import frappe

from pos_sales_posting.constants import (
	ENTRY_NAMING_SERIES,
	PROCESS_NAMING_SERIES,
	SCHEDULE_NAMING_SERIES,
)


def execute():
	_sync_doctype("Process POS Sales Posting")
	_sync_doctype("POS Sales Posting Entry")
	_sync_doctype("POS Auto Posting Schedule")

	_backfill("Process POS Sales Posting", PROCESS_NAMING_SERIES)
	_backfill("POS Sales Posting Entry", ENTRY_NAMING_SERIES)
	_backfill("POS Auto Posting Schedule", SCHEDULE_NAMING_SERIES)

	frappe.db.commit()


def _sync_doctype(doctype: str):
	frappe.db.updatedb(doctype)
	frappe.clear_cache(doctype=doctype)


def _backfill(doctype: str, series: str):
	if not frappe.db.has_column(doctype, "naming_series"):
		return
	frappe.db.sql(
		f"""
		UPDATE `tab{doctype}`
		SET naming_series = %s
		WHERE IFNULL(naming_series, '') = ''
		""",
		series,
	)
