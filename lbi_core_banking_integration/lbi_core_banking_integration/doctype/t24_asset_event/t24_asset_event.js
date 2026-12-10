frappe.ui.form.on("T24 Asset Event", {
	refresh(frm) {
		frm.dashboard.add_comment(__("Local integration record. Financial posting is disabled; nothing was sent to T24."), "orange", true);
		if (frm.is_new()) return;
		const call = (m) => frappe.call({ method: "lbi_core_banking_integration.asset_integration." + m, args: { event: frm.doc.name }, freeze: true }).then(() => frm.reload_doc());
		frm.add_custom_button(__("Re-process"), () => call("reprocess_event"));
		frm.add_custom_button(__("Mark Ready for Review"), () => call("mark_ready"));
		frm.add_custom_button(__("Request Posting"), () => call("request_posting"));
		if (frm.doc.posting_batch) frm.add_custom_button(__("Open Posting Batch"), () => frappe.set_route("Form", "T24 Posting Batch", frm.doc.posting_batch));
	},
});
