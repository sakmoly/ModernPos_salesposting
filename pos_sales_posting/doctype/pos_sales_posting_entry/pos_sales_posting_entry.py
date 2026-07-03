import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class POSSalesPostingEntry(Document):

    def validate(self):
        if not self.naming_series:
            from pos_sales_posting.constants import ENTRY_NAMING_SERIES

            self.naming_series = ENTRY_NAMING_SERIES
        if not self.default_customer and self.pos_profile:
            self.default_customer = frappe.db.get_value(
                "POS Profile", self.pos_profile, "custom_default_customer"
            )
        if not self.default_customer:
            frappe.throw(_("Default Customer is required for posting."))
        self._calculate_payment_summary()

    def before_save(self):
        self.total_net_sales = flt(self.total_sales) - flt(self.total_returns)
        self.total_net_vat = flt(self.total_vat) - flt(self.total_return_vat)

    def on_cancel(self):
        if self.status not in ("Posted", "Failed"):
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
        """Block amend only if another Posted entry still owns consolidated invoices."""
        posted_entry = frappe.db.get_value(
            "POS Sales Posting Entry",
            {
                "store": self.store,
                "business_date": self.business_date,
                "status": "Posted",
                "name": ["!=", self.name],
            },
            "name",
        )
        if posted_entry:
            frappe.throw(
                _("Cannot amend. POS Sales Posting Entry {0} is already Posted for {1} on {2}. "
                  "Cancel that entry first.").format(
                    frappe.utils.get_link_to_form("POS Sales Posting Entry", posted_entry),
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
        if self.status == "Running":
            frappe.throw(_("Posting is already in progress. Refresh the page and try again."))

        from pos_sales_posting.utils.posting_engine import post_entry

        post_entry(self.name)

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

        # 3. Cancel orphan consolidated invoices from failed post attempts
        from pos_sales_posting.utils.posting_engine import (
            cancel_orphan_consolidated_invoices_for_entry,
            reset_pos_invoices_for_entry,
        )

        cancel_orphan_consolidated_invoices_for_entry(self)
        reset_pos_invoices_for_entry(self)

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
