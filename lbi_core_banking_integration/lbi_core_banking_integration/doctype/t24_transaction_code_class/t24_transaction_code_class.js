frappe.ui.form.on("T24 Transaction Code Class", {
	refresh(frm) {
		if (frm.is_new()) return;
		const call = (m) => frm.call(m).then(() => frm.reload_doc());
		if (frm.doc.verification_status !== "Verified") frm.add_custom_button(__("Verify"), () => call("verify"), __("Review"));
		if (frm.doc.approval_status !== "Approved") frm.add_custom_button(__("Approve"), () => call("approve"), __("Review"));
		if (frm.doc.approval_status !== "Rejected") frm.add_custom_button(__("Reject"), () => call("reject"), __("Review"));
		frm.dashboard.add_comment(__("Nothing is classified until this record is verified and approved by a different user."), "orange", true);
	},
});
