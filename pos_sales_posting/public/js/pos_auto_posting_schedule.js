/**
 * POS Auto Posting Schedule
 * Runs Process POS Sales Posting + POS Sales Posting Entry posting
 * automatically for every date in the selected range.
 */

frappe.ui.form.on("POS Auto Posting Schedule", {

    refresh(frm) {
        _render_buttons(frm);
        _render_progress(frm);
        _setup_realtime(frm);
    },

    onload(frm) {
        if (frm.is_new() && !frm.doc.naming_series) {
            frm.set_value("naming_series", "PAPS-.YYYY.-");
        }
        if (frm.is_new()) {
            const today = frappe.datetime.get_today();
            frm.set_value("from_date", today);
            frm.set_value("to_date", today);
        }
    },

    from_date(frm) { _update_date_count(frm); },
    to_date(frm)   { _update_date_count(frm); },
});


// ─── Buttons ──────────────────────────────────────────────────────────────────
function _render_buttons(frm) {
    frm.clear_custom_buttons();
    if (frm.is_new()) return;

    const s = frm.doc.status;

    if (["Draft", "Failed", "Partially Completed", "Cancelled"].includes(s)) {
        frm.add_custom_button(__("▶ Start Auto Posting"), () => _start(frm))
            .addClass("btn-primary");
    }

    if (["Queued", "Running"].includes(s)) {
        frm.add_custom_button(__("⟳ Refresh"), () => frm.reload_doc());
        frm.add_custom_button(__("✕ Cancel"), () => _cancel(frm))
            .addClass("btn-danger");
    }
}


// ─── Progress dashboard ────────────────────────────────────────────────────────
function _render_progress(frm) {
    frm.dashboard.reset();
    if (frm.is_new()) return;

    const doc = frm.doc;
    const total     = doc.total_dates || 0;
    const completed = doc.dates_completed || 0;
    const failed    = doc.dates_failed || 0;
    const remaining = Math.max(0, total - completed - failed);
    const pct       = total ? Math.round((completed / total) * 100) : 0;

    const status_colors = {
        Draft:              "var(--gray-500)",
        Queued:             "var(--yellow-500)",
        Running:            "var(--blue-500)",
        Completed:          "var(--green-500)",
        "Partially Completed": "var(--orange-400)",
        Failed:             "var(--red-500)",
        Cancelled:          "var(--gray-400)",
    };
    const sc = status_colors[doc.status] || "var(--gray-500)";

    const current_line = doc.current_date
        ? `<span style="font-size:12px;color:var(--text-muted);">
             ${__("Processing date")}: <b>${doc.current_date}</b>
           </span>`
        : "";

    const bar_color = failed > 0 && completed === 0
        ? "var(--red-500)"
        : failed > 0 ? "var(--orange-400)" : "var(--green-500)";

    const html = `
        <div style="padding:12px 0;">

            <!-- Status banner -->
            <div style="display:flex;align-items:center;gap:10px;margin-bottom:14px;
                        background:${sc}15;border-left:4px solid ${sc};
                        border-radius:0 8px 8px 0;padding:10px 16px;">
                <span style="width:10px;height:10px;border-radius:50%;
                             background:${sc};flex-shrink:0;"></span>
                <span style="font-weight:700;font-size:14px;color:${sc};">
                    ${__(doc.status)}
                </span>
                ${current_line}
            </div>

            <!-- Progress bar -->
            ${total ? `
            <div style="margin-bottom:14px;">
                <div style="display:flex;justify-content:space-between;
                            margin-bottom:4px;font-size:12px;">
                    <span>${__("Date Range")}: <b>${doc.from_date}</b>
                        → <b>${doc.to_date}</b></span>
                    <span style="font-weight:700;color:${bar_color};">
                        ${pct}% (${completed}/${total} dates)
                    </span>
                </div>
                <div style="background:var(--gray-200);border-radius:8px;
                            height:12px;overflow:hidden;">
                    <div style="width:${pct}%;background:${bar_color};height:100%;
                                border-radius:8px;transition:width 0.5s ease;"></div>
                </div>
            </div>

            <!-- KPI pills -->
            <div style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:14px;">
                ${_pill(__("Total Dates"), total,     "var(--gray-600)")}
                ${_pill(__("Completed"),   completed, "var(--green-500)")}
                ${_pill(__("Failed"),      failed,    failed > 0 ? "var(--red-500)" : "var(--gray-400)")}
                ${_pill(__("Remaining"),   remaining, "var(--blue-500)")}
            </div>` : ""}

            <!-- Log tail -->
            ${doc.log ? `
            <div style="background:var(--card-bg);border:1px solid var(--border-color);
                        border-radius:6px;padding:10px 12px;max-height:220px;
                        overflow-y:auto;font-family:monospace;font-size:11px;
                        line-height:1.6;color:var(--text-color);white-space:pre-wrap;">
${_esc(doc.log)}
            </div>` : ""}

        </div>`;

    frm.dashboard.add_section(html, __("Auto Posting Progress"));
}

