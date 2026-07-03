"""
Test helpers and one-time POS Profile bootstrap for Modern POS stores.
"""

import frappe
from frappe import _


def ensure_pos_profile_for_warehouse(warehouse: str, company: str | None = None) -> str:
	"""Return an existing or newly created POS Profile for a warehouse."""
	existing = frappe.db.get_value(
		"POS Profile",
		{"warehouse": warehouse, "disabled": 0},
		"name",
		order_by="modified desc",
	)
	if existing:
		return existing

	if not company:
		company = frappe.db.get_value("Warehouse", warehouse, "company")
		if not company and frappe.db.table_exists("Modern POS Store Profile"):
			company = frappe.db.get_value(
				"Modern POS Store Profile",
				{"warehouse": warehouse, "is_active": 1},
				"company",
			)

	if not company:
		frappe.throw(_("Cannot resolve company for warehouse {0}.").format(warehouse))

	customer = _first_master("Customer", {"disabled": 0})
	item = _first_master("Item", {"disabled": 0, "is_sales_item": 1})
	cash_account = _first_account(company, account_type="Cash")
	bank_account = _first_account(company, account_type="Bank")
	expense_account = _first_account(company, root_type="Expense")
	vat_account = _first_account(company, name=("like", "%VAT%"))
	cost_center = frappe.db.get_value("Company", company, "cost_center")

	profile = frappe.new_doc("POS Profile")
	profile.name = f"{warehouse} POS"
	profile.company = company
	profile.warehouse = warehouse
	profile.customer = customer
	profile.currency = frappe.db.get_value("Company", company, "default_currency") or "SAR"
	profile.update_stock = 1
	profile.allow_print_before_pay = 1
	if expense_account:
		profile.write_off_account = expense_account
	if cost_center:
		profile.write_off_cost_center = cost_center
		profile.cost_center = cost_center

	cash_mop = _first_mode_of_payment_with_account(company)
	if cash_mop:
		profile.append("payments", {"mode_of_payment": cash_mop, "default": 1})
	elif frappe.db.exists("Mode of Payment", "Cash"):
		profile.append("payments", {"mode_of_payment": "Cash", "default": 1})

	if customer:
		profile.custom_default_customer = customer
	if item:
		profile.custom_consolidated_item = item
	if bank_account:
		profile.custom_deposit_bank_account = bank_account
	if expense_account:
		profile.custom_shortage_excess_account = expense_account
		profile.custom_cash_movement_account = expense_account
	if vat_account:
		profile.custom_vat_account = vat_account

	profile.insert(ignore_permissions=True)
	frappe.db.commit()
	return profile.name


def _first_master(doctype: str, filters: dict):
	return frappe.db.get_value(doctype, filters, "name", order_by="modified desc")


def _first_account(company: str, account_type: str | None = None, root_type: str | None = None, name=None):
	filters = {"company": company, "is_group": 0, "disabled": 0}
	if account_type:
		filters["account_type"] = account_type
	if root_type:
		filters["root_type"] = root_type
	if name:
		filters["name"] = name
	return frappe.db.get_value("Account", filters, "name", order_by="modified desc")


def _first_mode_of_payment_with_account(company: str) -> str | None:
	for mop in frappe.get_all("Mode of Payment", filters={"enabled": 1}, pluck="name"):
		if frappe.db.exists(
			"Mode of Payment Account",
			{"parent": mop, "company": company, "default_account": ["is", "set"]},
		):
			return mop
	return None
