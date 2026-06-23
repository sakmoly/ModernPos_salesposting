frappe.listview_settings["POS Sales Posting Entry"] = {
    add_fields: ["store", "business_date", "status", "total_net_sales"],
    get_indicator(doc) {
        const map = {
            "Draft":     ["Draft",     "gray"],
            "Queue":     ["Queue",     "yellow"],
            "Running":   ["Running",   "blue"],
            "Posted":    ["Posted",    "green"],
            "Failed":    ["Failed",    "red"],
            "Cancelled": ["Cancelled", "gray"],
        };
        return map[doc.status] || [doc.status, "gray"];
    },
    formatters: {
        store(value) {
            // Strip any HTML tags from the warehouse name before displaying
            const div = document.createElement("div");
            div.innerHTML = value || "";
            return div.textContent || div.innerText || value || "";
        },
    },
};