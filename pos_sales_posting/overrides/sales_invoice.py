import frappe
from frappe import _


def before_cancel(doc, method):
    """Block direct cancellation of consolidated invoices created by POS Sales Posting Entry.
    Allow cancellation only when triggered internally by PSPE cancel_posting."""

    # Skip check if cancellation is triggered internally by our cancel process
    if doc.flags.get("ignore_pos_posting_check"):
        return

    if not doc.is_consolidated:
        return

    # Check if linked to a Posted POS Sales Posting Entry
    pspe = frappe.db.get_value(
        "POS Sales Posting Entry",
        {"consolidated_sales_invoice": doc.name, "status": "Posted"},
        "name",
    ) or frappe.db.get_value(
        "POS Sales Posting Entry",
        {"consolidated_return_invoice": doc.name, "status": "Posted"},
        "name",
    )

    if pspe:
        frappe.throw(
            _("Cannot cancel {0}. It was created by POS Sales Posting Entry {1}. "
              "Please use the 'Cancel Posting' button on the entry instead.").format(
                doc.name,
                frappe.utils.get_link_to_form("POS Sales Posting Entry", pspe),
            )
        )
