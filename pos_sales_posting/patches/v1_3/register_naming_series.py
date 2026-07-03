"""Ensure POS Sales Posting naming series exist in tabSeries."""

from pos_sales_posting.constants import ALL_NAMING_SERIES
from pos_sales_posting.utils.naming_series import ensure_naming_series


def execute():
	ensure_naming_series()
