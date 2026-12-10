frappe.ui.form.on("T24 Accounting Event", {
	refresh(frm) {
		frm.dashboard.add_comment(__("Local integration record. Financial posting is disabled; nothing was sent to T24."), "orange", true);
		if (frm.is_new()) return;
		frm.add_custom_button(__("Reprocess Integration"), () => frappe.call({ method: "lbi_core_banking_integration.accounting_engine.reprocess_event", args: { event: frm.doc.name }, freeze: true }).then(() => frm.reload_doc()));
		if (frm.doc.source_doctype === "Journal Entry") frm.add_custom_button(__("Open Journal Entry"), () => frappe.set_route("Form", "Journal Entry", frm.doc.source_name));
		if (frm.doc.posting_batch) frm.add_custom_button(__("Open Posting Batch"), () => frappe.set_route("Form", "T24 Posting Batch", frm.doc.posting_batch));
	},
});
