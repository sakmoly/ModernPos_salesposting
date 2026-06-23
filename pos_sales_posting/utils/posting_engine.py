"""
Posting Engine
==============
Background workers for POS Sales Posting.

Design:
- NO POS Closing Entry created (AnimoRetail manages POS sessions)
- Creates consolidated Sales Invoice + Return Invoice directly
- Items aggregated from POS Invoices by (item_code, rate) - preserves discount variations
- Updates POS Invoice status to "Consolidated" with reference to consolidated invoice
- Updates POS Opening Entry status to "Closed"
- Creates Journal Entries for Deposit, Cash Movements, Bank Commission

Changes:
- CHANGE 1: Commission now supports a fixed amount per transaction in addition to percentage.
  Total commission per swipe = (swipe_amount × percentage%) + fixed_amount_per_transaction.
  Cap (if set) is applied to the combined percentage+fixed total.
- CHANGE 2: Account for each payment mode is resolved with store-specific override:
  1. custom_account on the POS Payment Method row (POS Profile > payments child table)
  2. Fallback: default_account from Mode of Payment Account (company-level)
"""

import frappe
from frappe.utils import flt, cstr, cint, getdate


def process_store(process_name: str, store: str, business_date: str):
    """Entry-point called by RQ worker."""
    try:
        _update_store_status(process_name, store, status="Running")

        # Deduplication: check for existing PSPE for this store/process
        existing = frappe.get_all(
            "POS Sales Posting Entry",
            filters={
                "process_pos_sales_posting": process_name,
                "store": store,
            },
            fields=["name", "status"],
            order_by="creation desc",
            limit=1,
        )

        if existing:
            status = existing[0].status
            name = existing[0].name

            if status in ("Posted",):
                # Already posted - skip
                _update_store_status(process_name, store,
                    status="Completed",
                    remarks="Already posted.",
                    pos_sales_posting_entry=name)
                frappe.db.commit()
                return

            if status in ("Queue", "Running"):
                # Already in progress - skip
                _update_store_status(process_name, store,
                    status="Running",
                    remarks="Already running.")
                frappe.db.commit()
                return

            if status in ("Draft", "Failed"):
                # Delete and recreate fresh
                frappe.db.sql("""DELETE FROM `tabPOS Sales Posting Payment Summary`
                    WHERE parent=%s""", name)
                frappe.db.sql("""DELETE FROM `tabPOS Sales Posting Opening Entry`
                    WHERE parent=%s""", name)
                frappe.db.sql("""DELETE FROM `tabPOS Sales Posting Entry`
                    WHERE name=%s""", name)
                frappe.db.commit()
                # Cancelled → fall through to create new record

        pos_profiles = frappe.get_all(
            "POS Profile",
            filters={"warehouse": store},
            fields=[
                "name", "warehouse", "company", "customer",
                "taxes_and_charges", "income_account",
                "custom_deposit_bank_account",
                "custom_shortage_excess_account",
                "custom_cash_movement_account",
                "custom_vat_account",
            ],
        )

        if not pos_profiles:
            _update_store_status(process_name, store,
                status="Failed",
                remarks=f"No POS Profile found with warehouse = {store}")
            return

        pos_profile_name = pos_profiles[0].name
        pos_profile = pos_profiles[0]

        opening_entries = frappe.get_all(
            "POS Opening Entry",
            filters={
                "pos_profile": ["in", [p.name for p in pos_profiles]],
                "posting_date": getdate(business_date),
                "docstatus": 1,
            },
            fields=[
                "name", "pos_profile", "status",
                "custom_ready_to_close",
                "custom_opening_amount", "custom_closing_amount",
                "custom_deposit", "custom_cash_in", "custom_cash_drop",
            ],
        )

        total_entries = len(opening_entries)
        total_ready = len([e for e in opening_entries if e.get("custom_ready_to_close")])

        if total_entries == 0:
            _update_store_status(process_name, store,
                status="Pending",
                total_opening_entries=0,
                total_pending=0,
                remarks="No POS Opening Entries found for this date.")
            return

        if total_entries != total_ready:
            _update_store_status(process_name, store,
                status="Pending",
                total_opening_entries=total_entries,
                total_pending=total_entries - total_ready,
                remarks=f"{total_entries - total_ready} cashier(s) not marked Ready to Close.")
            return

        sales_data = _aggregate_sales(pos_profiles, business_date)
        cash_data = _aggregate_cash(opening_entries)
        payment_rows = _aggregate_payments(opening_entries, pos_profile_name, pos_profile, business_date)

        entry = frappe.new_doc("POS Sales Posting Entry")
        entry.naming_series = "PSPE-.YYYY.-"
        entry.update({
            "process_pos_sales_posting": process_name,
            "business_date": business_date,
            "store": store,
            "pos_profile": pos_profile_name,
            "default_customer": pos_profile.get("customer"),
            "status": "Draft",
            "total_sales": sales_data["total_sales"],
            "total_returns": sales_data["total_returns"],
            "total_net_sales": flt(sales_data["total_sales"]) - flt(sales_data["total_returns"]),
            "total_vat": sales_data["total_vat"],
            "total_return_vat": sales_data["total_return_vat"],
            "total_net_vat": flt(sales_data["total_vat"]) - flt(sales_data["total_return_vat"]),
            "count_sales_invoices": sales_data["count_sales"],
            "count_return_invoices": sales_data["count_returns"],
            "opening_amount": cash_data["opening_amount"],
            "closing_amount": cash_data["closing_amount"],
            "deposit": cash_data["deposit"],
            "cash_in": cash_data["cash_in"],
            "cash_out": cash_data["cash_out"],
        })

        for row in payment_rows:
            entry.append("payment_summary", row)

        for oe in opening_entries:
            oe_doc = frappe.get_doc("POS Opening Entry", oe.name)
            entry.append("opening_entries", {
                "pos_opening_entry": oe.name,
                "pos_profile": oe.pos_profile,
                "cashier": oe_doc.user,
                "status": oe_doc.status,
                "opening_amount": flt(oe.get("custom_opening_amount")),
                "closing_amount": flt(oe.get("custom_closing_amount")),
                "ready_to_close": oe.get("custom_ready_to_close"),
            })

        entry.insert(ignore_permissions=True)

        _update_store_status(process_name, store,
            status="Completed",
            total_opening_entries=total_entries,
            total_processed=total_ready,
            total_pending=0,
            pos_sales_posting_entry=entry.name,
            remarks="")
        frappe.db.commit()

    except Exception as exc:
        frappe.db.rollback()
        frappe.log_error(frappe.get_traceback(), f"POS Sales Posting | {store}")
        _update_store_status(process_name, store,
            status="Failed",
            remarks=cstr(exc)[:500])
        frappe.db.commit()


