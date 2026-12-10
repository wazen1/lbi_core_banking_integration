frappe.ui.form.on("T24 Account Mapping", {
	setup(frm) {
		frm.set_query("erpnext_account", () => ({ filters: { company: frm.doc.erpnext_company, is_group: 0 } }));
	},
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Validate Mapping"), () =>
			frm.call("validate_mapping").then(() => frm.reload_doc()));
		if (frm.doc.approval_status !== "Approved") {
			frm.add_custom_button(__("Approve"), () => frm.call("approve").then(() => frm.reload_doc()), __("Approval"));
		}
		if (frm.doc.approval_status !== "Rejected") {
			frm.add_custom_button(__("Reject"), () => frm.call("reject").then(() => frm.reload_doc()), __("Approval"));
		}
		const target = frm.doc.t24_target_type === "P&L Category" ? `P&L ${frm.doc.t24_category || ""}` : (frm.doc.t24_account || "");
		frm.dashboard.add_comment(`${frm.doc.erpnext_account} → ${target}`, "blue", true);
	},
});
