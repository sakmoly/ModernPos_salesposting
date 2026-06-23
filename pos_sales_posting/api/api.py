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
def start_post(entry_name: str):
    doc = frappe.get_doc("POS Sales Posting Entry", entry_name)
    doc.start_post()
    return {"status": "queued", "name": entry_name}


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
    return frappe.get_all(
        "Warehouse",
        filters={"custom_include_in_pos_sales_posting": 1, "disabled": 0},
        fields=["name", "warehouse_name"],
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
    # Check for existing consolidated invoices
    entry = frappe.get_doc("POS Sales Posting Entry", entry_name)
    existing = frappe.db.get_value(
        "Sales Invoice",
        {
            "is_consolidated": 1,
            "pos_profile": entry.pos_profile,
            "posting_date": entry.business_date,
            "docstatus": 1,
            "is_return": 0,
        },
        "name",
    )
    if existing:
        frappe.throw(
            f"Cannot re-post. Consolidated Sales Invoice {existing} already exists "
            f"for {entry.store} on {entry.business_date}. Cancel it first."
        )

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
    return {"status": "Draft", "name": entry_name}
