import frappe
from frappe import _


@frappe.whitelist()
def start_auto_posting(schedule_name: str):
    """Start a POS Auto Posting Schedule."""
    doc = frappe.get_doc("POS Auto Posting Schedule", schedule_name)
    doc.start()
    return {"status": "Queued", "name": schedule_name}


@frappe.whitelist()
def cancel_auto_posting(schedule_name: str):
    """
    Mark the schedule as Cancelled.
    The running RQ job will not be forcibly killed (RQ doesn't support that),
    but it checks the DB status on each iteration and will stop gracefully.
    """
    frappe.db.set_value(
        "POS Auto Posting Schedule",
        schedule_name,
        "status",
        "Cancelled",
        update_modified=False,
    )
    frappe.db.commit()
    frappe.msgprint(_("Schedule marked as Cancelled. The background job will stop after the current date finishes."), alert=True)
    return {"status": "Cancelled", "name": schedule_name}


@frappe.whitelist()
def get_auto_posting_status(schedule_name: str):
    """Return lightweight status for polling."""
    doc = frappe.get_doc("POS Auto Posting Schedule", schedule_name)
    return {
        "status": doc.status,
        "current_date": str(doc.current_date) if doc.current_date else None,
        "total_dates": doc.total_dates,
        "dates_completed": doc.dates_completed,
        "dates_failed": doc.dates_failed,
        "log": (doc.log or "")[-3000:],   # last 3000 chars for the UI
    }