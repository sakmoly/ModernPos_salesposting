import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class POSSalesPostingEntry(Document):

    def validate(self):
        self._calculate_payment_summary()

    def before_save(self):
        self.total_net_sales = flt(self.total_sales) - flt(self.total_returns)
        self.total_net_vat = flt(self.total_vat) - flt(self.total_return_vat)

    def on_cancel(self):
        if self.status not in ("Posted", "Failed", "Cancelled"):
            frappe.throw(_("Only Posted or Failed entries can be cancelled."))
        self._cancel_posted_documents()

    def on_amend(self):
        """Reset status to Draft when amended."""
        self.status = "Draft"
        self.error_message = ""
        self.consolidated_sales_invoice = None
        self.consolidated_return_invoice = None
        self.deposit_journal_entry = None
        self.cash_movement_journal_entry = None
        self.commission_journal_entry = None
        self.pos_closing_entry = None

    def validate_before_amend(self):
        """Block amend if consolidated invoices already exist for this store/date."""
        existing_sinv = frappe.db.get_value(
            "Sales Invoice",
            {
                "is_consolidated": 1,
                "pos_profile": self.pos_profile,
                "posting_date": self.business_date,
                "docstatus": 1,
                "is_return": 0,
            },
            "name",
        )
        if existing_sinv:
            frappe.throw(
                _("Cannot amend. Consolidated Sales Invoice {0} already exists for {1} on {2}. "
                  "Cancel it first before re-posting.").format(
                    frappe.utils.get_link_to_form("Sales Invoice", existing_sinv),
                    self.store,
                    self.business_date,
                )
            )

    def _calculate_payment_summary(self):
        for row in self.payment_summary:
            row.difference = flt(row.actual_amount) - flt(row.expected_amount)
            row.commission_amount = (
                flt(row.actual_amount) * flt(row.bank_commission_percentage) / 100
            )

    def start_post(self):
        if self.status == "Posted":
            frappe.throw(_("This entry has already been posted."))
        if self.status in ("Queue", "Running"):
            frappe.throw(_("Posting is already in progress."))

        frappe.db.sql("""UPDATE `tabPOS Sales Posting Entry`
            SET status='Queue', error_message='' WHERE name=%s""", self.name)
        frappe.db.commit()

        frappe.enqueue(
            "pos_sales_posting.utils.posting_engine.post_entry",
            queue="long",
            timeout=3600,
            job_name=f"POS Post | {self.name}",
            entry_name=self.name,
        )

        frappe.msgprint(
            _("Posting job has been queued. Refresh to see status."),
            alert=True,
        )

    def cancel_posting(self):
        """Called from JS Cancel Posting button."""
        if self.status not in ("Posted", "Failed"):
            frappe.throw(_("Only Posted or Failed entries can be cancelled."))
        self._cancel_posted_documents()
        frappe.msgprint(_("POS Sales Posting Entry cancelled successfully."), alert=True)

    def _cancel_posted_documents(self):
        errors = []

        # 1. Cancel consolidated Sales Invoices
        # Set status to Cancelled first so the before_cancel hook allows it
        frappe.db.sql("""UPDATE `tabPOS Sales Posting Entry`
            SET status='Cancelled' WHERE name=%s""", self.name)
        frappe.db.commit()

        for field in ["consolidated_sales_invoice", "consolidated_return_invoice"]:
            inv_name = self.get(field)
            if not inv_name:
                continue
            try:
                inv = frappe.get_doc("Sales Invoice", inv_name)
                if inv.docstatus == 1:
                    inv.flags.ignore_links = True
                    inv.flags.ignore_permissions = True
                    inv.flags.ignore_pos_posting_check = True
                    inv.cancel()
                    frappe.db.commit()
            except Exception as e:
                errors.append(f"Sales Invoice {inv_name}: {e}")

        # 2. Cancel Journal Entries
        for field in ["deposit_journal_entry", "cash_movement_journal_entry",
                      "commission_journal_entry"]:
            je_name = self.get(field)
            if not je_name:
                continue
            try:
                je = frappe.get_doc("Journal Entry", je_name)
                if je.docstatus == 1:
                    je.flags.ignore_links = True
                    je.flags.ignore_permissions = True
                    je.cancel()
                    frappe.db.commit()
            except Exception as e:
                errors.append(f"Journal Entry {je_name}: {e}")

        # 3. Reset POS Invoice status
        pos_profiles = frappe.get_all(
            "POS Profile", filters={"warehouse": self.store}, pluck="name")
        if pos_profiles:
            placeholders = ", ".join(["%s"] * len(pos_profiles))
            frappe.db.sql(f"""
                UPDATE `tabPOS Invoice`
                SET status='Paid', consolidated_invoice=NULL
                WHERE pos_profile IN ({placeholders})
                    AND posting_date=%s AND is_return=0 AND docstatus=1
            """, tuple(pos_profiles) + (self.business_date,))
            frappe.db.sql(f"""
                UPDATE `tabPOS Invoice`
                SET status='Return', consolidated_invoice=NULL
                WHERE pos_profile IN ({placeholders})
                    AND posting_date=%s AND is_return=1 AND docstatus=1
            """, tuple(pos_profiles) + (self.business_date,))

        # 4. Reset POS Opening Entries to Open & update child table
        for row in self.opening_entries:
            try:
                frappe.db.set_value(
                    "POS Opening Entry", row.pos_opening_entry, "status", "Open")
                frappe.db.set_value(
                    "POS Sales Posting Opening Entry", row.name, "status", "Open")
            except Exception as e:
                errors.append(f"POS Opening Entry {row.pos_opening_entry}: {e}")

        # 5. Update this entry
        frappe.db.sql("""UPDATE `tabPOS Sales Posting Entry`
            SET status='Cancelled',
                consolidated_sales_invoice=NULL,
                consolidated_return_invoice=NULL,
                deposit_journal_entry=NULL,
                cash_movement_journal_entry=NULL,
                commission_journal_entry=NULL,
                pos_closing_entry=NULL,
                error_message=%s
            WHERE name=%s""",
            ("; ".join(errors) if errors else "", self.name))
        frappe.db.commit()

        if errors:
            frappe.log_error("\n".join(errors),
                f"POS Sales Posting Entry Cancel | {self.name}")
