frappe.listview_settings["T24 Customer"] = {
	onload(list) {
		list.page.add_inner_button(__("Sync Customer by CIF"), () => {
			frappe.prompt([
				{ fieldname: "connection", label: __("Connection Profile"), fieldtype: "Link", options: "T24 Connection Settings", reqd: 1 },
				{ fieldname: "cif", label: __("Customer ID / CIF"), fieldtype: "Data", reqd: 1 },
				{ fieldname: "preview", label: __("Preview only (do not save)"), fieldtype: "Check", default: 1 }],
				(v) => frappe.call({ method: "lbi_core_banking_integration.customers." + (v.preview ? "preview_customer" : "sync_customer"),
					args: { cif: v.cif, connection: v.connection }, freeze: true }).then((r) => {
					const m = r.message || {};
					frappe.msgprint({ title: __("Customer"), message: v.preview ? (m.found ? "<pre>" + frappe.utils.escape_html(JSON.stringify(m.data, null, 1)) + "</pre>" : frappe.utils.escape_html(m.message))
						: `${m.status}: ${m.created_records} ${__("created")}, ${m.updated_records} ${__("updated")}, ${m.failed_records} ${__("failed")}` + (m.error_message ? "<br>" + frappe.utils.escape_html(m.error_message) : "") });
					list.refresh();
				}), __("Sync Customer by CIF"));
		});
		list.page.add_inner_button(__("Find New Customers"), () => {
			const d = new frappe.ui.Dialog({
				title: __("Find New Customers"),
				fields: [
					{ fieldname: "connection", label: __("Connection Profile"), fieldtype: "Link", options: "T24 Connection Settings", reqd: 1 },
					{ fieldname: "after_id", label: __("Search customers with ID greater than"), fieldtype: "Data", reqd: 1,
						description: __("Digits only, e.g. the highest customer ID you already know. Nothing is saved by the search.") },
					{ fieldname: "results", fieldtype: "HTML" },
					{ fieldname: "picks", label: __("Select customers to synchronize"), fieldtype: "MultiCheck", options: [], hidden: 1, columns: 2 },
				],
				primary_action_label: __("Search"),
				primary_action: (v) => {
					if (d.found) return syncSelected(d);
					frappe.call({ method: "lbi_core_banking_integration.customers.find_new_customers", args: { after_id: v.after_id, connection: v.connection }, freeze: true, freeze_message: __("Searching T24...") })
						.then((r) => {
							const m = r.message; d.found = m;
							d.fields_dict.results.$wrapper.html(`<p>${__("Found")} ${m.found}, ${__("not yet synchronized")}: <b>${m.new}</b>` + (m.truncated ? ` — ${__("showing first")} ${m.items.length}` : "") + `</p>`);
							if (!m.items.length) return;
							d.fields_dict.picks.df.options = m.items.map((x) => ({ label: `${x.cif} — ${x.name} (${x.mnemonic})`, value: x.cif, checked: 0 }));
							d.fields_dict.picks.df.hidden = 0; d.fields_dict.picks.refresh();
							d.set_primary_action(__("Synchronize Selected (max 10)"), () => syncSelected(d));
						});
				},
			});
			const syncSelected = async (dlg) => {
				const cifs = dlg.fields_dict.picks.get_checked_options();
				if (!cifs.length || cifs.length > 10) return frappe.msgprint(__("Select between 1 and 10 customers."));
				const out = [];
				for (let i = 0; i < cifs.length; i++) {
					frappe.show_progress(__("Synchronizing"), i, cifs.length, cifs[i]);
					try {
						const r = await frappe.xcall("lbi_core_banking_integration.customers.sync_customer", { cif: cifs[i], connection: dlg.found.connection });
						out.push(`${cifs[i]}: ${r.status}` + (r.error_message ? ` (${frappe.utils.escape_html(r.error_message.slice(0, 120))})` : ""));
					} catch (e) { out.push(`${cifs[i]}: ${__("failed")}`); }
				}
				frappe.hide_progress(); dlg.hide(); list.refresh();
				frappe.msgprint({ title: __("Synchronization"), message: out.join("<br>") });
			};
			d.show();
		});
		list.page.add_inner_button(__("Bulk Customer Synchronization"), () => frappe.call({ method: "lbi_core_banking_integration.customers.bulk_customer_sync", freeze: true })
			.then((r) => { frappe.msgprint(r.message.status); list.refresh(); }));
	},
};
