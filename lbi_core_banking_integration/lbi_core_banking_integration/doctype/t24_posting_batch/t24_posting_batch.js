frappe.ui.form.on("T24 Posting Batch", {
	refresh(frm) {
		frm.dashboard.add_comment(__("Local simulation only. Financial posting is disabled; nothing is sent to T24."), "orange", true);
		if (frm.is_new()) return;
		frm.add_custom_button(__("Run Dry Run"), () => frm.call("run_dry_run").then(() => frm.reload_doc()));
	},
});
