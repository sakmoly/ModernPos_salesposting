"""Register naming series used by POS Sales Posting DocTypes."""

import frappe

from pos_sales_posting.constants import ALL_NAMING_SERIES


def ensure_naming_series(series_list=None):
	"""Insert missing rows in tabSeries so autoname can allocate document IDs."""
	for series in series_list or ALL_NAMING_SERIES:
		if frappe.db.exists("Series", series):
			continue
		frappe.db.sql(
			"INSERT INTO `tabSeries` (`name`, `current`) VALUES (%s, 0)",
			series,
		)
