"""
posting_engine.py
Background workers for POS Sales Posting — calculate (process_store) and post (post_entry).

Supports ERPNext POS Profile flow and Modern POS (invoices matched by store profile / warehouse).
"""

from __future__ import annotations

from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate, nowtime

from erpnext.accounts.doctype.pos_invoice_merge_log.pos_invoice_merge_log import (
	split_invoices,
	split_invoices_by_accounting_dimension,
)

from pos_sales_posting.constants import ENTRY_NAMING_SERIES


# ---------------------------------------------------------------------------
# Public entry points (background jobs)
# ---------------------------------------------------------------------------


def process_store(process_name: str, store: str, business_date: str):
	"""Calculate Draft POS Sales Posting Entry for one warehouse/store."""
	business_date = getdate(business_date)
	process = frappe.get_doc("Process POS Sales Posting", process_name)

	try:
		_update_store_row(process_name, store, status="Running", remarks="")

		pos_profile = _get_pos_profile(store)
		profile = frappe.get_cached_doc("POS Profile", pos_profile)
		company = profile.company

		openings = _get_opening_entries(store, pos_profile, business_date)
		invoices = _get_pos_invoices(store, pos_profile, business_date, company)

		total_openings = len(openings)
		ready_openings = [o for o in openings if _session_is_ready(o.name)]
		pending_openings = [o for o in openings if o.name not in {r.name for r in ready_openings}]

		if not invoices and not openings:
			_update_store_row(
				process_name,
				store,
				status="Pending",
				total_opening_entries=0,
				total_processed=0,
				total_pending=0,
				remarks=_("No POS sessions or invoices found for this date."),
			)
			_finalize_process(process)
			return

		if pending_openings and not invoices:
			_update_store_row(
				process_name,
				store,
				status="Pending",
				total_opening_entries=total_openings,
				total_processed=len(ready_openings),
				total_pending=len(pending_openings),
				remarks=_("{0} session(s) not closed yet.").format(len(pending_openings)),
			)
			_finalize_process(process)
			return

		if pending_openings:
			remarks = _("{0} of {1} session(s) still open; calculated from available data.").format(
				len(pending_openings), total_openings
			)
		else:
			remarks = ""

		sales_stats = _aggregate_invoice_stats(invoices)
		payment_summary, mop_txn_counts = _build_payment_summary(
			invoices, pos_profile, company, openings
		)
		cash_flow = _aggregate_cash_flow(ready_openings)

		entry = _upsert_posting_entry(
			process_name=process_name,
			store=store,
			pos_profile=pos_profile,
			business_date=business_date,
			profile=profile,
			sales_stats=sales_stats,
			payment_summary=payment_summary,
			openings=openings,
			cash_flow=cash_flow,
			mop_txn_counts=mop_txn_counts,
		)

		status = "Completed" if not pending_openings else "Pending"
		_update_store_row(
			process_name,
			store,
			status=status,
			total_opening_entries=total_openings,
			total_processed=len(ready_openings),
			total_pending=len(pending_openings),
			pos_sales_posting_entry=entry.name,
			remarks=remarks,
		)
	except Exception as exc:
		frappe.log_error(
			title=f"POS Sales Posting | process_store | {store}",
			message=frappe.get_traceback(),
		)
		_update_store_row(
			process_name,
			store,
			status="Failed",
			remarks=str(exc)[:140],
		)
	finally:
		_finalize_process(process)
		_publish_update(process_name)


def post_entry(entry_name: str):
	"""Create consolidated invoices and journal entries for a Draft/Failed entry."""
	entry = frappe.get_doc("POS Sales Posting Entry", entry_name)

	try:
		if entry.status == "Posted":
			return

		if entry.status == "Queue":
			frappe.db.set_value(
				"POS Sales Posting Entry", entry_name, "error_message", "", update_modified=False
			)

		frappe.db.set_value(
			"POS Sales Posting Entry", entry_name, "status", "Running", update_modified=False
		)
		frappe.db.commit()

		_validate_posting_settings(entry)
		_validate_all_sessions_closed(entry)
		_sync_actuals_from_closings(entry)
		entry.reload()
		_validate_closing_amounts_loaded(entry)
		profile = frappe.get_cached_doc("POS Profile", entry.pos_profile)
		_ensure_company_posting_accounts(profile.company)
		if entry.status in ("Failed", "Draft", "Queue"):
			_cancel_orphan_consolidated_invoices(entry, profile.company)
		invoices = _get_pos_invoices(
			entry.store, entry.pos_profile, entry.business_date, profile.company
		)
		unconsolidated = [
			inv for inv in invoices if inv.status not in ("Consolidated",) and not inv.consolidated_invoice
		]
		if not unconsolidated:
			frappe.throw(_("No unconsolidated POS Invoices found for this store and date."))

		_prepare_invoices_for_consolidation(entry, profile, unconsolidated)
		_ensure_pos_invoice_item_accounts(profile.company, [inv.name for inv in unconsolidated])

		invoice_refs = [
			frappe._dict(
				{
					"pos_invoice": inv.name,
					"posting_date": inv.posting_date,
					"customer": inv.customer,
					"grand_total": inv.grand_total,
					"is_return": inv.is_return,
					"return_against": inv.return_against,
				}
			)
			for inv in unconsolidated
		]

		closing_entry = _find_primary_closing_entry(entry)
		sales_invoice, return_invoice = _consolidate_invoices(
			invoice_refs, closing_entry, entry
		)

		deposit_je = _create_deposit_je(entry, profile)
		cash_je = _create_cash_movement_je(entry, profile)
		commission_je = _create_commission_je(entry, profile, unconsolidated)

		frappe.db.set_value(
			"POS Sales Posting Entry",
			entry_name,
			{
				"status": "Posted",
				"error_message": "",
				"pos_closing_entry": closing_entry,
				"consolidated_sales_invoice": sales_invoice,
				"consolidated_return_invoice": return_invoice,
				"deposit_journal_entry": deposit_je,
				"cash_movement_journal_entry": cash_je,
				"commission_journal_entry": commission_je,
			},
			update_modified=True,
		)
		frappe.db.commit()
		frappe.msgprint(_("Posting completed for {0}.").format(entry_name), alert=True)
		_publish_entry_update(entry_name)

	except Exception as exc:
		frappe.log_error(
			title=f"POS Sales Posting | post_entry | {entry_name}",
			message=frappe.get_traceback(),
		)
		frappe.db.set_value(
			"POS Sales Posting Entry",
			entry_name,
			{"status": "Failed", "error_message": str(exc)[:500]},
			update_modified=True,
		)
		frappe.db.commit()
		_publish_entry_update(entry_name)
		raise


