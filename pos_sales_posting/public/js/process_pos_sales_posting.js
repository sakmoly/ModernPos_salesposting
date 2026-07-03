frappe.ui.form.on("Process POS Sales Posting", {
    refresh(frm) {
        frm._polling = false;
        frm._poll_interval = null;
        frm.set_df_property("stores", "read_only", 1);
        if (!frm.doc.naming_series) {
            frm.set_value("naming_series", "PSP-.YYYY.-");
        }
        _render_action_buttons(frm);
        _render_progress_dashboard(frm);
        _setup_realtime(frm);
    },
    onload(frm) {
        if (!frm.doc.naming_series) {
            frm.set_value("naming_series", "PSP-.YYYY.-");
        }
        if (frm.is_new()) {
            frm.set_value("business_date", frappe.datetime.get_today());
        }
    },
});

function _render_action_buttons(frm) {
    frm.clear_custom_buttons();
    const s = frm.doc.status;

    if (frm.is_new() || s === "Queued") {
        frm.add_custom_button(__("▶ Start Process"), () => _start_process(frm))
            .addClass("btn-primary");
    }

    if (!frm.is_new() && ["Partially Completed", "Running"].includes(s)) {
        const has_incomplete = (frm.doc.stores || []).some(r => r.status !== "Completed");
        if (has_incomplete) {
            frm.add_custom_button(__("⟳ Resume Process"), () => _resume_process(frm), __("Actions"))
                .addClass("btn-warning");
        }
    }

    if (!frm.is_new() && s !== "Queued") {
        frm.add_custom_button(__("↺ Reset & Re-run"), () => _reset_process(frm), __("Actions"));
        frm.add_custom_button(__("✕ Close Process"), () => _close_process(frm), __("Actions"));
    }

    if (!frm.is_new() && s === "Running") {
        frm.add_custom_button(__("⟳ Refresh"), () => frm.reload_doc());
    }
}

function _render_progress_dashboard(frm) {
    frm.dashboard.reset();
    const stores = frm.doc.stores || [];
    if (!stores.length) return;

    const total = stores.length;
    const completed = stores.filter(r => r.status === "Completed").length;
    const failed = stores.filter(r => r.status === "Failed").length;
    const pending = stores.filter(r => r.status === "Pending").length;
    const running = stores.filter(r => r.status === "Running").length;
    const queued = stores.filter(r => r.status === "Queue").length;
    const pct = total ? Math.round((completed / total) * 100) : 0;

    const status_color = {
        "Completed": "var(--green-500)", "Running": "var(--blue-500)",
        "Failed": "var(--red-500)", "Pending": "var(--orange-400)", "Queue": "var(--gray-400)",
    };

    const html = `
        <div style="padding:16px 0 8px;">
            <div style="display:flex;justify-content:space-between;margin-bottom:4px;">
                <span style="font-weight:600;font-size:13px;">${__("Overall Progress")}</span>
                <span style="font-weight:700;color:var(--primary);">${pct}% (${completed}/${total} stores)</span>
            </div>
            <div style="background:var(--gray-200);border-radius:8px;height:10px;overflow:hidden;margin-bottom:12px;">
                <div style="width:${pct}%;background:var(--primary);height:100%;border-radius:8px;transition:width 0.5s ease;"></div>
            </div>
            <div style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:16px;">
                ${_pill(__("Completed"), completed, "var(--green-500)")}
                ${_pill(__("Running"), running, "var(--blue-500)")}
                ${_pill(__("Queued"), queued, "var(--gray-500)")}
                ${_pill(__("Pending"), pending, "var(--orange-400)")}
                ${_pill(__("Failed"), failed, "var(--red-500)")}
            </div>
            <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:10px;">
                ${stores.map(r => _store_card(r, status_color)).join("")}
            </div>
        </div>`;

    frm.dashboard.add_section(html, __("Store Processing Status"));
}

