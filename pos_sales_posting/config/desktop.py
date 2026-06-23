from frappe import _


def get_data():
    return [
        {
            "module_name": "POS Sales Posting",
            "type": "module",
            "label": _("POS Sales Posting"),
            "icon": "octicon octicon-graph",
            "color": "#4785f4",
            "description": "Daily POS Sales Posting and Reconciliation",
        }
    ]