def on_closing_entry_submit(doc, method=None):
	"""Sync session readiness and cash totals onto POS Opening Entry (Modern POS path)."""
	if not doc.pos_opening_entry:
		return

	updates = {"custom_ready_to_close": 1}
	for row in doc.get("payment_reconciliation") or []:
		mop_type = frappe.db.get_value("Mode of Payment", row.mode_of_payment, "type")
		if mop_type == "Cash":
			updates["custom_opening_amount"] = flt(row.opening_amount)
			updates["custom_closing_amount"] = flt(row.closing_amount)
			break

	frappe.db.set_value(
		"POS Opening Entry",
		doc.pos_opening_entry,
		updates,
		update_modified=False,
	)


# ---------------------------------------------------------------------------
# Calculation helpers
# ---------------------------------------------------------------------------


def _get_pos_profile(warehouse: str) -> str:
	profiles = frappe.get_all(
		"POS Profile",
		filters={"warehouse": warehouse, "disabled": 0},
		pluck="name",
		order_by="modified desc",
	)
	if profiles:
		return profiles[0]

	from pos_sales_posting.utils.setup import ensure_pos_profile_for_warehouse

	try:
		return ensure_pos_profile_for_warehouse(warehouse)
	except Exception as exc:
		frappe.throw(
			_(
				"No POS Profile found for warehouse {0}. Create a POS Profile for this store "
				"and fill the <b>POS Sales Posting Settings</b> section. ({1})"
			).format(warehouse, exc)
		)


def _store_profile_names(warehouse: str) -> list[str]:
	if not frappe.db.table_exists("Modern POS Store Profile"):
		return []
	if not frappe.get_meta("Modern POS Store Profile").has_field("warehouse"):
		return []
	return frappe.get_all(
		"Modern POS Store Profile",
		filters={"warehouse": warehouse, "is_active": 1},
		pluck="name",
	)


def _store_profile_codes(store: str) -> list[str]:
	if not frappe.db.table_exists("Modern POS Store Profile"):
		return []
	names = _store_profile_names(store)
	if not names:
		return []
	if not frappe.get_meta("Modern POS Store Profile").has_field("store_code"):
		return []
	return frappe.get_all(
		"Modern POS Store Profile",
		filters={"name": ["in", names]},
		pluck="store_code",
	)


def _invoice_scope_sql(store: str, pos_profile: str) -> tuple[str, dict]:
	"""Build OR conditions matching invoices for a warehouse (Modern POS + POS Profile)."""
	params = {"pos_profile": pos_profile, "store": store}
	clauses = ["pi.pos_profile = %(pos_profile)s"]

	store_profiles = _store_profile_names(store)
	if store_profiles and _meta_has_field("POS Invoice", "custom_modern_pos_store_profile"):
		clauses.append("pi.custom_modern_pos_store_profile IN %(store_profiles)s")
		params["store_profiles"] = store_profiles

	if _meta_has_field("POS Invoice", "custom_store"):
		clauses.append("pi.custom_store = %(store)s")

	return f"({' OR '.join(clauses)})", params


def _opening_scope_sql(store: str, pos_profile: str) -> tuple[str, dict]:
	"""Match POS Opening Entries for a warehouse (Modern POS + POS Profile)."""
	params = {"pos_profile": pos_profile, "store": store}
	clauses = ["poe.pos_profile = %(pos_profile)s"]

	store_profiles = _store_profile_names(store)
	if store_profiles and _meta_has_field("POS Opening Entry", "custom_modern_pos_store_profile"):
		clauses.append("poe.custom_modern_pos_store_profile IN %(store_profiles)s")
		params["store_profiles"] = store_profiles

	if _meta_has_field("POS Opening Entry", "custom_store"):
		clauses.append("poe.custom_store = %(store)s")

	store_codes = _store_profile_codes(store)
	if store_codes and _meta_has_field("POS Opening Entry", "custom_store_code"):
		clauses.append("poe.custom_store_code IN %(store_codes)s")
		params["store_codes"] = store_codes

	return f"({' OR '.join(clauses)})", params


def _opening_date_sql(business_date) -> tuple[str, dict]:
	"""Sessions relevant to a business date (open shifts, same-day start, or closing on date)."""
	params = {"business_date": business_date}
	return (
		"""(
			DATE(poe.period_start_date) = %(business_date)s
			OR (
				poe.status = 'Open'
				AND DATE(poe.period_start_date) <= %(business_date)s
			)
			OR EXISTS (
				SELECT 1 FROM `tabPOS Closing Entry` pce
				WHERE pce.pos_opening_entry = poe.name
					AND pce.docstatus = 1
					AND pce.posting_date = %(business_date)s
			)
		)""",
		params,
	)


