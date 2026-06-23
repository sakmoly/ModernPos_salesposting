"""
patches/v1_2/add_pos_auto_posting_schedule.py
----------------------------------------------
Registers the POS Auto Posting Schedule DocType so it appears in the
ERPNext workspace and sidebar after migrate.

The DocType JSON + controller files must already be present in the app
(pos_sales_posting/doctype/pos_auto_posting_schedule/) for this patch to work.
"""

import frappe


def execute():
    # Frappe picks up the DocType JSON automatically during migrate schema sync.
    # This patch just ensures the module record is correct and optionally
    # adds the DocType to the POS Posting workspace shortcut list.

    # Reload the module so the new DocType is visible
    frappe.reload_doc("pos_posting", "doctype", "pos_auto_posting_schedule",
                      force=True)
    frappe.db.commit()

    # Add to Workspace if the POS Posting workspace exists
    _add_to_workspace()

    frappe.db.commit()
    print("Patch v1_2: POS Auto Posting Schedule DocType registered.")


def _add_to_workspace():
    workspace_name = "POS Posting"
    if not frappe.db.exists("Workspace", workspace_name):
        return

    ws = frappe.get_doc("Workspace", workspace_name)

    # Check if shortcut already exists
    existing = [s for s in ws.shortcuts if s.label == "POS Auto Posting Schedule"]
    if existing:
        return

    ws.append("shortcuts", {
        "label": "POS Auto Posting Schedule",
        "type": "DocType",
        "doc_view": "List",
        "link_to": "POS Auto Posting Schedule",
        "color": "#4CAF50",
        "icon": "calendar",
    })
    ws.save(ignore_permissions=True)