frappe.ui.form.on("T24 Financial Reconciliation", {
	refresh(frm) {
		frm.dashboard.add_comment(__("Read-only check. Financial posting is disabled."), "orange", true);
		if (frm.is_new()) return;
		frm.add_custom_button(__("Run Reconciliation Check"), () =>
			frm.call("run_check").then(() => frm.reload_doc()));
		const colors = {"Fully Matched": "green", "Partially Matched": "orange", "No Matching Entries": "gray", "Not Checked": "gray"};
		frm.page.set_indicator(__(frm.doc.status), colors[frm.doc.status] || "red");
	},
});