def post_entry(entry_name: str):
    """
    Post a POS Sales Posting Entry:
    1. Create consolidated Sales Invoice using default customer
    2. Create consolidated Return Invoice using default customer
    3. Update POS Invoice status to Consolidated
    4. Update POS Opening Entry status to Closed
    5. Create Journal Entries
    No POS Closing Entry created - AnimoRetail manages POS sessions.
    """
    try:
        frappe.db.sql("""UPDATE `tabPOS Sales Posting Entry`
            SET status='Running' WHERE name=%s""", entry_name)
        frappe.db.commit()

        entry = frappe.get_doc("POS Sales Posting Entry", entry_name)
        pos_profile = frappe.get_doc("POS Profile", entry.pos_profile)
        default_customer = pos_profile.customer

        pos_profiles = frappe.get_all(
            "POS Profile",
            filters={"warehouse": entry.store},
            fields=["name"],
        )

        sales_inv = _create_consolidated_invoice(
            entry, pos_profile, pos_profiles, default_customer, is_return=False)
        return_inv = _create_consolidated_invoice(
            entry, pos_profile, pos_profiles, default_customer, is_return=True)

        _update_pos_invoice_status(pos_profiles, entry.business_date, sales_inv, return_inv)
        _close_pos_opening_entries(entry)

        deposit_je = _create_deposit_journal_entry(entry, pos_profile)
        cash_je = _create_cash_movement_journal_entry(entry, pos_profile)
        commission_je = _create_commission_journal_entry(entry, pos_profile)

        frappe.db.sql("""UPDATE `tabPOS Sales Posting Entry`
            SET status='Posted',
                error_message='',
                consolidated_sales_invoice=%s,
                consolidated_return_invoice=%s,
                deposit_journal_entry=%s,
                cash_movement_journal_entry=%s,
                commission_journal_entry=%s
            WHERE name=%s""", (
                sales_inv,
                return_inv,
                deposit_je.name if deposit_je else None,
                cash_je.name if cash_je else None,
                commission_je.name if commission_je else None,
                entry_name,
            ))
        frappe.db.commit()

    except Exception as exc:
        frappe.db.rollback()
        frappe.log_error(frappe.get_traceback(), f"POS Post Entry | {entry_name}")
        frappe.db.sql("""UPDATE `tabPOS Sales Posting Entry`
            SET status='Failed', error_message=%s
            WHERE name=%s""", (cstr(exc)[:1000], entry_name))
        frappe.db.commit()


