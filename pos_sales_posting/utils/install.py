"""
install.py
Programmatically creates all Custom Fields required by POS Sales Posting.
Run via: bench execute pos_sales_posting.utils.install.create_custom_fields
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


CUSTOM_FIELDS = {
    # ---- Warehouse ----
    "Warehouse": [
        {
            "fieldname": "custom_include_in_pos_sales_posting",
            "label": "Include in POS Sales Posting",
            "fieldtype": "Check",
            "insert_after": "is_group",
            "default": "0",
            "module": "POS Posting",
            "description": "If checked, this warehouse/store will be included in the daily POS Sales Posting process.",
        }
    ],
    # ---- POS Profile ----
    "POS Profile": [
        {
            "fieldname": "custom_pos_sales_posting_section",
            "label": "POS Sales Posting Settings",
            "fieldtype": "Section Break",
            "insert_after": "write_off_account",
            "module": "POS Posting",
            "collapsible": 1,
        },
        {
            "fieldname": "custom_default_customer",
            "label": "Default Customer (Consolidated Invoice)",
            "fieldtype": "Link",
            "options": "Customer",
            "insert_after": "custom_pos_sales_posting_section",
            "module": "POS Posting",
            "description": "Customer used for consolidated daily sales/return invoices.",
        },
        {
            "fieldname": "custom_deposit_bank_account",
            "label": "Deposit Bank Account",
            "fieldtype": "Link",
            "options": "Account",
            "insert_after": "custom_default_customer",
            "module": "POS Posting",
            "description": "Bank account used for daily cash deposit journal entry.",
        },
        {
            "fieldname": "custom_shortage_excess_account",
            "label": "Shortage / Excess Account",
            "fieldtype": "Link",
            "options": "Account",
            "insert_after": "custom_deposit_bank_account",
            "module": "POS Posting",
            "description": "Account for write-off of cash shortage or excess.",
        },
        {
            "fieldname": "custom_cash_movement_account",
            "label": "Cash Movement Clearing Account",
            "fieldtype": "Link",
            "options": "Account",
            "insert_after": "custom_shortage_excess_account",
            "module": "POS Posting",
            "description": "Clearing account used for Cash In / Cash Out journal entries.",
        },
        {
            "fieldname": "custom_consolidated_item",
            "label": "Consolidated Sales Item",
            "fieldtype": "Link",
            "options": "Item",
            "insert_after": "custom_cash_movement_account",
            "module": "POS Posting",
            "description": "Item used as the single line in the consolidated sales invoice.",
        },
        {
            "fieldname": "custom_vat_account",
            "label": "VAT Output Account",
            "fieldtype": "Link",
            "options": "Account",
            "insert_after": "custom_consolidated_item",
            "module": "POS Posting",
        },
    ],
    # ---- Mode of Payment ----
    "Mode of Payment": [
        {
            "fieldname": "custom_commission_section",
            "label": "Bank Commission",
            "fieldtype": "Section Break",
            "insert_after": "accounts",
            "module": "POS Posting",
            "collapsible": 1,
        },
        {
            "fieldname": "custom_commission_percentage",
            "label": "Commission %",
            "fieldtype": "Percent",
            "insert_after": "custom_commission_section",
            "module": "POS Posting",
            "default": "0",
            "description": "Bank commission percentage deducted per transaction.",
        },
        # ── CHANGE 1: Fixed Amount commission field ──────────────────────────
        {
            "fieldname": "custom_commission_fixed_amount",
            "label": "Commission Fixed Amount",
            "fieldtype": "Currency",
            "insert_after": "custom_commission_percentage",
            "module": "POS Posting",
            "default": "0",
            "description": (
                "Fixed fee charged per transaction in addition to the percentage commission. "
                "Used for providers like Tabby that charge a flat fee per transaction. "
                "Total commission = (Amount × Commission %) + Fixed Amount per transaction."
            ),
        },
        # ─────────────────────────────────────────────────────────────────────
        {
            "fieldname": "custom_commission_cap",
            "label": "Commission Cap (SAR)",
            "fieldtype": "Currency",
            "insert_after": "custom_commission_fixed_amount",
            "module": "POS Posting",
            "default": "0",
            "description": "Maximum commission amount per transaction regardless of percentage (0 = no cap). Applied after percentage+fixed are summed.",
        },
        {
            "fieldname": "custom_commission_vat",
            "fieldtype": "Check",
            "label": "Apply VAT on Commission (15%)",
            "insert_after": "custom_commission_cap",
            "description": "Bank charges 15% VAT on commission fees",
            "default": "1",
            "module": "POS Posting",
        },
        {
            "fieldname": "custom_commission_account",
            "label": "Commission Account",
            "fieldtype": "Link",
            "options": "Account",
            "insert_after": "custom_commission_vat",
            "module": "POS Posting",
            "description": "Expense account for bank commission charges.",
        },
    ],
    # ---- POS Opening Entry ----
    "POS Opening Entry": [
        {
            "fieldname": "custom_store",
            "label": "Store (Warehouse)",
            "fieldtype": "Link",
            "options": "Warehouse",
            "insert_after": "pos_profile",
            "module": "POS Posting",
            "fetch_from": "pos_profile.warehouse",
            "fetch_if_empty": 1,
        },
        {
            "fieldname": "custom_ready_to_close",
            "label": "Ready to Close",
            "fieldtype": "Check",
            "insert_after": "status",
            "default": "0",
            "module": "POS Posting",
            "description": "Mark when cashier has completed their session and submitted Z-Out.",
        },
        {
            "fieldname": "custom_opening_amount",
            "label": "Opening Amount",
            "fieldtype": "Currency",
            "insert_after": "custom_ready_to_close",
            "module": "POS Posting",
        },
        {
            "fieldname": "custom_closing_amount",
            "label": "Closing Amount",
            "fieldtype": "Currency",
            "insert_after": "custom_opening_amount",
            "module": "POS Posting",
        },
        {
            "fieldname": "custom_deposit",
            "label": "Deposit",
            "fieldtype": "Currency",
            "insert_after": "custom_closing_amount",
            "module": "POS Posting",
        },
        {
            "fieldname": "custom_cash_in",
            "label": "Cash In",
            "fieldtype": "Currency",
            "insert_after": "custom_deposit",
            "module": "POS Posting",
        },
        {
            "fieldname": "custom_cash_drop",
            "label": "Cash Drop (Cash Out)",
            "fieldtype": "Currency",
            "insert_after": "custom_cash_in",
            "module": "POS Posting",
        },
    ],
    # ── CHANGE 2: Store-specific account on POS Payment Method child table ───
    # POS Payment Method is the child DocType of POS Profile (table field: payments)
    "POS Payment Method": [
        {
            "fieldname": "custom_account",
            "label": "Account Override",
            "fieldtype": "Link",
            "options": "Account",
            "insert_after": "mode_of_payment",
            "module": "POS Posting",
            "description": (
                "Store-specific account for this payment mode. "
                "If set, this account is used instead of the default account configured "
                "in the Mode of Payment doctype. Allows different cash/bank accounts "
                "per store when the same Mode of Payment is used across multiple POS Profiles."
            ),
        },
    ],
    # ─────────────────────────────────────────────────────────────────────────
    # ---- Sales Invoice ----
    "Sales Invoice": [
        {
            "fieldname": "custom_store",
            "label": "Store (Warehouse)",
            "fieldtype": "Link",
            "options": "Warehouse",
            "insert_after": "pos_profile",
            "module": "POS Posting",
            "fetch_from": "pos_profile.warehouse",
            "fetch_if_empty": 1,
            "print_hide": 1,
        },
        {
            "fieldname": "custom_pos_sales_posting_entry",
            "label": "POS Sales Posting Entry",
            "fieldtype": "Link",
            "options": "POS Sales Posting Entry",
            "insert_after": "custom_store",
            "module": "POS Posting",
            "read_only": 1,
            "print_hide": 1,
        },
    ],
    # ---- Journal Entry ----
    "Journal Entry": [
        {
            "fieldname": "custom_pos_sales_posting_entry",
            "label": "POS Sales Posting Entry",
            "fieldtype": "Link",
            "options": "POS Sales Posting Entry",
            "insert_after": "remark",
            "module": "POS Posting",
            "read_only": 1,
            "print_hide": 1,
        },
    ],
}


def create_custom_fields_for_app():
    """Main entry point."""
    create_custom_fields(CUSTOM_FIELDS, update=True)
    from pos_sales_posting.utils.naming_series import ensure_naming_series

    ensure_naming_series()
    frappe.db.commit()
    print("✅ POS Sales Posting custom fields created/updated successfully.")
