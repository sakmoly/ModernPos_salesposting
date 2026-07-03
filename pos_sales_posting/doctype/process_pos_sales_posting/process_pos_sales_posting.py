import frappe
from frappe import _
from frappe.model.document import Document


class ProcessPOSSalesPosting(Document):

    def validate(self):
        if not self.business_date:
            frappe.throw(_("Business Date is required."))
        if not self.naming_series:
            from pos_sales_posting.constants import PROCESS_NAMING_SERIES

            self.naming_series = PROCESS_NAMING_SERIES

    def on_trash(self):
        """
        Allow deletion only if no entries are Posted/Queue/Running.
        Deletes Draft, Failed, Cancelled entries via SQL to bypass link validation.
        """
        entries = frappe.get_all(
            "POS Sales Posting Entry",
            filters={"process_pos_sales_posting": self.name},
            fields=["name", "status"],
        )

        blocked = [e for e in entries if e.status in ("Posted", "Queue", "Running")]
        if blocked:
            frappe.throw(
                _("Cannot delete. The following entries are Posted or in progress: {0}. "
                  "Please cancel them first.").format(
                    ", ".join([f"{e.name} ({e.status})" for e in blocked])
                )
            )

        # Delete child tables and entries via SQL to bypass Frappe link validation
        for e in entries:
            frappe.db.sql("DELETE FROM `tabPOS Sales Posting Payment Summary` WHERE parent=%s", e.name)
            frappe.db.sql("DELETE FROM `tabPOS Sales Posting Opening Entry` WHERE parent=%s", e.name)
            frappe.db.sql("DELETE FROM `tabPOS Sales Posting Entry` WHERE name=%s", e.name)

        # Delete store rows
        frappe.db.sql("DELETE FROM `tabProcess POS Sales Posting Store` WHERE parent=%s", self.name)
        frappe.db.commit()

    def start_process(self):
        self._validate_not_already_running()

        from pos_sales_posting.utils.warehouse import throw_if_no_posting_warehouses

        warehouses = throw_if_no_posting_warehouses()

        self.db_set("status", "Running", update_modified=False)
        frappe.db.delete("Process POS Sales Posting Store", {"parent": self.name})

        for wh in warehouses:
            row = frappe.get_doc({
                "doctype": "Process POS Sales Posting Store",
                "parent": self.name,
                "parenttype": "Process POS Sales Posting",
                "parentfield": "stores",
                "store": wh,
                "status": "Queue",
                "total_opening_entries": 0,
                "total_processed": 0,
                "total_pending": 0,
            })
            row.insert(ignore_permissions=True)

        for wh in warehouses:
            self._enqueue_store_job(wh)

        frappe.db.commit()
        frappe.msgprint(_("Processing started for {0} stores.").format(len(warehouses)), alert=True)

    def resume_process(self):
        stores = frappe.get_all(
            "Process POS Sales Posting Store",
            filters={"parent": self.name, "status": ["!=", "Completed"]},
            fields=["store", "status"],
        )
        if not stores:
            frappe.msgprint(_("All stores are already completed."), alert=True)
            return

        self.db_set("status", "Running", update_modified=False)

        for row in stores:
            frappe.db.set_value(
                "Process POS Sales Posting Store",
                {"parent": self.name, "store": row.store},
                "status", "Queue",
            )
            self._enqueue_store_job(row.store)

        frappe.db.commit()
        frappe.msgprint(_("Resumed processing for {0} stores.").format(len(stores)), alert=True)

    def close_process(self):
        pending = frappe.db.count(
            "Process POS Sales Posting Store",
            {"parent": self.name, "status": ["!=", "Completed"]},
        )
        status = "Completed" if not pending else "Partially Completed"
        self.db_set("status", status, update_modified=False)
        frappe.msgprint(_("Process closed with status: {0}").format(status))

    def reset_process(self):
        """Delete all Draft/Failed/Cancelled entries and re-queue all stores."""
        entries = frappe.get_all(
            "POS Sales Posting Entry",
            filters={"process_pos_sales_posting": self.name,
                     "status": ["in", ["Draft", "Failed", "Cancelled"]]},
            pluck="name",
        )
        for e in entries:
            frappe.db.sql("DELETE FROM `tabPOS Sales Posting Payment Summary` WHERE parent=%s", e)
            frappe.db.sql("DELETE FROM `tabPOS Sales Posting Opening Entry` WHERE parent=%s", e)
            frappe.db.sql("DELETE FROM `tabPOS Sales Posting Entry` WHERE name=%s", e)

        frappe.db.sql("""
            UPDATE `tabProcess POS Sales Posting Store`
            SET status='Queue', total_opening_entries=0,
                total_processed=0, total_pending=0,
                pos_sales_posting_entry=NULL, remarks=NULL
            WHERE parent=%s
        """, self.name)

        self.db_set("status", "Running", update_modified=False)
        frappe.db.commit()

        stores = frappe.get_all(
            "Process POS Sales Posting Store",
            filters={"parent": self.name},
            pluck="store",
        )
        for store in stores:
            self._enqueue_store_job(store)

        frappe.db.commit()
        frappe.msgprint(_("Reset complete. Re-processing {0} stores.").format(len(stores)), alert=True)

    def _enqueue_store_job(self, store):
        frappe.enqueue(
            "pos_sales_posting.utils.posting_engine.process_store",
            queue="long",
            timeout=3600,
            job_name=f"POS Sales Posting | {self.name} | {store}",
            process_name=self.name,
            store=store,
            business_date=str(self.business_date),
        )

    def _validate_not_already_running(self):
        if self.status == "Running":
            frappe.throw(_("Process is already running. Use 'Resume Process' to re-run failed stores."))

    def update_store_status(self, store, status, **kwargs):
        frappe.db.set_value(
            "Process POS Sales Posting Store",
            {"parent": self.name, "store": store},
            {"status": status, **kwargs},
        )
        total = frappe.db.count("Process POS Sales Posting Store", {"parent": self.name})
        completed = frappe.db.count("Process POS Sales Posting Store",
                                     {"parent": self.name, "status": "Completed"})
        running = frappe.db.count("Process POS Sales Posting Store",
                                   {"parent": self.name, "status": ["in", ["Queue", "Running"]]})
        if completed == total:
            self.db_set("status", "Completed", update_modified=False)
        elif running > 0:
            self.db_set("status", "Running", update_modified=False)
        frappe.db.commit()