def _invoice_date_sql(business_date) -> tuple[str, dict]:
	"""Match Modern POS business date and/or ERPNext posting date."""
	params = {"business_date": business_date}
	if _meta_has_field("POS Invoice", "custom_business_date"):
		return (
			"(pi.custom_business_date = %(business_date)s OR pi.posting_date = %(business_date)s)",
			params,
		)
	return "pi.posting_date = %(business_date)s", params


def _get_pos_invoices(store: str, pos_profile: str, business_date, company: str):
	scope_sql, scope_params = _invoice_scope_sql(store, pos_profile)
	date_sql, date_params = _invoice_date_sql(business_date)
	params = {**scope_params, **date_params, "company": company}

	return frappe.db.sql(
		f"""
		SELECT
			pi.name, pi.posting_date, pi.customer, pi.grand_total, pi.net_total,
			pi.total_taxes_and_charges, pi.is_return, pi.return_against,
			pi.status, pi.consolidated_invoice, pi.pos_profile, pi.company
		FROM `tabPOS Invoice` pi
		WHERE pi.docstatus = 1
			AND pi.company = %(company)s
			AND {scope_sql}
			AND {date_sql}
		ORDER BY pi.posting_date, pi.creation
		""",
		params,
		as_dict=True,
	)


def _get_opening_entries(store: str, pos_profile: str, business_date):
	scope_sql, scope_params = _opening_scope_sql(store, pos_profile)
	date_sql, date_params = _opening_date_sql(business_date)
	params = {**scope_params, **date_params}

	return frappe.db.sql(
		f"""
		SELECT
			poe.name, poe.pos_profile, poe.user, poe.status, poe.period_start_date,
			poe.custom_ready_to_close, poe.custom_opening_amount, poe.custom_closing_amount,
			poe.custom_deposit, poe.custom_cash_in, poe.custom_cash_drop
		FROM `tabPOS Opening Entry` poe
		WHERE poe.docstatus = 1
			AND {scope_sql}
			AND {date_sql}
		ORDER BY poe.period_start_date ASC
		""",
		params,
		as_dict=True,
	)


def _session_is_ready(opening_name: str) -> bool:
	if cint(frappe.db.get_value("POS Opening Entry", opening_name, "custom_ready_to_close")):
		return True
	return bool(
		frappe.db.exists(
			"POS Closing Entry",
			{"pos_opening_entry": opening_name, "docstatus": 1},
		)
	)


def _aggregate_invoice_stats(invoices: list) -> dict:
	sales = [inv for inv in invoices if not inv.is_return]
	returns = [inv for inv in invoices if inv.is_return]

	total_sales = sum(flt(inv.net_total) for inv in sales)
	total_returns = sum(abs(flt(inv.net_total)) for inv in returns)
	total_vat = sum(flt(inv.total_taxes_and_charges) for inv in sales)
	total_return_vat = sum(abs(flt(inv.total_taxes_and_charges)) for inv in returns)

	return {
		"total_sales": total_sales,
		"total_returns": total_returns,
		"total_vat": total_vat,
		"total_return_vat": total_return_vat,
		"count_sales_invoices": len(sales),
		"count_return_invoices": len(returns),
	}


def _aggregate_cash_flow(openings: list) -> dict:
	return {
		"opening_amount": sum(flt(o.custom_opening_amount) for o in openings),
		"closing_amount": sum(flt(o.custom_closing_amount) for o in openings),
		"deposit": sum(flt(o.custom_deposit) for o in openings),
		"cash_in": sum(flt(o.custom_cash_in) for o in openings),
		"cash_out": sum(flt(o.custom_cash_drop) for o in openings),
	}


def _build_payment_summary(invoices: list, pos_profile: str, company: str, openings: list | None = None):
	"""Return (summary_rows, mop_txn_counts). Expected from invoices; actual from closings when sessions are closed."""
	amounts: dict[str, float] = {}
	txn_counts: dict[str, int] = {}

	if not invoices:
		return [], {}

	invoice_names = [inv.name for inv in invoices]
	payment_rows = frappe.get_all(
		"Sales Invoice Payment",
		filters={"parenttype": "POS Invoice", "parent": ["in", invoice_names]},
		fields=["mode_of_payment", "amount"],
	)

	for row in payment_rows:
		mop = row.mode_of_payment
		if not mop:
			continue
		amounts[mop] = amounts.get(mop, 0) + flt(row.amount)
		txn_counts[mop] = txn_counts.get(mop, 0) + 1

	openings = openings or []
	all_closed = openings and all(_session_is_ready(o.name) for o in openings)
	actual_amounts = (
		_get_closing_amounts_by_mop([o.name for o in openings]) if all_closed else {}
	)

	profile_payments = {
		row.mode_of_payment: row
		for row in frappe.get_all(
			"POS Payment Method",
			filters={"parent": pos_profile},
			fields=["mode_of_payment", "custom_account"],
		)
	}

	mops = set(amounts) | set(actual_amounts)
	summary = []
	for mop in sorted(mops):
		expected = flt(amounts.get(mop))
		actual = flt(actual_amounts.get(mop)) if all_closed else 0
		mop_doc = frappe.get_cached_doc("Mode of Payment", mop)
		account = _get_mop_account(mop, pos_profile, company, profile_payments)
		summary.append(
			{
				"mode_of_payment": mop,
				"payment_type": mop_doc.type or "General",
				"expected_amount": expected,
				"actual_amount": actual,
				"difference": actual - expected,
				"bank_commission_percentage": flt(mop_doc.get("custom_commission_percentage")),
				"commission_fixed_amount": flt(mop_doc.get("custom_commission_fixed_amount")),
				"commission_cap": flt(mop_doc.get("custom_commission_cap")),
				"apply_commission_vat": cint(mop_doc.get("custom_commission_vat")),
				"commission_amount": 0,
				"account": account,
				"commission_account": mop_doc.get("custom_commission_account"),
			}
		)

	return summary, txn_counts


