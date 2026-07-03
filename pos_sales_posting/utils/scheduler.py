"""
scheduler.py
Periodic maintenance tasks for POS Sales Posting.
"""

import frappe
from frappe.utils import add_to_date, now_datetime


def cleanup_stale_jobs():
    """
    Reset 'Running' entries that have been stuck for more than 2 hours.
    This handles cases where the RQ worker crashed mid-job.
    """
    two_hours_ago = add_to_date(now_datetime(), hours=-2)

    # Stale POS Sales Posting Entry — Running or Queue with no worker progress
    stale_entries = frappe.get_all(
        "POS Sales Posting Entry",
        filters={"status": ["in", ["Running", "Queue"]], "modified": ["<", two_hours_ago]},
        pluck="name",
    )
    for name in stale_entries:
        frappe.db.set_value(
            "POS Sales Posting Entry",
            name,
            {
                "status": "Failed",
                "error_message": (
                    "Posting job timed out or background worker did not run. "
                    "Ensure bench long worker is active, then click Retry Post."
                ),
            },
        )

    # Stale Process POS Sales Posting stores
    stale_processes = frappe.get_all(
        "Process POS Sales Posting",
        filters={"status": "Running", "modified": ["<", two_hours_ago]},
        pluck="name",
    )
    for pname in stale_processes:
        pdoc = frappe.get_doc("Process POS Sales Posting", pname)
        changed = False
        for row in pdoc.stores:
            if row.status == "Running":
                row.status = "Failed"
                row.remarks = "Job timed out (auto-reset by scheduler)."
                changed = True
        if changed:
            pdoc.status = "Partially Completed"
            pdoc.save(ignore_permissions=True)

    if stale_entries or stale_processes:
        frappe.db.commit()
