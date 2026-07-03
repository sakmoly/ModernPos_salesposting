app_name = "pos_sales_posting"
app_title = "POS Sales Posting"
app_publisher = "Your Company"
app_description = "POS Sales Posting automation for ERPNext - manages daily store sales posting, POS closing entries, consolidated invoices, and journal entries."
app_email = "info@yourcompany.com"
app_license = "MIT"
app_version = "1.0.0"

# Includes in <head>
# ------------------
app_include_css = [
    "/assets/pos_sales_posting/css/pos_sales_posting.css",
]

app_include_js = [
    "/assets/pos_sales_posting/js/pos_sales_posting.js",
]

# DocType JS
# ----------
doctype_js = {
    "Process POS Sales Posting":    "public/js/process_pos_sales_posting.js",
    "POS Sales Posting Entry":      "public/js/pos_sales_posting_entry.js",
    "POS Auto Posting Schedule":    "public/js/pos_auto_posting_schedule.js",
}

# DocType List JS
doctype_list_js = {
    "Process POS Sales Posting": "public/js/process_pos_sales_posting_list.js",
    "POS Sales Posting Entry":   "public/js/pos_sales_posting_entry_list.js",
}

# Fixtures — synced automatically on install-app and migrate
# ----------------------------------------------------------
fixtures = [
    # Custom Fields (filtered by module so other apps are not affected)
    {
        "doctype": "Custom Field",
        "filters": [
            ["dt", "in", [
                "Warehouse",
                "POS Profile",
                "Mode of Payment",
                "POS Payment Method",
                "POS Opening Entry",
                "Sales Invoice",
                "Journal Entry",
            ]],
            ["module", "=", "POS Posting"],
        ],
    },
    # Sales Posting workspace
    {
        "doctype": "Workspace",
        "filters": [
            ["name", "=", "Sales Posting"],
        ],
    },
]

# Installation hooks
# ------------------
# Runs automatically at the end of:
#   bench --site <site> install-app pos_sales_posting
after_install = "pos_sales_posting.utils.install.create_custom_fields_for_app"

# Runs at the end of every:
#   bench --site <site> migrate
# Ensures new custom fields added in later versions are created on all sites.
after_migrate = "pos_sales_posting.utils.install.create_custom_fields_for_app"

# Scheduled Tasks
# ---------------
scheduler_events = {
    "cron": {
        # Clean up stale running jobs every 30 minutes
        "*/30 * * * *": [
            "pos_sales_posting.utils.scheduler.cleanup_stale_jobs"
        ]
    }
}

# Permissions
# -----------
has_permission = {
    "Process POS Sales Posting":  "pos_sales_posting.utils.permissions.has_permission",
    "POS Sales Posting Entry":    "pos_sales_posting.utils.permissions.has_permission",
    "POS Auto Posting Schedule":  "pos_sales_posting.utils.permissions.has_permission",
}

doc_events = {
    "Sales Invoice": {
        "before_cancel": "pos_sales_posting.overrides.sales_invoice.before_cancel",
    },
    "POS Closing Entry": {
        "on_submit": "pos_sales_posting.utils.posting_engine.on_closing_entry_submit",
    },
}