frappe.ui.form.on("T24 Category", {
	refresh(frm) {
		frm.add_custom_button(__("Sync Accounts for this Category"), () =>
			frappe.call({ method: "lbi_core_banking_integration.customers.sync_accounts_by_category", args: { category: frm.doc.name }, freeze: true })
				.then((r) => frappe.msgprint(`${r.message.status}: ${r.message.retrieved_records} ${__("retrieved")}, ${r.message.created_records} ${__("created")}, ${r.message.updated_records} ${__("updated")}` + (r.message.error_message ? "<br>" + frappe.utils.escape_html(r.message.error_message) : ""))));
	},
});