def _aggregate_sales(pos_profiles, business_date):
    profile_names = [p.name for p in pos_profiles]
    placeholders = ", ".join(["%s"] * len(profile_names))

    def _q(is_return):
        return frappe.db.sql(f"""
            SELECT COUNT(name) AS cnt,
                COALESCE(SUM(base_net_total), 0) AS net_total,
                COALESCE(SUM(base_total_taxes_and_charges), 0) AS taxes
            FROM `tabPOS Invoice`
            WHERE pos_profile IN ({placeholders})
                AND posting_date = %s
                AND is_return = %s
                AND docstatus = 1
        """, tuple(profile_names) + (business_date, is_return), as_dict=True)[0]

    s, r = _q(0), _q(1)
    return {
        "total_sales": flt(s.net_total),
        "total_vat": flt(s.taxes),
        "count_sales": s.cnt,
        "total_returns": abs(flt(r.net_total)),
        "total_return_vat": abs(flt(r.taxes)),
        "count_returns": r.cnt,
    }


def _aggregate_cash(opening_entries):
    keys = ["custom_opening_amount", "custom_closing_amount",
            "custom_deposit", "custom_cash_in", "custom_cash_drop"]
    result = {k: 0.0 for k in keys}
    for e in opening_entries:
        for k in keys:
            result[k] += flt(e.get(k))
    return {
        "opening_amount": result["custom_opening_amount"],
        "closing_amount": result["custom_closing_amount"],
        "deposit": result["custom_deposit"],
        "cash_in": result["custom_cash_in"],
        "cash_out": result["custom_cash_drop"],
    }


def _resolve_payment_account(payment_row, mop_name, company):
    """
    CHANGE 2: Resolve the GL account for a payment mode with store-specific override.

    Priority:
      1. custom_account on the POS Payment Method child row (store-level override)
      2. default_account from Mode of Payment Account for the company (global fallback)

    Args:
        payment_row: a row from pos_profile_doc.payments (POS Payment Method child)
        mop_name:    Mode of Payment name string
        company:     company name string

    Returns:
        account name string or None
    """
    # 1. Store-specific override on the POS Profile payments child row
    store_account = payment_row.get("custom_account")
    if store_account:
        return store_account

    # 2. Fallback: company-level default from Mode of Payment Account child table
    return frappe.db.get_value(
        "Mode of Payment Account",
        {"parent": mop_name, "company": company},
        "default_account",
    )


