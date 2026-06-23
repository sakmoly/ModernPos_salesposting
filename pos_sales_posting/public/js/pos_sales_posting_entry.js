/**
 * POS Sales Posting Entry
 * Allows account users to review, adjust payment actuals, and trigger posting.
 *
 * CHANGE 1: Commission preview calculation in _recalculate_row now includes
 *           commission_fixed_amount per transaction alongside the percentage.
 *           Note: client-side preview uses total actual_amount (not per-swipe)
 *           as an approximation; the authoritative per-swipe calculation runs
 *           server-side in posting_engine._get_commission_for_mode().
 */

frappe.ui.form.on("POS Sales Posting Entry", {
    // ----------------------------------------------------------------
    // Lifecycle
    // ----------------------------------------------------------------
    refresh(frm) {
        _set_readonly_fields(frm);
        _render_action_buttons(frm);
        _render_summary_dashboard(frm);
        _setup_realtime(frm);
        _add_quick_links(frm);
    },

    onload(frm) {
        // Make actual_amount editable only when status is Draft
        frm.fields_dict["payment_summary"].grid.update_docfield_property(
            "actual_amount",
            "read_only",
            frm.doc.status !== "Draft" ? 1 : 0
        );
    },

    // ----------------------------------------------------------------
    // Field events
    // ----------------------------------------------------------------
    "payment_summary_actual_amount"(frm, cdt, cdn) {
        _recalculate_row(frm, cdt, cdn);
    },
});

frappe.ui.form.on("POS Sales Posting Payment Summary", {
    actual_amount(frm, cdt, cdn) {
        _recalculate_row(frm, cdt, cdn);
    },
});

// ----------------------------------------------------------------
// UI helpers
// ----------------------------------------------------------------
function _set_readonly_fields(frm) {
    const is_draft = frm.doc.status === "Draft";
    // Only actual_amount is editable in Draft state
    frm.fields_dict["payment_summary"].grid.update_docfield_property(
        "actual_amount", "read_only", is_draft ? 0 : 1
    );
}

function _render_action_buttons(frm) {
    frm.clear_custom_buttons();

    if (frm.is_new()) return;

    const s = frm.doc.status;

    if (s === "Draft") {
        frm.add_custom_button(__("▶ Start Post"), () => _start_post(frm))
            .addClass("btn-primary");
    }

    if (s === "Failed") {
        frm.add_custom_button(__("⟳ Retry Post"), () => _start_post(frm))
            .addClass("btn-danger");
    }

    if (["Posted", "Failed"].includes(s)) {
        frm.add_custom_button(__("✕ Cancel Posting"), () => _cancel_posting(frm))
            .addClass("btn-danger");
    }

    if (s === "Cancelled") {
        frm.add_custom_button(__("↺ Amend & Re-post"), () => _amend_posting(frm))
            .addClass("btn-warning");
    }

    if (s === "Running") {
        frm.add_custom_button(__("⟳ Refresh"), () => frm.reload_doc());
    }

    // Quick navigation
    if (frm.doc.pos_closing_entry) {
        frm.add_custom_button(__("POS Closing Entry"), () =>
            frappe.set_route("Form", "POS Closing Entry", frm.doc.pos_closing_entry)
        , __("View"));
    }
    if (frm.doc.consolidated_sales_invoice) {
        frm.add_custom_button(__("Sales Invoice"), () =>
            frappe.set_route("Form", "Sales Invoice", frm.doc.consolidated_sales_invoice)
        , __("View"));
    }
    if (frm.doc.consolidated_return_invoice) {
        frm.add_custom_button(__("Return Invoice"), () =>
            frappe.set_route("Form", "Sales Invoice", frm.doc.consolidated_return_invoice)
        , __("View"));
    }
    if (frm.doc.deposit_journal_entry) {
        frm.add_custom_button(__("Deposit JE"), () =>
            frappe.set_route("Form", "Journal Entry", frm.doc.deposit_journal_entry)
        , __("View"));
    }
    if (frm.doc.commission_journal_entry) {
        frm.add_custom_button(__("Commission JE"), () =>
            frappe.set_route("Form", "Journal Entry", frm.doc.commission_journal_entry)
        , __("View"));
    }
}

