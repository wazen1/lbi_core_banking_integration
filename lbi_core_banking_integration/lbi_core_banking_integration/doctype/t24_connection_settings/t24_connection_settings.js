frappe.ui.form.on("T24 Connection Settings", {
	refresh(frm) {
		if (frm.is_new()) return;
		const call = (method, label, extra = {}) => () =>
			frappe.call({
				method: `lbi_core_banking_integration.api.${method}`,
				args: { connection: frm.doc.name, ...extra },
				freeze: true,
				freeze_message: __(label),
			}).then((r) => {
				const m = r.message || {};
				frappe.msgprint({
					title: __(label),
					message: frappe.utils.escape_html(m.message || "").replace(/\n/g, "<br>"),
					indicator: m.ok ? "green" : "red",
				});
				frm.reload_doc();
			});
		frm.add_custom_button(__("Run Full Diagnostics"), () =>
			frappe.call({ method: "lbi_core_banking_integration.api.run_diagnostics", args: { connection: frm.doc.name }, freeze: true })
			.then((r) => {
				const ic = { ok: "✔", fail: "✖", skip: "–" };
				const rows = (r.message || []).map((x) => `<tr><td>${ic[x.status]}</td><td>${__(x.step)}</td><td>${frappe.utils.escape_html(x.detail)}</td></tr>`).join("");
				frappe.msgprint({ title: __("Diagnostics"), wide: true, message: `<table class="table table-bordered">${rows}</table>` });
				frm.reload_doc();
			}), __("T24"));
		frm.add_custom_button(__("Test Connection"), call("test_connection", "Test Connection"), __("T24"));
		frm.add_custom_button(__("Test Authentication"), call("test_authentication", "Test Authentication"), __("T24"));
		frm.add_custom_button(__("Check Available Services"), call("check_services", "Check Available Services"), __("T24"));
		frm.add_custom_button(__("Preview Source"), () => {
			frappe.prompt([{ fieldname: "entity", label: __("Entity"), fieldtype: "Select", reqd: 1,
				options: "Category\nAccount\nFinancial Report\nReport Line\nReport Line Content\nCustomer" }],
				(v) => call("preview_source", "Preview Source", { entity: v.entity })(), __("Preview Source"));
		}, __("T24"));
		const run = (entity, label) => () =>
			frappe.call({ method: "lbi_core_banking_integration.api.run_sync",
				args: { connection: frm.doc.name, entity }, freeze: true, freeze_message: __(label) })
			.then((r) => {
				const rows = r.message || [];
				const html = rows.map((x) => `<b>${__(x.sync_type)}</b>: ${x.status} — ${__("retrieved")} ${x.retrieved_records}, ${__("created")} ${x.created_records}, ${__("updated")} ${x.updated_records}, ${__("failed")} ${x.failed_records}` +
					(x.error_message ? `<br><small>${frappe.utils.escape_html(x.error_message)}</small>` : "")).join("<hr>");
				frappe.msgprint({ title: __(label), message: html, indicator: rows.every((x) => x.status == "Success") ? "green" : "orange" });
			});
		[["Sync Categories", "Categories"], ["Sync Accounts", "Accounts"], ["Sync Financial Reports", "Financial Reports"],
		 ["Sync Customers", "Customers"], ["Sync All", "All"]].forEach(([l, e]) =>
			frm.add_custom_button(__(l), run(e, l), __("Synchronize")));
	},
});