def _aggregate_payments(opening_entries, pos_profile_name, pos_profile, business_date):
    pos_profile_doc = frappe.get_doc("POS Profile", pos_profile_name)
    rows = []
    for payment in pos_profile_doc.get("payments", []):
        mop_name = payment.mode_of_payment
        try:
            mop_doc = frappe.get_cached_doc("Mode of Payment", mop_name)
        except Exception:
            continue

        # CHANGE 2: resolve account with store-specific override first
        account = _resolve_payment_account(payment, mop_name, pos_profile_doc.company)

        result = frappe.db.sql("""
            SELECT COALESCE(SUM(pay.amount), 0) AS total
            FROM `tabPOS Invoice` inv
            INNER JOIN `tabSales Invoice Payment` pay ON pay.parent = inv.name
            WHERE inv.pos_profile = %s
                AND inv.posting_date = %s
                AND inv.docstatus = 1
                AND pay.mode_of_payment = %s
        """, (pos_profile_doc.name, business_date, mop_name), as_dict=True)
        expected = flt(result[0].total) if result else 0.0

        rows.append({
            "mode_of_payment": mop_name,
            "payment_type": mop_doc.type or "General",
            "expected_amount": expected,
            "actual_amount": expected,
            "difference": 0.0,
            # CHANGE 1: carry fixed amount from Mode of Payment into the summary row
            "bank_commission_percentage": flt(mop_doc.get("custom_commission_percentage")),
            "commission_fixed_amount": flt(mop_doc.get("custom_commission_fixed_amount")),
            "commission_cap": flt(mop_doc.get("custom_commission_cap") or 0),
            "apply_commission_vat": cint(mop_doc.get("custom_commission_vat") or 0),
            "commission_amount": 0.0,
            "account": account,
            "commission_account": mop_doc.get("custom_commission_account"),
        })
    return rows


def _get_pos_invoice_items(pos_profiles, business_date, is_return):
    """Aggregate POS Invoice items by (item_code, rate)."""
    profile_names = [p.name for p in pos_profiles]
    placeholders = ", ".join(["%s"] * len(profile_names))
    return frappe.db.sql(f"""
        SELECT
            sii.item_code, sii.item_name, sii.rate, sii.uom,
            sii.income_account, sii.cost_center, sii.warehouse,
            SUM(sii.qty) AS total_qty,
            SUM(sii.amount) AS total_amount
        FROM `tabPOS Invoice Item` sii
        INNER JOIN `tabPOS Invoice` si ON si.name = sii.parent
        WHERE si.pos_profile IN ({placeholders})
            AND si.posting_date = %s
            AND si.is_return = %s
            AND si.docstatus = 1
        GROUP BY sii.item_code, sii.rate
        ORDER BY sii.item_code, sii.rate
    """, tuple(profile_names) + (business_date, is_return), as_dict=True)


