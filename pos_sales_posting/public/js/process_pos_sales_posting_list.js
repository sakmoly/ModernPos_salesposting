frappe.listview_settings["Process POS Sales Posting"] = {
    add_fields: ["business_date", "status"],
    get_indicator(doc) {
        const map = {
            "Queued":             ["Queued",             "gray"],
            "Running":            ["Running",            "blue"],
            "Completed":          ["Completed",          "green"],
            "Partially Completed":["Partially Completed","orange"],
            "Closed":             ["Closed",             "darkgrey"],
        };
        return map[doc.status] || [doc.status, "gray"];
    },
    button: {
        show(doc) { return doc.status === "Queued"; },
        get_label() { return __("Start"); },
        get_description(doc) {
            return __("Start POS Sales Posting for {0}", [doc.business_date]);
        },
        action(doc) {
            frappe.call({
                method: "pos_sales_posting.api.api.start_process",
                args: { process_name: doc.name },
                callback() {
                    cur_list.refresh();
                },
            });
        },
    },
};
