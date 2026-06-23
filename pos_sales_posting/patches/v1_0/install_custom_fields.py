"""
Install custom fields for POS Sales Posting.
Runs automatically on first install via patches.txt.
"""

import frappe


def execute():
    from pos_sales_posting.utils.install import create_custom_fields_for_app
    create_custom_fields_for_app()