def _create_consolidated_invoice(entry, pos_profile, pos_profiles,
                                   default_customer, is_return):
    """
    Create consolidated Sales Invoice exactly as ERPNext POS Invoice Merge Log does:
    - Copy items from POS invoices using net_rate/net_amount
    - Aggregate taxes as Actual amounts
    - Aggregate payments from POS invoices
    - Set is_pos=1, taxes_and_charges=None, ignore_pricing_rule=1
    """
    from erpnext.controllers.taxes_and_totals import get_itemised_tax_breakup_data

    profile_names = [p.name for p in pos_profiles]
    placeholders = ", ".join(["%s"] * len(profile_names))
    return_filter = 1 if is_return else 0

    # Get all POS invoices for this store/date
    pos_invoices = frappe.get_all(
        "POS Invoice",
        filters={
            "pos_profile": ["in", profile_names],
            "posting_date": entry.business_date,
            "is_return": return_filter,
            "docstatus": 1,
        },
        pluck="name",
    )

    if not pos_invoices:
        return None

    company = pos_profile.company

    inv = frappe.new_doc("Sales Invoice")
    inv.customer = default_customer
    inv.is_pos = 1
    inv.is_consolidated = 1
    inv.is_return = 1 if is_return else 0
    inv.pos_profile = pos_profile.name
    inv.company = company
    inv.posting_date = entry.business_date
    inv.posting_time = "23:59:59"
    inv.set_posting_time = 1
    inv.taxes_and_charges = None
    inv.ignore_pricing_rule = 1
    inv.update_stock = 1
    inv.additional_discount_percentage = 0
    inv.discount_amount = 0.0
    inv.disable_rounded_total = frappe.db.get_value(
        "POS Profile", pos_profile.name, "disable_rounded_total") or 0

    if pos_profile.get("custom_shortage_excess_account"):
        inv.write_off_account = pos_profile.custom_shortage_excess_account

    # Aggregate items, taxes, payments from POS invoices
    items = []
    taxes = {}
    payments = {}

    for inv_name in pos_invoices:
        pos_inv = frappe.get_doc("POS Invoice", inv_name)

        # Items — use net_rate/net_amount exactly like ERPNext merge
        for item in pos_inv.items:
            inv.append("items", {
                "item_code": item.item_code,
                "item_name": item.item_name,
                "description": item.description,
                "qty": flt(item.qty),
                "uom": item.uom,
                "stock_uom": item.stock_uom,
                "conversion_factor": flt(item.conversion_factor) or 1.0,
                "rate": flt(item.net_rate),
                "amount": flt(item.net_amount),
                "base_rate": flt(item.base_net_rate),
                "base_amount": flt(item.base_net_amount),
                "net_rate": flt(item.net_rate),
                "net_amount": flt(item.net_amount),
                "base_net_rate": flt(item.base_net_rate),
                "base_net_amount": flt(item.base_net_amount),
                "income_account": item.income_account,
                "expense_account": item.expense_account or frappe.db.get_value(
                    "Item Default",
                    {"parent": item.item_code, "company": company},
                    "expense_account"
                ) or frappe.db.get_value("Company", company, "default_expense_account"),
                "cost_center": item.cost_center,
                "warehouse": item.warehouse,
                "price_list_rate": 0,
                "pos_invoice": pos_inv.name,
            })

        # Taxes — aggregate by account_head, use Actual charge_type
        for tax in pos_inv.taxes:
            key = tax.account_head
            if key in taxes:
                taxes[key]["tax_amount"] += flt(tax.tax_amount_after_discount_amount)
                taxes[key]["base_tax_amount"] += flt(tax.base_tax_amount_after_discount_amount)
            else:
                taxes[key] = {
                    "charge_type": "Actual",
                    "account_head": tax.account_head,
                    "description": tax.description,
                    "cost_center": tax.cost_center,
                    "tax_amount": flt(tax.tax_amount_after_discount_amount),
                    "base_tax_amount": flt(tax.base_tax_amount_after_discount_amount),
                    "included_in_print_rate": 0,
                }

        # Payments — aggregate by mode_of_payment
        for pay in pos_inv.payments:
            key = (pay.mode_of_payment, pay.account)
            if key in payments:
                payments[key]["amount"] += flt(pay.amount)
                payments[key]["base_amount"] += flt(pay.base_amount)
            else:
                payments[key] = {
                    "mode_of_payment": pay.mode_of_payment,
                    "account": pay.account,
                    "type": pay.type,
                    "amount": flt(pay.amount),
                    "base_amount": flt(pay.base_amount),
                }

    # Set taxes
    for tax_data in taxes.values():
        inv.append("taxes", tax_data)

    # Set payments
    for pay_data in payments.values():
        inv.append("payments", pay_data)

    inv.save(ignore_permissions=True)
    inv.submit()
    return inv.name