def _get_mop_account(
	mode_of_payment: str,
	pos_profile: str,
	company: str,
	profile_payments: dict | None = None,
) -> str | None:
	if profile_payments is None:
		profile_payments = {
			row.mode_of_payment: row
			for row in frappe.get_all(
				"POS Payment Method",
				filters={"parent": pos_profile, "mode_of_payment": mode_of_payment},
				fields=["mode_of_payment", "custom_account"],
			)
		}

	override = profile_payments.get(mode_of_payment)
	if override and override.get("custom_account"):
		if frappe.db.exists("Account", override.custom_account):
			return override.custom_account

	for row in frappe.get_all(
		"Mode of Payment Account",
		filters={"parent": mode_of_payment, "company": company},
		fields=["default_account"],
		limit=1,
	):
		if row.default_account and frappe.db.exists("Account", row.default_account):
			return row.default_account

	return None


def _get_commission_for_mode(
	actual_amount: float,
	transaction_count: int,
	mop_doc,
) -> float:
	pct = flt(mop_doc.get("custom_commission_percentage"))
	fixed = flt(mop_doc.get("custom_commission_fixed_amount"))
	cap = flt(mop_doc.get("custom_commission_cap"))

	commission = (flt(actual_amount) * pct / 100) + (fixed * transaction_count)
	if cap > 0:
		max_commission = cap * transaction_count
		commission = min(commission, max_commission)

	if cint(mop_doc.get("custom_commission_vat")):
		commission *= 1.15

	return flt(commission, 2)


def _upsert_posting_entry(
	process_name,
	store,
	pos_profile,
	business_date,
	profile,
	sales_stats,
	payment_summary,
	openings,
	cash_flow,
	mop_txn_counts,
):
	existing = frappe.db.get_value(
		"POS Sales Posting Entry",
		{
			"process_pos_sales_posting": process_name,
			"store": store,
			"business_date": business_date,
			"status": ["in", ["Draft", "Failed", "Cancelled"]],
		},
		"name",
	)

	if existing:
		entry = frappe.get_doc("POS Sales Posting Entry", existing)
		entry.payment_summary = []
		entry.opening_entries = []
	else:
		entry = frappe.new_doc("POS Sales Posting Entry")
		entry.naming_series = ENTRY_NAMING_SERIES
		entry.process_pos_sales_posting = process_name
		entry.store = store
		entry.pos_profile = pos_profile
		entry.business_date = business_date
		entry.status = "Draft"

	if not entry.default_customer:
		entry.default_customer = profile.get("custom_default_customer")
	entry.total_sales = sales_stats["total_sales"]
	entry.total_returns = sales_stats["total_returns"]
	entry.total_net_sales = sales_stats["total_sales"] - sales_stats["total_returns"]
	entry.total_vat = sales_stats["total_vat"]
	entry.total_return_vat = sales_stats["total_return_vat"]
	entry.total_net_vat = sales_stats["total_vat"] - sales_stats["total_return_vat"]
	entry.count_sales_invoices = sales_stats["count_sales_invoices"]
	entry.count_return_invoices = sales_stats["count_return_invoices"]
	entry.opening_amount = cash_flow["opening_amount"]
	entry.closing_amount = cash_flow["closing_amount"]
	entry.deposit = cash_flow["deposit"]
	entry.cash_in = cash_flow["cash_in"]
	entry.cash_out = cash_flow["cash_out"]
	entry.error_message = ""

	for row in payment_summary:
		mop_doc = frappe.get_cached_doc("Mode of Payment", row["mode_of_payment"])
		txn_count = mop_txn_counts.get(row["mode_of_payment"], 0)
		row["commission_amount"] = _get_commission_for_mode(
			row["actual_amount"], txn_count, mop_doc
		)
		entry.append("payment_summary", row)

	for opening in openings:
		entry.append(
			"opening_entries",
			{
				"pos_opening_entry": opening.name,
				"pos_profile": opening.pos_profile,
				"cashier": opening.user,
				"status": opening.status,
				"opening_amount": flt(opening.custom_opening_amount),
				"closing_amount": flt(opening.custom_closing_amount),
				"ready_to_close": cint(opening.custom_ready_to_close)
				or _session_is_ready(opening.name),
			},
		)

	entry.save(ignore_permissions=True)
	return entry


# ---------------------------------------------------------------------------
# Posting helpers
# ---------------------------------------------------------------------------


def _validate_posting_settings(entry):
	profile = frappe.get_cached_doc("POS Profile", entry.pos_profile)
	if not entry.default_customer:
		entry.default_customer = profile.get("custom_default_customer")
	if not entry.default_customer:
		frappe.throw(_("Set Default Customer on the POS Sales Posting Entry before posting."))
	required = {
		_("Consolidated Sales Item"): profile.get("custom_consolidated_item"),
		_("Deposit Bank Account"): profile.get("custom_deposit_bank_account"),
		_("Shortage / Excess Account"): profile.get("custom_shortage_excess_account"),
	}
	missing = [label for label, value in required.items() if not value]
	if missing:
		frappe.throw(
			_("Complete POS Profile posting settings before posting: {0}").format(
				", ".join(missing)
			)
		)


def _requires_session_close(store: str) -> bool:
	if frappe.db.table_exists("Modern POS Store Profile"):
		profiles = frappe.get_all(
			"Modern POS Store Profile",
			filters={"warehouse": store, "is_active": 1},
			pluck="enable_open_close",
		)
		if profiles:
			return any(cint(v) for v in profiles)
	return True


