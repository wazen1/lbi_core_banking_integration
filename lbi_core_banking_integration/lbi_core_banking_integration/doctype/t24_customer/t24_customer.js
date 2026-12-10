frappe.ui.form.on("T24 Customer", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Customer Dashboard"), () => frappe.set_route("customer-dashboard", frm.doc.name));
		frm.add_custom_button(__("Customer 360"), () => frappe.set_route("customer-360", frm.doc.name));
		frm.add_custom_button(__("Refresh Customer"), () => frappe.call({ method: "lbi_core_banking_integration.customers.sync_customer",
			args: { cif: frm.doc.customer_id, connection: frm.doc.connection }, freeze: true, freeze_message: __("Refreshing from T24...") }).then((r) => {
			const m = r.message || {};
			frappe.msgprint({ title: __("Refresh Customer"), indicator: m.status === "Success" ? "green" : "orange",
				message: `${m.status}: ${(m.steps || []).map((x) => `${__(x.step)} ${x.status}`).join(", ")}` + (m.error_message ? "<br><small>" + frappe.utils.escape_html(m.error_message) + "</small>" : "") });
			frm.reload_doc();
		}), __("Synchronize"));
		frm.add_custom_button(__("Sync Customer Accounts"), () => frappe.call({ method: "lbi_core_banking_integration.customers.sync_customer_accounts",
			args: { cif: frm.doc.customer_id, connection: frm.doc.connection }, freeze: true }).then((r) => { frappe.msgprint(`${r.message.status}: ${r.message.retrieved_records} ${__("retrieved")}, ${r.message.created_records} ${__("created")}, ${r.message.updated_records} ${__("updated")}`); frm.reload_doc(); }), __("Synchronize"));
		frm.add_custom_button(__("Link to ERPNext Customer"), () => {
			frappe.prompt([{ fieldname: "c", label: __("ERPNext Customer"), fieldtype: "Link", options: "Customer", reqd: 1 }],
				(v) => frappe.call({ method: "lbi_core_banking_integration.api.link_customer",
					args: { t24_customer: frm.doc.name, erpnext_customer: v.c } }).then(() => frm.reload_doc()),
				__("Link to ERPNext Customer"));
		}, __("Actions"));
		frm.add_custom_button(__("Link to CRM"), () => {
			frappe.prompt([
				{ fieldname: "t", label: __("CRM Record Type"), fieldtype: "Select", options: "Lead\nProspect\nOpportunity", default: "Lead", reqd: 1 },
				{ fieldname: "r", label: __("CRM Record"), fieldtype: "Dynamic Link", options: "t", reqd: 1 }],
				(v) => frappe.call({ method: "lbi_core_banking_integration.api.link_crm",
					args: { t24_customer: frm.doc.name, crm_type: v.t, crm_record: v.r } }).then(() => frm.reload_doc()),
				__("Link to CRM"));
		}, __("Actions"));
	},
});