function _pill(label, value, color) {
    return `
        <div style="background:var(--card-bg);border:1px solid var(--border-color);
                    border-top:3px solid ${color};border-radius:8px;
                    padding:8px 14px;min-width:100px;text-align:center;">
            <div style="font-size:11px;color:var(--text-muted);margin-bottom:2px;">
                ${label}</div>
            <div style="font-size:18px;font-weight:700;color:${color};">${value}</div>
        </div>`;
}

function _esc(s) {
    return (s || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
}


// ─── Date count helper ────────────────────────────────────────────────────────
function _update_date_count(frm) {
    const from = frm.doc.from_date;
    const to   = frm.doc.to_date;
    if (!from || !to) return;
    const days = frappe.datetime.get_day_diff(to, from) + 1;
    if (days < 1) {
        frappe.msgprint(__("To Date must be on or after From Date."), __("Validation"));
        return;
    }
    if (days > 90) {
        frappe.msgprint(__("Date range cannot exceed 90 days."), __("Validation"));
    }
    frm.set_df_property("from_date", "description",
        days === 1
            ? __("1 date selected")
            : __("{0} dates selected", [days])
    );
}


// ─── Actions ──────────────────────────────────────────────────────────────────
function _start(frm) {
    const from = frm.doc.from_date;
    const to   = frm.doc.to_date;
    const days = frappe.datetime.get_day_diff(to, from) + 1;

    frappe.confirm(
        __("Start auto posting for <b>{0}</b> date(s) from <b>{1}</b> to <b>{2}</b>?<br><br>"
         + "This will automatically:<br>"
         + "• Create a Process POS Sales Posting for each date<br>"
         + "• Wait for all stores to be processed<br>"
         + "• Post all POS Sales Posting Entries<br><br>"
         + "<b>This runs entirely in the background.</b>",
         [days, from, to]),
        () => {
            const go = () => frappe.call({
                method: "pos_sales_posting.api.auto_posting_api.start_auto_posting",
                args: { schedule_name: frm.doc.name },
                freeze: true,
                freeze_message: __("Queuing background job…"),
                callback(r) {
                    if (!r.exc) {
                        frappe.show_alert({
                            message: __("Auto posting job queued!"),
                            indicator: "green",
                        });
                        setTimeout(() => frm.reload_doc(), 1500);
                    }
                },
            });
            frm.is_dirty() ? frm.save().then(go) : go();
        }
    );
}

function _cancel(frm) {
    frappe.confirm(
        __("Cancel the running schedule?<br><br>"
         + "The current date will finish processing before stopping."),
        () => {
            frappe.call({
                method: "pos_sales_posting.api.auto_posting_api.cancel_auto_posting",
                args: { schedule_name: frm.doc.name },
                callback(r) {
                    if (!r.exc) {
                        frappe.show_alert({
                            message: __("Cancel requested."),
                            indicator: "orange",
                        });
                        frm.reload_doc();
                    }
                },
            });
        }
    );
}


// ─── Real-time polling ────────────────────────────────────────────────────────
function _setup_realtime(frm) {
    // Listen for server-push updates
    frappe.realtime.on("pos_auto_posting_update", (data) => {
        if (data.schedule_name === frm.doc.name) {
            frm.reload_doc();
        }
    });

    // Also fall back to polling every 10 s when running
    if (["Queued", "Running"].includes(frm.doc.status) && !frm.is_new()) {
        _start_polling(frm);
    }
}

function _start_polling(frm) {
    if (frm._auto_poll) return;
    frm._auto_poll = setInterval(() => {
        frappe.call({
            method: "pos_sales_posting.api.auto_posting_api.get_auto_posting_status",
            args: { schedule_name: frm.doc.name },
            callback(r) {
                if (!r.exc && r.message) {
                    const d = r.message;
                    // Update fields silently without full reload for smooth UX
                    frm.doc.status          = d.status;
                    frm.doc.current_date    = d.current_date;
                    frm.doc.total_dates     = d.total_dates;
                    frm.doc.dates_completed = d.dates_completed;
                    frm.doc.dates_failed    = d.dates_failed;
                    frm.doc.log             = d.log;
                    _render_progress(frm);
                    _render_buttons(frm);

                    if (!["Queued", "Running"].includes(d.status)) {
                        clearInterval(frm._auto_poll);
                        frm._auto_poll = null;
                        frm.reload_doc();   // full reload on completion
                    }
                }
            },
        });
    }, 10000);
}