def _update_pos_invoice_status(pos_profiles, business_date, sales_inv, return_inv):
    """Update POS Invoice status to Consolidated with consolidated invoice reference."""
    profile_names = [p.name for p in pos_profiles]
    placeholders = ", ".join(["%s"] * len(profile_names))

    if sales_inv:
        frappe.db.sql(f"""
            UPDATE `tabPOS Invoice`
            SET status = 'Consolidated', consolidated_invoice = %s
            WHERE pos_profile IN ({placeholders})
                AND posting_date = %s
                AND is_return = 0
                AND docstatus = 1
        """, tuple([sales_inv] + profile_names + [business_date]))

    if return_inv:
        frappe.db.sql(f"""
            UPDATE `tabPOS Invoice`
            SET status = 'Consolidated', consolidated_invoice = %s
            WHERE pos_profile IN ({placeholders})
                AND posting_date = %s
                AND is_return = 1
                AND docstatus = 1
        """, tuple([return_inv] + profile_names + [business_date]))

    frappe.db.commit()


def _close_pos_opening_entries(entry):
    """Update POS Opening Entry status to Closed and update child table."""
    for row in entry.opening_entries:
        frappe.db.set_value(
            "POS Opening Entry", row.pos_opening_entry, "status", "Closed")
        # Update status in child table too
        frappe.db.set_value(
            "POS Sales Posting Opening Entry", row.name, "status", "Closed")
    frappe.db.commit()


def _create_deposit_journal_entry(entry, pos_profile):
    deposit_amount = flt(entry.deposit)
    if not deposit_amount:
        return None
    deposit_bank = pos_profile.get("custom_deposit_bank_account")
    cash_account = frappe.db.get_value(
        "Mode of Payment Account",
        {"parent": "Cash", "company": pos_profile.company},
        "default_account")
    if not deposit_bank or not cash_account:
        return None
    je = frappe.new_doc("Journal Entry")
    je.voucher_type = "Journal Entry"
    je.posting_date = entry.business_date
    je.company = pos_profile.company
    je.remark = f"POS Deposit | {entry.store} | {entry.business_date}"
    je.append("accounts", {"account": deposit_bank,
                            "debit_in_account_currency": deposit_amount})
    je.append("accounts", {"account": cash_account,
                            "credit_in_account_currency": deposit_amount})
    je.insert(ignore_permissions=True)
    je.submit()
    return je


def _create_cash_movement_journal_entry(entry, pos_profile):
    cash_in, cash_out = flt(entry.cash_in), flt(entry.cash_out)
    if not cash_in and not cash_out:
        return None
    cash_account = frappe.db.get_value(
        "Mode of Payment Account",
        {"parent": "Cash", "company": pos_profile.company},
        "default_account")
    temp_account = pos_profile.get("custom_cash_movement_account") or cash_account
    je = frappe.new_doc("Journal Entry")
    je.voucher_type = "Journal Entry"
    je.posting_date = entry.business_date
    je.company = pos_profile.company
    je.remark = f"POS Cash Movement | {entry.store} | {entry.business_date}"
    if cash_in:
        je.append("accounts", {"account": cash_account,
                                "debit_in_account_currency": cash_in})
        je.append("accounts", {"account": temp_account,
                                "credit_in_account_currency": cash_in})
    if cash_out:
        je.append("accounts", {"account": temp_account,
                                "debit_in_account_currency": cash_out})
        je.append("accounts", {"account": cash_account,
                                "credit_in_account_currency": cash_out})
    je.insert(ignore_permissions=True)
    je.submit()
    return je


