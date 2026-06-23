"""
patches/v1_1/add_commission_fixed_amount_and_store_account.py
-------------------------------------------------------------
Migration patch that adds:

  CHANGE 1 — Mode of Payment: custom_commission_fixed_amount (Currency)
      Fixed fee per transaction on top of the percentage commission.
      Used for providers like Tabby that charge a flat fee per swipe.

  CHANGE 2 — POS Payment Method (child of POS Profile): custom_account (Link → Account)
      Store-specific account override for a payment mode.
      If set, this account is used instead of the company-level default
      on the Mode of Payment doctype.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
    create_custom_fields(
        {
            # ── CHANGE 1 ──────────────────────────────────────────────────────
            "Mode of Payment": [
                {
                    "fieldname": "custom_commission_fixed_amount",
                    "label": "Commission Fixed Amount",
                    "fieldtype": "Currency",
                    # Insert between Commission % and Commission Cap
                    "insert_after": "custom_commission_percentage",
                    "module": "POS Posting",
                    "default": "0",
                    "description": (
                        "Fixed fee charged per transaction in addition to the percentage "
                        "commission. Used for providers like Tabby that charge a flat fee "
                        "per transaction. "
                        "Total commission = (Amount × Commission %) + Fixed Amount per transaction."
                    ),
                },
            ],
            # ── CHANGE 2 ──────────────────────────────────────────────────────
            # POS Payment Method is the child DocType of the POS Profile
            # (stored in the `payments` child table field)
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
                        "If set, this account is used instead of the default account "
                        "configured in the Mode of Payment doctype. "
                        "Allows different cash/bank accounts per store when the same "
                        "Mode of Payment is used across multiple POS Profiles."
                    ),
                },
            ],
        },
        ignore_validate=True,
    )
    frappe.db.commit()
    # Note: the `commission_fixed_amount` column on tabPOS Sales Posting Payment Summary
    # is created by the DocType JSON sync that runs AFTER patches in bench migrate.
    # Do NOT run any UPDATE on that table here — the column does not exist yet at
    # patch execution time. The column default (0) handles existing rows automatically.

    frappe.msgprint(
        "Patch v1_1: commission_fixed_amount added to Mode of Payment; "
        "custom_account added to POS Payment Method.",
        alert=True,
    )