/**
 * POS Sales Posting — Global app JS
 * Loaded on every page for app-wide enhancements.
 */

frappe.provide("pos_sales_posting");

pos_sales_posting = {
    version: "1.0.0",

    /**
     * Format a number as SAR currency.
     */
    format_sar(value) {
        return frappe.format(value || 0, { fieldtype: "Currency" });
    },

    /**
     * Show a colored toast for posting job status updates.
     */
    notify_job_status(status, message) {
        const indicators = {
            "Posted": "green",
            "Failed": "red",
            "Running": "blue",
            "Queue": "yellow",
        };
        frappe.show_alert({
            message: message || __("Job status: {0}", [status]),
            indicator: indicators[status] || "gray",
        }, 6);
    },
};