function _render_summary_dashboard(frm) {
    frm.dashboard.reset();

    if (frm.is_new()) return;

    const doc = frm.doc;

    // Compute total actual vs expected
    let total_expected = 0, total_actual = 0, total_commission = 0;
    (doc.payment_summary || []).forEach(r => {
        total_expected += flt(r.expected_amount);
        total_actual += flt(r.actual_amount);
        total_commission += flt(r.commission_amount);
    });
    const diff = total_actual - total_expected;
    const diff_color = diff === 0 ? "var(--green-500)" : diff > 0 ? "var(--blue-500)" : "var(--red-500)";
    const diff_label = diff > 0 ? `+${format_currency(diff)}` : format_currency(diff);

    const status_colors = {
        "Draft": "var(--gray-500)",
        "Queue": "var(--yellow-500)",
        "Running": "var(--blue-500)",
        "Posted": "var(--green-500)",
        "Failed": "var(--red-500)",
    };
    const sc = status_colors[doc.status] || "var(--gray-500)";

    const html = `
        <div style="padding: 12px 0;">

            <!-- Status banner -->
            <div style="display:flex; align-items:center; gap:10px; margin-bottom:16px;
                        background:${sc}15; border-left:4px solid ${sc}; border-radius:0 8px 8px 0;
                        padding:10px 16px;">
                <span style="width:10px;height:10px;border-radius:50%;background:${sc};flex-shrink:0;"></span>
                <span style="font-weight:700; font-size:14px; color:${sc};">${__(doc.status)}</span>
                ${doc.error_message ? `<span style="font-size:12px; color:var(--red-500); margin-left:8px;">
                    ⚠ ${doc.error_message}</span>` : ""}
            </div>

            <!-- KPI cards -->
            <div style="display:grid; grid-template-columns:repeat(auto-fill,minmax(180px,1fr)); gap:12px; margin-bottom:16px;">
                ${_kpi_card(__("Net Sales"), format_currency(doc.total_net_sales), "var(--green-600)")}
                ${_kpi_card(__("Net VAT"), format_currency(doc.total_net_vat), "var(--blue-600)")}
                ${_kpi_card(__("Invoices"), `${doc.count_sales_invoices || 0} / ${doc.count_return_invoices || 0} Ret`, "var(--purple-500)")}
                ${_kpi_card(__("Total Expected"), format_currency(total_expected), "var(--gray-600)")}
                ${_kpi_card(__("Total Actual"), format_currency(total_actual), "var(--blue-600)")}
                ${_kpi_card(__("Difference"), diff_label, diff_color)}
                ${_kpi_card(__("Total Commission"), format_currency(total_commission), "var(--orange-500)")}
            </div>

            <!-- Cash flow row -->
            <div style="display:flex; gap:12px; flex-wrap:wrap; padding:12px;
                        background:var(--card-bg); border:1px solid var(--border-color); border-radius:8px;">
                <span style="font-weight:600; font-size:12px; color:var(--text-muted); margin-right:4px;">${__("Cash Flow")}:</span>
                ${_cash_badge(__("Opening"), doc.opening_amount)}
                ${_cash_badge(__("Cash In"), doc.cash_in)}
                ${_cash_badge(__("Cash Out"), doc.cash_out)}
                ${_cash_badge(__("Deposit"), doc.deposit)}
                ${_cash_badge(__("Closing"), doc.closing_amount)}
            </div>
        </div>`;

    frm.dashboard.add_section(html, __("Posting Summary"));
}

function _kpi_card(label, value, color) {
    return `
        <div style="background:var(--card-bg); border:1px solid var(--border-color);
                    border-top:3px solid ${color}; border-radius:8px; padding:12px 14px;">
            <div style="font-size:11px; color:var(--text-muted); margin-bottom:4px;">${label}</div>
            <div style="font-size:16px; font-weight:700; color:${color};">${value}</div>
        </div>`;
}

function _cash_badge(label, amount) {
    return `
        <span style="display:inline-flex; flex-direction:column; align-items:center;
                     background:var(--bg-color); border:1px solid var(--border-color);
                     border-radius:6px; padding:4px 10px; font-size:11px;">
            <span style="color:var(--text-muted);">${label}</span>
            <span style="font-weight:600;">${format_currency(amount || 0)}</span>
        </span>`;
}

function _add_quick_links(frm) {
    // Add links under the form header
    if (frm.doc.process_pos_sales_posting) {
        frm.add_custom_button(__("← Back to Process"), () =>
            frappe.set_route("Form", "Process POS Sales Posting", frm.doc.process_pos_sales_posting)
        );
    }
}