def _get_session_status(store: str, pos_profile: str, business_date) -> dict:
	"""Return openings for the date and which are still open."""
	openings = _get_opening_entries(store, pos_profile, business_date)
	pending = [o for o in openings if not _session_is_ready(o.name)]
	return {
		"openings": openings,
		"pending": pending,
		"all_closed": bool(openings) and not pending,
		"requires_close": _requires_session_close(store),
	}


def get_posting_readiness(entry) -> dict:
	"""Used by API/JS to decide whether Start Post should be enabled."""
	status = _get_session_status(entry.store, entry.pos_profile, entry.business_date)
	message = ""
	can_post = True

	if not status["requires_close"]:
		return {"can_post": True, "message": "", "pending_sessions": []}

	openings = status["openings"]
	pending = status["pending"]
	has_sales = cint(entry.count_sales_invoices) > 0 or cint(entry.count_return_invoices) > 0

	if has_sales and not openings:
		can_post = False
		scope_sql, scope_params = _opening_scope_sql(entry.store, entry.pos_profile)
		any_store_session = frappe.db.sql(
			f"""
			SELECT poe.name, poe.status
			FROM `tabPOS Opening Entry` poe
			WHERE poe.docstatus = 1 AND {scope_sql}
			LIMIT 5
			""",
			scope_params,
			as_dict=True,
		)
		if any_store_session:
			open_sessions = [s.name for s in any_store_session if s.status == "Open"]
			if open_sessions:
				message = _(
					"Cashier shift {0} is still open for {1}. "
					"Close the shift in Modern POS for business date {2}, then re-run Process."
				).format(", ".join(open_sessions[:3]), entry.store, entry.business_date)
			else:
				message = _(
					"No closed POS session found for {0} on {1}. "
					"Close the cashier shift in Modern POS, then re-run Process POS Sales Posting."
				).format(entry.store, entry.business_date)
		else:
			message = _(
				"No POS Opening Entry found for {0}. "
				"Ensure shifts are opened and closed from Modern POS before posting."
			).format(entry.store)
	elif pending:
		can_post = False
		labels = ", ".join(
			f"{o.name} ({o.user})" for o in pending[:5]
		)
		if len(pending) > 5:
			labels += _(" (+{0} more)").format(len(pending) - 5)
		message = _(
			"{0} cashier session(s) are still <b>Open in ERPNext</b>: {1}.<br><br>"
			"Modern POS may already show <i>Open Counter</i>, but the close was not synced to ERPNext. "
			"Close the shift again in Modern POS (with server connected), or submit "
			"<b>POS Closing Entry</b> for the opening entry in ERPNext.<br><br>"
			"Then re-run <b>Process POS Sales Posting</b> to load actual amounts."
		).format(len(pending), labels)

	return {
		"can_post": can_post,
		"message": message,
		"pending_sessions": [o.name for o in pending],
	}


def _validate_all_sessions_closed(entry):
	readiness = get_posting_readiness(entry)
	if not readiness["can_post"]:
		frappe.throw(readiness["message"])


def _validate_closing_amounts_loaded(entry):
	if not _requires_session_close(entry.store):
		return
	rows = entry.get("payment_summary") or []
	if not any(flt(r.expected_amount) for r in rows):
		return
	if not any(flt(r.actual_amount) for r in rows):
		frappe.throw(
			_(
				"Could not load actual payment amounts from POS Closing Entries. "
				"Verify all shifts are closed in Modern POS and re-run Process POS Sales Posting."
			)
		)


def _get_closing_amounts_by_mop(opening_names: list[str]) -> dict[str, float]:
	amounts: dict[str, float] = {}
	for opening_name in opening_names:
		closing_name = frappe.db.get_value(
			"POS Closing Entry",
			{"pos_opening_entry": opening_name, "docstatus": 1},
			"name",
			order_by="creation desc",
		)
		if not closing_name:
			continue
		for row in frappe.get_all(
			"POS Closing Entry Detail",
			filters={"parent": closing_name},
			fields=["mode_of_payment", "closing_amount"],
		):
			if not row.mode_of_payment:
				continue
			amounts[row.mode_of_payment] = amounts.get(row.mode_of_payment, 0) + flt(
				row.closing_amount
			)
	return amounts


def _sync_actuals_from_closings(entry):
	"""Refresh actual amounts and cash totals from submitted closing entries."""
	if not _requires_session_close(entry.store):
		return

	status = _get_session_status(entry.store, entry.pos_profile, entry.business_date)
	if not status["all_closed"]:
		return

	openings = status["openings"]
	profile = frappe.get_cached_doc("POS Profile", entry.pos_profile)
	invoices = _get_pos_invoices(
		entry.store, entry.pos_profile, entry.business_date, profile.company
	)
	payment_summary, mop_txn_counts = _build_payment_summary(
		invoices, entry.pos_profile, profile.company, openings
	)
	cash_flow = _aggregate_cash_flow(openings)

	entry.set("payment_summary", [])
	for row in payment_summary:
		mop_doc = frappe.get_cached_doc("Mode of Payment", row["mode_of_payment"])
		row["commission_amount"] = _get_commission_for_mode(
			row["actual_amount"],
			mop_txn_counts.get(row["mode_of_payment"], 0),
			mop_doc,
		)
		entry.append("payment_summary", row)

	entry.opening_amount = cash_flow["opening_amount"]
	entry.closing_amount = cash_flow["closing_amount"]
	entry.deposit = cash_flow["deposit"]
	entry.cash_in = cash_flow["cash_in"]
	entry.cash_out = cash_flow["cash_out"]

	for row in entry.get("opening_entries") or []:
		opening = next((o for o in openings if o.name == row.pos_opening_entry), None)
		if not opening:
			continue
		row.opening_amount = flt(opening.custom_opening_amount)
		row.closing_amount = flt(opening.custom_closing_amount)
		row.ready_to_close = 1
		row.status = opening.status

	entry.save(ignore_permissions=True)
	frappe.db.commit()