function _pill(label, count, color) {
    return `<div style="display:flex;align-items:center;gap:6px;background:var(--card-bg);
        border:1px solid var(--border-color);border-radius:20px;padding:4px 12px;">
        <span style="width:8px;height:8px;border-radius:50%;background:${color};flex-shrink:0;"></span>
        <span style="font-size:12px;font-weight:600;">${count}</span>
        <span style="font-size:12px;color:var(--text-muted);">${label}</span>
    </div>`;
}

function _store_card(row, status_color) {
    const color = status_color[row.status] || "var(--gray-400)";
    const entry_link = row.pos_sales_posting_entry
        ? `<a href="/app/pos-sales-posting-entry/${row.pos_sales_posting_entry}"
              style="font-size:11px;color:var(--primary);">${row.pos_sales_posting_entry}</a>`
        : `<span style="font-size:11px;color:var(--text-muted);">—</span>`;
    return `
        <div style="background:var(--card-bg);border:1px solid var(--border-color);
            border-left:4px solid ${color};border-radius:8px;padding:12px 14px;">
            <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px;">
                <span style="font-weight:600;font-size:13px;overflow:hidden;text-overflow:ellipsis;
                    white-space:nowrap;max-width:170px;" title="${row.store}">${(row.store || '').replace(/<[^>]*>/g, '')}</span>
                <span style="background:${color}20;color:${color};border-radius:12px;
                    padding:2px 10px;font-size:11px;font-weight:700;">${__(row.status)}</span>
            </div>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:4px 8px;font-size:12px;color:var(--text-muted);">
                <span>${__("Entries")}: <b>${row.total_opening_entries || 0}</b></span>
                <span>${__("Processed")}: <b>${row.total_processed || 0}</b></span>
                <span>${__("Pending")}: <b>${row.total_pending || 0}</b></span>
                <span>${__("Entry")}: ${entry_link}</span>
            </div>
            ${row.remarks ? `<div style="margin-top:6px;font-size:11px;color:var(--red-500);
                white-space:nowrap;overflow:hidden;text-overflow:ellipsis;" title="${row.remarks}">
                ⚠ ${row.remarks}</div>` : ""}
        </div>`;
}

function _setup_realtime(frm) {
    frappe.realtime.on("pos_sales_posting_update", (data) => {
        if (data.process_name === frm.doc.name) frm.reload_doc();
    });
}

function _start_process(frm) {
    const go = () => frappe.call({
        method: "pos_sales_posting.api.api.start_process",
        args: { process_name: frm.doc.name },
        freeze: true, freeze_message: __("Starting process…"),
        callback(r) {
            if (!r.exc) { frappe.show_alert({message: __("Process started!"), indicator: "green"}); frm.reload_doc(); }
        },
    });
    if (frm.is_dirty()) { frm.save().then(go); } else { go(); }
}

function _resume_process(frm) {
    frappe.confirm(__("Re-queue all incomplete stores?"), () => {
        frappe.call({
            method: "pos_sales_posting.api.api.resume_process",
            args: { process_name: frm.doc.name },
            freeze: true, freeze_message: __("Resuming…"),
            callback(r) {
                if (!r.exc) { frappe.show_alert({message: __("Resumed!"), indicator: "orange"}); frm.reload_doc(); }
            },
        });
    });
}

function _reset_process(frm) {
    frappe.confirm(
        __("This will delete all Draft POS Sales Posting Entries and re-run all stores. Continue?"),
        () => {
            frappe.call({
                method: "pos_sales_posting.api.api.reset_process",
                args: { process_name: frm.doc.name },
                freeze: true, freeze_message: __("Resetting…"),
                callback(r) {
                    if (!r.exc) { frappe.show_alert({message: __("Reset and re-running!"), indicator: "blue"}); frm.reload_doc(); }
                },
            });
        }
    );
}

function _close_process(frm) {
    frappe.confirm(__("Close this process? Incomplete stores will be marked Partially Completed."), () => {
        frappe.call({
            method: "pos_sales_posting.api.api.close_process",
            args: { process_name: frm.doc.name },
            callback(r) {
                if (!r.exc) { frappe.show_alert({message: __("Process closed."), indicator: "blue"}); frm.reload_doc(); }
            },
        });
    });
}