// ----------------------------------------------------------------
// Row calculations
// ----------------------------------------------------------------
function _recalculate_row(frm, cdt, cdn) {
    const row = locals[cdt][cdn];
    const diff = flt(row.actual_amount) - flt(row.expected_amount);

    /*
     * CHANGE 1: Client-side commission preview includes fixed amount.
     *
     * This is an approximation using the total actual_amount as if it were
     * a single transaction. The authoritative per-swipe calculation runs
     * server-side in posting_engine._get_commission_for_mode().
     *
     * Formula (mirrors server-side _calculate_commission_per_transaction):
     *   pct_part = actual_amount * (commission_percentage / 100)
     *   raw      = pct_part + commission_fixed_amount
     *   capped   = commission_cap > 0 ? min(raw, commission_cap) : raw
     */
    const pct = flt(row.bank_commission_percentage);
    const fixed = flt(row.commission_fixed_amount);
    const cap = flt(row.commission_cap);
    const actual = flt(row.actual_amount);

    let commission = 0;
    if (actual > 0 && (pct || fixed)) {
        const pct_part = actual * pct / 100;
        const raw = pct_part + fixed;
        commission = (cap > 0) ? Math.min(raw, cap) : raw;
        commission = Math.round(commission * 100) / 100;
    }

    frappe.model.set_value(cdt, cdn, "difference", diff);
    frappe.model.set_value(cdt, cdn, "commission_amount", commission);
    frm.refresh_field("payment_summary");
    _render_summary_dashboard(frm);
}

// ----------------------------------------------------------------
// Posting
// ----------------------------------------------------------------
function _start_post(frm) {
    frappe.confirm(
        __("Post this entry for <b>{0}</b>? This will create ERPNext accounting documents.", [frm.doc.store]),
        () => {
            frappe.call({
                method: "pos_sales_posting.api.api.start_post",
                args: { entry_name: frm.doc.name },
                freeze: true,
                freeze_message: __("Queuing posting job…"),
                callback(r) {
                    if (!r.exc) {
                        frappe.show_alert({ message: __("Posting job queued!"), indicator: "green" });
                        setTimeout(() => frm.reload_doc(), 2000);
                    } else {
                        frappe.msgprint(__("Error: ") + (r.exc || "Unknown error"));
                    }
                },
            });
        }
    );
}

// ----------------------------------------------------------------
// Real-time polling while running
// ----------------------------------------------------------------
function _setup_realtime(frm) {
    if (["Queue", "Running"].includes(frm.doc.status) && !frm.is_new()) {
        _start_polling(frm);
    }
}

function _start_polling(frm) {
    if (frm._poll_interval) return;
    frm._poll_interval = setInterval(() => {
        frappe.db.get_value("POS Sales Posting Entry", frm.doc.name, "status", (data) => {
            if (data && data.status !== frm.doc.status) {
                frm.reload_doc();
                if (!["Queue", "Running"].includes(data.status)) {
                    clearInterval(frm._poll_interval);
                    frm._poll_interval = null;
                }
            }
        });
    }, 4000);
}

// ----------------------------------------------------------------
// Utility
// ----------------------------------------------------------------
function format_currency(value) {
    return frappe.format(value || 0, { fieldtype: "Currency" });
}

function flt(val) {
    return parseFloat(val) || 0;
}

function _cancel_posting(frm) {
    frappe.confirm(
        __("Cancel this posting? This will:<br><br>"
            + "• Cancel consolidated Sales Invoices<br>"
            + "• Cancel Journal Entries<br>"
            + "• Reset POS Invoice status to Paid/Return<br>"
            + "• Reset POS Opening Entry status to Open<br><br>"
            + "<b>This action cannot be undone.</b>"),
        () => {
            frappe.call({
                method: "pos_sales_posting.api.api.cancel_posting",
                args: { entry_name: frm.doc.name },
                freeze: true,
                freeze_message: __("Cancelling posting…"),
                callback(r) {
                    if (!r.exc) {
                        frappe.show_alert({
                            message: __("Posting cancelled successfully."),
                            indicator: "red"
                        });
                        frm.reload_doc();
                    }
                },
            });
        }
    );
}

function _amend_posting(frm) {
    frappe.confirm(
        __("Re-post this cancelled entry? It will be reset to Draft."),
        () => {
            frappe.call({
                method: "pos_sales_posting.api.api.amend_posting",
                args: { entry_name: frm.doc.name },
                freeze: true,
                freeze_message: __("Resetting entry…"),
                callback(r) {
                    if (!r.exc) {
                        frappe.show_alert({
                            message: __("Entry reset to Draft. You can now Start Post."),
                            indicator: "blue"
                        });
                        frm.reload_doc();
                    }
                },
            });
        }
    );
}
