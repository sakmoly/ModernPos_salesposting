"""Resolve which warehouses participate in POS Sales Posting."""

import frappe
from frappe import _


def get_warehouses_for_posting(auto_enable_from_modern_pos: bool = True) -> list[str]:
	"""
	Return warehouse names included in daily posting.

	1. Warehouses with custom_include_in_pos_sales_posting = 1
	2. If none and Modern POS is installed, auto-enable warehouses linked to
	   active Modern POS Store Profiles (one-time flag set on the Warehouse).
	"""
	warehouses = frappe.get_all(
		"Warehouse",
		filters={
			"custom_include_in_pos_sales_posting": 1,
			"disabled": 0,
			"is_group": 0,
		},
		pluck="name",
		order_by="name asc",
	)
	if warehouses:
		return warehouses

	if not auto_enable_from_modern_pos:
		return []

	return _auto_enable_modern_pos_warehouses()


def _auto_enable_modern_pos_warehouses() -> list[str]:
	if not frappe.db.table_exists("Modern POS Store Profile"):
		return []

	profile_warehouses = frappe.get_all(
		"Modern POS Store Profile",
		filters={"is_active": 1, "warehouse": ["is", "set"]},
		pluck="warehouse",
	)
	enabled: list[str] = []
	seen: set[str] = set()

	for warehouse in profile_warehouses:
		if not warehouse or warehouse in seen:
			continue
		seen.add(warehouse)

		if not frappe.db.exists("Warehouse", warehouse):
			continue
		if frappe.db.get_value("Warehouse", warehouse, "disabled"):
			continue
		if frappe.db.get_value("Warehouse", warehouse, "is_group"):
			continue

		frappe.db.set_value(
			"Warehouse",
			warehouse,
			"custom_include_in_pos_sales_posting",
			1,
			update_modified=False,
		)
		enabled.append(warehouse)

	if enabled:
		frappe.db.commit()
		frappe.msgprint(
			_("Auto-enabled POS Sales Posting for {0} warehouse(s) linked to Modern POS stores: {1}").format(
				len(enabled),
				", ".join(enabled),
			),
			alert=True,
			indicator="blue",
		)

	return sorted(enabled)


def throw_if_no_posting_warehouses():
	warehouses = get_warehouses_for_posting()
	if not warehouses:
		frappe.throw(
			_(
				"No warehouses are marked for POS Sales Posting. "
				"Open <b>Stock → Warehouse</b>, select each store warehouse, "
				"and enable <b>Include in POS Sales Posting</b>."
			),
			title=_("Setup Required"),
		)
	return warehouses