def _ensure_company_posting_accounts(company: str):
	"""Consolidated POS invoices need round-off settings on the company."""
	frappe.clear_document_cache("Company", company)
	round_off = frappe.db.get_value("Company", company, "round_off_account")
	if round_off:
		return

	round_off = frappe.db.get_value(
		"Account",
		{"company": company, "account_type": "Round Off", "is_group": 0, "disabled": 0},
		"name",
		order_by="name asc",
	)
	if not round_off:
		frappe.throw(
			_(
				"Set Round Off Account on Company {0} before posting consolidated POS sales."
			).format(company)
		)

	cost_center = frappe.db.get_value("Company", company, "round_off_cost_center") or frappe.db.get_value(
		"Company", company, "cost_center"
	)
	frappe.db.set_value(
		"Company",
		company,
		{"round_off_account": round_off, "round_off_cost_center": cost_center},
		update_modified=False,
	)
	frappe.clear_document_cache("Company", company)


def _cancel_orphan_consolidated_invoices(entry, company: str):
	"""Cancel consolidated SIs left from a previous failed post attempt."""
	cancel_orphan_consolidated_invoices_for_entry(entry, company)


def cancel_orphan_consolidated_invoices_for_entry(entry, company: str | None = None) -> list[str]:
	"""Cancel submitted consolidated SIs for this store/date not owned by a Posted entry."""
	if not company:
		company = frappe.db.get_value("POS Profile", entry.pos_profile, "company")

	linked = frappe.get_all(
		"POS Sales Posting Entry",
		filters={
			"store": entry.store,
			"business_date": entry.business_date,
			"status": "Posted",
			"name": ["!=", entry.name],
		},
		fields=["consolidated_sales_invoice", "consolidated_return_invoice"],
	)
	protected = {
		name
		for row in linked
		for name in (row.consolidated_sales_invoice, row.consolidated_return_invoice)
		if name
	}

	orphan_filters = {
		"company": company,
		"pos_profile": entry.pos_profile,
		"posting_date": entry.business_date,
		"is_consolidated": 1,
		"docstatus": 1,
	}
	if protected:
		orphan_filters["name"] = ["not in", list(protected)]

	cancelled = []
	for inv_name in frappe.get_all("Sales Invoice", filters=orphan_filters, pluck="name"):
		try:
			inv = frappe.get_doc("Sales Invoice", inv_name)
			inv.flags.ignore_permissions = True
			inv.flags.ignore_pos_posting_check = True
			inv.cancel()
			frappe.db.commit()
			cancelled.append(inv_name)
		except Exception:
			frappe.log_error(
				title=f"POS Sales Posting | orphan SI cancel | {entry.name}",
				message=frappe.get_traceback(),
			)
	return cancelled


def reset_pos_invoices_for_entry(entry):
	"""Reset POS Invoice consolidation flags for all invoices in this posting scope."""
	company = frappe.db.get_value("POS Profile", entry.pos_profile, "company")
	invoices = _get_pos_invoices(entry.store, entry.pos_profile, entry.business_date, company)
	for inv in invoices:
		frappe.db.set_value(
			"POS Invoice",
			inv.name,
			{
				"status": "Return" if inv.is_return else "Paid",
				"consolidated_invoice": None,
			},
			update_modified=False,
		)
	if invoices:
		frappe.db.commit()


@contextmanager
def _patch_pos_receivable_payment_gl():
	"""ERPNext POS merge omits customer on receivable payment-mode GL rows (e.g. Wallet)."""
	from erpnext.accounts.doctype.sales_invoice.sales_invoice import SalesInvoice

	original = SalesInvoice.make_pos_gl_entries

	def patched(self, gl_entries):
		original(self, gl_entries)
		for gle in gl_entries:
			if gle.get("party_type") or not gle.get("account"):
				continue
			if frappe.get_cached_value("Account", gle["account"], "account_type") == "Receivable":
				gle["party_type"] = "Customer"
				gle["party"] = self.customer

	SalesInvoice.make_pos_gl_entries = patched
	try:
		yield
	finally:
		SalesInvoice.make_pos_gl_entries = original


@contextmanager
def _patch_merge_log_default_customer():
	"""Skip per-invoice customer match; consolidated SI uses posting default customer."""
	from erpnext.accounts.doctype.pos_invoice_merge_log.pos_invoice_merge_log import (
		POSInvoiceMergeLog,
	)

	original_validate = POSInvoiceMergeLog.validate_customer
	original_merge = POSInvoiceMergeLog.merge_pos_invoice_into

	def patched_validate(self):
		return

	def patched_merge(self, invoice, data):
		invoice = original_merge(self, invoice, data)
		invoice.contact_person = None
		invoice.contact_email = None
		return invoice

	POSInvoiceMergeLog.validate_customer = patched_validate
	POSInvoiceMergeLog.merge_pos_invoice_into = patched_merge
	try:
		yield
	finally:
		POSInvoiceMergeLog.validate_customer = original_validate
		POSInvoiceMergeLog.merge_pos_invoice_into = original_merge


@contextmanager
def _patch_pos_merge_for_sales_posting():
	with _patch_merge_log_default_customer(), _patch_pos_receivable_payment_gl():
		yield


def _find_primary_closing_entry(entry) -> str | None:
	for row in entry.get("opening_entries") or []:
		closings = frappe.get_all(
			"POS Closing Entry",
			filters={"pos_opening_entry": row.pos_opening_entry, "docstatus": 1},
			pluck="name",
			order_by="creation desc",
			limit=1,
		)
		if closings:
			return closings[0]
	return None