def _calculate_commission_per_transaction(amount, percentage, fixed_amount, cap):
    """
    CHANGE 1: Calculate bank commission for a SINGLE transaction (per swipe).

    Formula:
        raw_commission = (|amount| × percentage / 100) + fixed_amount
        commission     = min(raw_commission, cap)   [if cap > 0]

    Args:
        amount:       transaction amount (absolute value used internally)
        percentage:   commission percentage (e.g. 1.5 for 1.5%)
        fixed_amount: flat fee per transaction (e.g. 1.0 SAR for Tabby)
        cap:          maximum commission per transaction (0 = no cap)

    Examples:
        Tabby: 5% + SAR 1.00 fixed, cap 0
          SAR 100 swipe → (100 × 5%) + 1.00 = SAR 6.00

        Mada: 0.75% + SAR 0 fixed, cap SAR 40
          SAR 8000 swipe → min((8000 × 0.75%), 40) = min(60, 40) = SAR 40.00
          SAR 200 swipe  → min((200 × 0.75%), 40)  = min(1.50, 40) = SAR 1.50
    """
    if not amount:
        return 0.0
    pct_commission = flt(abs(amount)) * flt(percentage) / 100 if percentage else 0.0
    raw_commission = pct_commission + flt(fixed_amount)
    if flt(cap) > 0:
        raw_commission = min(raw_commission, flt(cap))
    return flt(raw_commission, 2)


def _get_commission_for_mode(pos_profiles, business_date, mop_name,
                              percentage, fixed_amount, cap):
    """
    CHANGE 1: Calculate total commission per SWIPE (per payment row in each POS Invoice).

    One invoice can have multiple payment rows (customer pays with 2 cards).
    Each payment row = one card swipe = one terminal transaction.
    Cap applies PER SWIPE independently.
    Fixed amount applies PER SWIPE independently.

    Example: Tabby 5% + SAR 1.00 fixed, no cap
    Invoice 1 payments:
      - Tabby swipe 1: SAR 100 → (100 × 5%) + 1.00 = SAR 6.00
      - Tabby swipe 2: SAR  50 → ( 50 × 5%) + 1.00 = SAR 3.50
    Invoice 2 payments:
      - Tabby swipe 1: SAR 200 → (200 × 5%) + 1.00 = SAR 11.00
    Total commission = SAR 20.50

    Example: Mada 0.75% + SAR 0 fixed, cap SAR 40/swipe
    Invoice 1 payments:
      - Mada swipe 1: SAR 5000 → min((5000 × 0.75%), 40) = SAR 40.00
      - Mada swipe 2: SAR  200 → min(( 200 × 0.75%), 40) = SAR  1.50
    Total commission = SAR 41.50
    """
    profile_names = [p if isinstance(p, str) else p.name for p in pos_profiles]
    placeholders = ", ".join(["%s"] * len(profile_names))

    # Get each individual payment ROW = each card swipe
    # One invoice may have multiple rows for same MOP (multiple swipes)
    swipes = frappe.db.sql(f"""
        SELECT
            pay.name AS pay_name,
            pay.amount,
            inv.name AS invoice,
            inv.is_return
        FROM `tabPOS Invoice` inv
        INNER JOIN `tabSales Invoice Payment` pay ON pay.parent = inv.name
        WHERE inv.pos_profile IN ({placeholders})
            AND inv.posting_date = %s
            AND inv.docstatus = 1
            AND pay.mode_of_payment = %s
            AND pay.amount > 0
    """, tuple(profile_names) + (business_date, mop_name), as_dict=True)

    total_commission = 0.0
    for swipe in swipes:
        amt = flt(swipe.amount)
        # Returns have negative amounts - use abs for commission calc
        commission = _calculate_commission_per_transaction(
            abs(amt), percentage, fixed_amount, cap
        )
        # Returns reduce commission (bank refunds commission on returns)
        if swipe.is_return:
            total_commission -= commission
        else:
            total_commission += commission

    return flt(max(total_commission, 0), 2)


