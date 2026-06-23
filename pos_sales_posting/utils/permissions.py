import frappe


def has_permission(doc, ptype="read", user=None):
    if not user:
        user = frappe.session.user

    roles = frappe.get_roles(user)

    if "Accounts Manager" in roles:
        return True

    if "Accounts User" in roles:
        if ptype in ("read", "write", "create", "email", "print", "export", "report", "share"):
            return True

    return False