def _prepare_invoices_for_consolidation(entry, profile, invoices: list):
	"""Modern POS invoices may have no pos_profile — ERPNext merge requires it."""
	cost_center = profile.cost_center
	if not cost_center and frappe.db.table_exists("Modern POS Store Profile"):
		cost_center = frappe.db.get_value(
			"Modern POS Store Profile",
			{"warehouse": entry.store, "is_active": 1},
			"cost_center",
		)
	if not cost_center:
		cost_center = frappe.db.get_value("Company", profile.company, "cost_center")

	profile_updates = {}
	if cost_center and not profile.cost_center:
		profile_updates["cost_center"] = cost_center
	if profile_updates:
		frappe.db.set_value("POS Profile", profile.name, profile_updates, update_modified=False)

	for inv in invoices:
		if not inv.pos_profile:
			frappe.db.set_value(
				"POS Invoice",
				inv.name,
				"pos_profile",
				entry.pos_profile,
				update_modified=False,
			)
			inv.pos_profile = entry.pos_profile

	frappe.db.commit()


def _ensure_pos_invoice_item_accounts(company: str, invoice_names: list[str]):
	"""Stock POS lines need expense_account before consolidated SI can post GL entries."""
	if not invoice_names or not erpnext_is_perpetual_inventory(company):
		return

	default_cogs = frappe.db.get_value(
		"Account",
		{"company": company, "account_type": "Cost of Goods Sold", "is_group": 0, "disabled": 0},
		"name",
		order_by="name asc",
	)
	if not default_cogs:
		frappe.throw(
			_(
				"No Cost of Goods Sold account found for {0}. "
				"Create a COGS account or set Expense Account on Item Defaults."
			).format(company)
		)

	missing = frappe.db.sql(
		"""
		SELECT pii.name, pii.item_code
		FROM `tabPOS Invoice Item` pii
		INNER JOIN tabItem i ON i.name = pii.item_code
		WHERE pii.parent IN %(parents)s
			AND i.is_stock_item = 1
			AND IFNULL(pii.expense_account, '') = ''
		""",
		{"parents": invoice_names},
		as_dict=True,
	)

	for row in missing:
		expense_account = frappe.db.get_value(
			"Item Default",
			{"parent": row.item_code, "company": company},
			"expense_account",
		) or default_cogs
		frappe.db.set_value(
			"POS Invoice Item",
			row.name,
			"expense_account",
			expense_account,
			update_modified=False,
		)

	if missing:
		frappe.db.commit()

	# db.set_value on child rows does not invalidate the parent POS Invoice cache;
	# merge uses get_cached_doc and would miss expense_account without this.
	for inv_name in invoice_names:
		frappe.clear_document_cache("POS Invoice", inv_name)


def erpnext_is_perpetual_inventory(company: str) -> bool:
	try:
		import erpnext

		return erpnext.is_perpetual_inventory_enabled(company)
	except Exception:
		return bool(
			frappe.db.get_value("Company", company, "enable_perpetual_inventory")
		)


def _get_invoice_map_for_posting(invoice_refs, default_customer):
	"""Group all POS invoices under the posting default customer."""
	normalized = [
		frappe._dict({**ref, "customer": default_customer}) for ref in invoice_refs
	]
	return {
		default_customer: split_invoices_by_accounting_dimension(normalized),
	}


def _consolidate_invoices(invoice_refs, closing_entry_name, entry):
	default_customer = entry.default_customer
	if not default_customer:
		frappe.throw(_("Set Default Customer on the POS Sales Posting Entry before posting."))

	invoice_by_customer = _get_invoice_map_for_posting(invoice_refs, default_customer)
	sales_invoice = None
	return_invoice = None

	with _patch_pos_merge_for_sales_posting():
		for _customer, invoices_acc_dim in invoice_by_customer.items():
			for invoices in invoices_acc_dim.values():
				for group in split_invoices(invoices):
					merge_log = frappe.new_doc("POS Invoice Merge Log")
					merge_log.posting_date = entry.business_date
					merge_log.posting_time = nowtime()
					merge_log.company = frappe.db.get_value("POS Profile", entry.pos_profile, "company")
					merge_log.customer = default_customer
					merge_log.pos_closing_entry = closing_entry_name
					merge_log.set("pos_invoices", group)
					merge_log.save(ignore_permissions=True)
					merge_log.submit()

					if merge_log.consolidated_invoice:
						sales_invoice = merge_log.consolidated_invoice
					if merge_log.consolidated_credit_note:
						return_invoice = merge_log.consolidated_credit_note

	for field, docname in (
		("consolidated_sales_invoice", sales_invoice),
		("consolidated_return_invoice", return_invoice),
	):
		if not docname:
			continue
		updates = {"is_consolidated": 1}
		if _meta_has_field("Sales Invoice", "custom_store"):
			updates["custom_store"] = entry.store
		if _meta_has_field("Sales Invoice", "custom_pos_sales_posting_entry"):
			updates["custom_pos_sales_posting_entry"] = entry.name
		frappe.db.set_value("Sales Invoice", docname, updates, update_modified=False)

	return sales_invoice, return_invoice


def _get_cash_account(entry, profile) -> str | None:
	for row in entry.get("payment_summary") or []:
		if row.payment_type == "Cash" and row.account:
			return row.account
	for row in entry.get("payment_summary") or []:
		mop_type = frappe.db.get_value("Mode of Payment", row.mode_of_payment, "type")
		if mop_type == "Cash" and row.account:
			return row.account
	return None