def _create_commission_journal_entry(entry, pos_profile):
    """
    Create Journal Entry for bank commissions.

    CHANGE 1: Commission per transaction now includes fixed amount:
      commission_per_swipe = (amount × percentage%) + fixed_amount_per_transaction
      cap (if set) applied to the combined total per swipe

    Optional 15% VAT on total commission if apply_commission_vat is checked.
    """
    company = pos_profile.company

    pos_profiles = frappe.get_all(
        "POS Profile",
        filters={"warehouse": entry.store},
        pluck="name",
    )

    # Get VAT account
    vat_account = pos_profile.get("custom_vat_account")
    if not vat_account and pos_profile.get("taxes_and_charges"):
        vat_account = frappe.db.get_value(
            "Sales Taxes and Charges",
            {"parent": pos_profile.taxes_and_charges, "idx": 1},
            "account_head"
        )

    has_entries = False
    je = frappe.new_doc("Journal Entry")
    je.voucher_type = "Journal Entry"
    je.posting_date = entry.business_date
    je.company = company
    je.remark = f"POS Bank Commission | {entry.store} | {entry.business_date}"

    for row in entry.payment_summary:
        if not row.commission_account:
            continue

        percentage = flt(row.bank_commission_percentage)
        # CHANGE 1: read fixed amount from the summary row
        fixed_amount = flt(row.get("commission_fixed_amount") or 0)

        # Skip if neither percentage nor fixed amount is configured
        if not percentage and not fixed_amount:
            continue

        cap = flt(row.get("commission_cap") or 0)
        apply_vat = cint(row.get("apply_commission_vat") or 0)

        # CHANGE 1: Calculate commission per transaction (per swipe), including fixed amount
        commission = _get_commission_for_mode(
            pos_profiles,
            entry.business_date,
            row.mode_of_payment,
            percentage,
            fixed_amount,
            cap,
        )

        if not commission:
            continue

        # 15% VAT on commission (bank charges VAT on their commission fee)
        commission_vat = flt(commission * 0.15, 2) if apply_vat else 0.0
        total_commission = flt(commission + commission_vat, 2)

        # Update commission_amount on payment summary row
        frappe.db.set_value(
            "POS Sales Posting Payment Summary",
            row.name,
            "commission_amount", total_commission,
            update_modified=False
        )

        # Build a human-readable remark for the JV line
        cap_note = f" | Cap: SAR {cap}/txn" if cap else " | No cap"
        pct_note = f"{percentage}%" if percentage else "0%"
        fixed_note = f" + SAR {fixed_amount} fixed/txn" if fixed_amount else ""
        remark = (
            f"{row.mode_of_payment} @ {pct_note}{fixed_note}{cap_note} "
            f"= SAR {commission}"
            + (f" + VAT SAR {commission_vat}" if commission_vat else "")
        )

        # Dr Commission Expense Ac / Cr Bank Account
        je.append("accounts", {
            "account": row.commission_account,
            "debit_in_account_currency": commission,
            "user_remark": remark,
        })
        je.append("accounts", {
            "account": row.account,
            "credit_in_account_currency": commission,
        })

        # VAT on commission: Dr Commission Expense / Cr VAT Payable
        if commission_vat and vat_account:
            je.append("accounts", {
                "account": row.commission_account,
                "debit_in_account_currency": commission_vat,
                "user_remark": f"VAT 15% on {row.mode_of_payment} commission",
            })
            je.append("accounts", {
                "account": vat_account,
                "credit_in_account_currency": commission_vat,
            })

        has_entries = True

    if not has_entries:
        return None

    je.insert(ignore_permissions=True)
    je.submit()
    return je


def _update_store_status(process_name, store, **kwargs):
    frappe.db.set_value(
        "Process POS Sales Posting Store",
        {"parent": process_name, "store": store},
        kwargs)
    total = frappe.db.count("Process POS Sales Posting Store", {"parent": process_name})
    completed = frappe.db.count("Process POS Sales Posting Store",
                                 {"parent": process_name, "status": "Completed"})
    running = frappe.db.count("Process POS Sales Posting Store",
                               {"parent": process_name, "status": ["in", ["Queue", "Running"]]})
    overall = ("Completed" if completed == total
               else "Running" if running > 0
               else "Partially Completed")
    frappe.db.set_value("Process POS Sales Posting", process_name, "status", overall)
