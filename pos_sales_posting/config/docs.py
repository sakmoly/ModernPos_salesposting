from frappe import _


def get_data():
    return [
        {
            "label": _("POS Sales Posting"),
            "items": [
                {
                    "type": "doctype",
                    "name": "Process POS Sales Posting",
                    "label": _("Process POS Sales Posting"),
                    "description": _("Initiate and manage daily POS sales posting across all stores"),
                },
                {
                    "type": "doctype",
                    "name": "POS Sales Posting Entry",
                    "label": _("POS Sales Posting Entry"),
                    "description": _("Review, adjust, and post daily sales for a store"),
                },
            ],
        },
        {
            "label": _("Reports"),
            "items": [
                {
                    "type": "report",
                    "name": "POS Sales Posting Summary",
                    "doctype": "POS Sales Posting Entry",
                    "is_query_report": True,
                }
            ],
        },
    ]
