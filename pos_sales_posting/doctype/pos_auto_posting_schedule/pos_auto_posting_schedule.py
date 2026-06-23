import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate, date_diff


class POSAutoPostingSchedule(Document):

    def validate(self):
        if self.from_date and self.to_date:
            if getdate(self.from_date) > getdate(self.to_date):
                frappe.throw(_("From Date cannot be after To Date."))
            days = date_diff(self.to_date, self.from_date) + 1
            if days > 90:
                frappe.throw(_("Date range cannot exceed 90 days."))

    def start(self):
        if self.status in ("Queued", "Running"):
            frappe.throw(_("This schedule is already running."))

        days = date_diff(self.to_date, self.from_date) + 1
        self.db_set("status",          "Queued",  update_modified=False)
        self.db_set("total_dates",     days,      update_modified=False)
        self.db_set("dates_completed", 0,         update_modified=False)
        self.db_set("dates_failed",    0,         update_modified=False)
        self.db_set("log",             "",        update_modified=False)
        frappe.db.commit()

        # Use "short" queue for the coordinator so it never competes
        # with the "long"-queue post_entry / process_store jobs it waits on.
        frappe.enqueue(
            "pos_sales_posting.utils.auto_posting.run_auto_posting_schedule",
            queue="short",          # <── coordinator on short queue
            timeout=86400,          # 24 h ceiling for a 90-day run
            job_name=f"POS Auto Posting | {self.name}",
            schedule_name=self.name,
            enqueue_after_commit=True,
        )

        frappe.msgprint(
            _("Auto posting schedule queued. It will run in the background."),
            alert=True,
        )