def _create_deposit_je(entry, profile) -> str | None:
	deposit_amount = flt(entry.deposit)
	if deposit_amount <= 0:
		return None

	cash_account = _get_cash_account(entry, profile)
	bank_account = profile.get("custom_deposit_bank_account")
	if not cash_account or not bank_account:
		return None

	je = frappe.new_doc("Journal Entry")
	je.voucher_type = "Journal Entry"
	je.posting_date = entry.business_date
	je.company = profile.company
	je.remark = _("POS deposit | {0} | {1}").format(entry.store, entry.business_date)
	je.append(
		"accounts",
		{"account": bank_account, "debit_in_account_currency": deposit_amount},
	)
	je.append(
		"accounts",
		{"account": cash_account, "credit_in_account_currency": deposit_amount},
	)
	if _meta_has_field("Journal Entry", "custom_pos_sales_posting_entry"):
		je.custom_pos_sales_posting_entry = entry.name
	je.insert(ignore_permissions=True)
	je.submit()
	return je.name


def _create_cash_movement_je(entry, profile) -> str | None:
	cash_in = flt(entry.cash_in)
	cash_out = flt(entry.cash_out)
	if cash_in <= 0 and cash_out <= 0:
		return None

	cash_account = _get_cash_account(entry, profile)
	clearing = profile.get("custom_cash_movement_account")
	if not cash_account or not clearing:
		return None

	je = frappe.new_doc("Journal Entry")
	je.voucher_type = "Journal Entry"
	je.posting_date = entry.business_date
	je.company = profile.company
	je.remark = _("POS cash movement | {0} | {1}").format(entry.store, entry.business_date)

	if cash_in > 0:
		je.append(
			"accounts",
			{"account": cash_account, "debit_in_account_currency": cash_in},
		)
		je.append(
			"accounts",
			{"account": clearing, "credit_in_account_currency": cash_in},
		)
	if cash_out > 0:
		je.append(
			"accounts",
			{"account": clearing, "debit_in_account_currency": cash_out},
		)
		je.append(
			"accounts",
			{"account": cash_account, "credit_in_account_currency": cash_out},
		)

	if _meta_has_field("Journal Entry", "custom_pos_sales_posting_entry"):
		je.custom_pos_sales_posting_entry = entry.name
	je.insert(ignore_permissions=True)
	je.submit()
	return je.name


def _create_commission_je(entry, profile, invoices) -> str | None:
	invoice_names = [inv.name for inv in invoices]
	payment_rows = frappe.get_all(
		"Sales Invoice Payment",
		filters={"parenttype": "POS Invoice", "parent": ["in", invoice_names]},
		fields=["mode_of_payment"],
	)
	txn_counts: dict[str, int] = {}
	for row in payment_rows:
		txn_counts[row.mode_of_payment] = txn_counts.get(row.mode_of_payment, 0) + 1

	lines = []
	for row in entry.get("payment_summary") or []:
		mop_doc = frappe.get_cached_doc("Mode of Payment", row.mode_of_payment)
		commission = _get_commission_for_mode(
			row.actual_amount,
			txn_counts.get(row.mode_of_payment, 0),
			mop_doc,
		)
		if commission <= 0 or not row.commission_account or not row.account:
			continue
		lines.append(
			{
				"expense": row.commission_account,
				"clearing": row.account,
				"amount": commission,
				"mode": row.mode_of_payment,
			}
		)

	if not lines:
		return None

	je = frappe.new_doc("Journal Entry")
	je.voucher_type = "Journal Entry"
	je.posting_date = entry.business_date
	je.company = profile.company
	je.remark = _("POS bank commission | {0} | {1}").format(entry.store, entry.business_date)

	for line in lines:
		je.append(
			"accounts",
			{
				"account": line["expense"],
				"debit_in_account_currency": line["amount"],
				"user_remark": line["mode"],
			},
		)
		je.append(
			"accounts",
			{
				"account": line["clearing"],
				"credit_in_account_currency": line["amount"],
				"user_remark": line["mode"],
			},
		)

	if _meta_has_field("Journal Entry", "custom_pos_sales_posting_entry"):
		je.custom_pos_sales_posting_entry = entry.name
	je.insert(ignore_permissions=True)
	je.submit()
	return je.name


# ---------------------------------------------------------------------------
# Process store row / realtime
# ---------------------------------------------------------------------------


def _update_store_row(process_name, store, **kwargs):
	frappe.db.set_value(
		"Process POS Sales Posting Store",
		{"parent": process_name, "store": store},
		kwargs,
		update_modified=True,
	)
	frappe.db.commit()


def _finalize_process(process):
	process.reload()
	total = len(process.stores or [])
	if not total:
		return

	completed = sum(1 for row in process.stores if row.status == "Completed")
	running = sum(1 for row in process.stores if row.status in ("Queue", "Running"))
	pending = sum(1 for row in process.stores if row.status == "Pending")
	failed = sum(1 for row in process.stores if row.status == "Failed")

	if completed == total:
		status = "Completed"
	elif running > 0:
		status = "Running"
	elif pending or failed:
		status = "Partially Completed"
	else:
		status = process.status

	if status != process.status:
		process.db_set("status", status, update_modified=False)
		frappe.db.commit()


def _publish_update(process_name: str):
	frappe.publish_realtime(
		"pos_sales_posting_update",
		{"process_name": process_name},
		doctype="Process POS Sales Posting",
		docname=process_name,
	)


def _publish_entry_update(entry_name: str):
	frappe.publish_realtime(
		"pos_sales_posting_entry_update",
		{"entry_name": entry_name},
		doctype="POS Sales Posting Entry",
		docname=entry_name,
	)


def _meta_has_field(doctype: str, fieldname: str) -> bool:
	return frappe.get_meta(doctype).has_field(fieldname)
