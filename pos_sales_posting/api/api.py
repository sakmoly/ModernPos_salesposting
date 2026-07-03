import frappe
from frappe import _


@frappe.whitelist()
def start_process(process_name: str):
    doc = frappe.get_doc("Process POS Sales Posting", process_name)
    doc.start_process()
    return {"status": "started", "name": process_name}


@frappe.whitelist()
def resume_process(process_name: str):
    doc = frappe.get_doc("Process POS Sales Posting", process_name)
    doc.resume_process()
    return {"status": "resumed", "name": process_name}


@frappe.whitelist()
def reset_process(process_name: str):
    doc = frappe.get_doc("Process POS Sales Posting", process_name)
    doc.reset_process()
    return {"status": "reset", "name": process_name}


@frappe.whitelist()
def close_process(process_name: str):
    doc = frappe.get_doc("Process POS Sales Posting", process_name)
    doc.close_process()
    return {"status": doc.status, "name": process_name}


@frappe.whitelist()
def get_posting_readiness(entry_name: str):
	entry = frappe.get_doc("POS Sales Posting Entry", entry_name)
	from pos_sales_posting.utils.posting_engine import get_posting_readiness as _readiness

	return _readiness(entry)


@frappe.whitelist()
def start_post(entry_name: str):
    doc = frappe.get_doc("POS Sales Posting Entry", entry_name)
    doc.start_post()
    doc.reload()
    return {"status": doc.status, "name": entry_name}


@frappe.whitelist()
def get_process_status(process_name: str):
    doc = frappe.get_doc("Process POS Sales Posting", process_name)
    stores = []
    for row in doc.stores:
        stores.append({
            "store": row.store,
            "status": row.status,
            "total_opening_entries": row.total_opening_entries,
            "total_processed": row.total_processed,
            "total_pending": row.total_pending,
            "pos_sales_posting_entry": row.pos_sales_posting_entry,
            "remarks": row.remarks,
        })
    return {"status": doc.status, "stores": stores}


@frappe.whitelist()
def get_warehouses_for_pos():
    from pos_sales_posting.utils.warehouse import get_warehouses_for_posting

    names = get_warehouses_for_posting(auto_enable_from_modern_pos=False)
    if not names:
        return []
    return frappe.get_all(
        "Warehouse",
        filters={"name": ["in", names]},
        fields=["name", "warehouse_name"],
        order_by="name asc",
    )


@frappe.whitelist()
def cancel_posting(entry_name: str):
    """Cancel a POS Sales Posting Entry and all its created documents."""
    doc = frappe.get_doc("POS Sales Posting Entry", entry_name)
    doc.cancel_posting()
    return {"status": "Cancelled", "name": entry_name}


@frappe.whitelist()
def amend_posting(entry_name: str):
    """Reset a Cancelled POS Sales Posting Entry to Draft for re-posting."""
    entry = frappe.get_doc("POS Sales Posting Entry", entry_name)
    if entry.status != "Cancelled":
        frappe.throw(_("Only Cancelled entries can be reset for re-posting."))

    posted_entry = frappe.db.get_value(
        "POS Sales Posting Entry",
        {
            "store": entry.store,
            "business_date": entry.business_date,
            "status": "Posted",
            "name": ["!=", entry.name],
        },
        "name",
    )
    if posted_entry:
        frappe.throw(
            _("Cannot re-post. POS Sales Posting Entry {0} is already Posted for {1} on {2}. "
              "Cancel that entry first.").format(
                posted_entry, entry.store, entry.business_date
            )
        )

    from pos_sales_posting.utils.posting_engine import (
        cancel_orphan_consolidated_invoices_for_entry,
        reset_pos_invoices_for_entry,
    )

    cancelled = cancel_orphan_consolidated_invoices_for_entry(entry)
    reset_pos_invoices_for_entry(entry)

    frappe.db.sql("""UPDATE `tabPOS Sales Posting Entry`
        SET status='Draft', error_message='',
            consolidated_sales_invoice=NULL,
            consolidated_return_invoice=NULL,
            deposit_journal_entry=NULL,
            cash_movement_journal_entry=NULL,
            commission_journal_entry=NULL,
            pos_closing_entry=NULL
        WHERE name=%s""", entry_name)
    frappe.db.commit()

    if cancelled:
        frappe.msgprint(
            _("Cancelled leftover consolidated invoice(s): {0}").format(", ".join(cancelled)),
            alert=True,
        )

    return {"status": "Draft", "name": entry_name, "cancelled_invoices": cancelled}
