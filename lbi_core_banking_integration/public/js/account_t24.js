frappe.ui.form.on("Account", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.is_group) return;
		const roles = ["System Manager", "T24 Integration Manager", "Accounts Manager", "Accounts User"];
		if (!roles.some((r) => frappe.user.has_role(r))) return;
		frappe.call({ method: "lbi_core_banking_integration.coa_mapping.get_account_summary", args: { account: frm.doc.name } }).then((r) => {
			const d = r.message || { mappings: [] };
			const e = frappe.utils.escape_html;
			const rows = d.mappings.map((m) => `<tr><td dir="ltr">${e(m.name)}</td><td>${e(__(m.t24_target_type))}</td><td dir="ltr">${e(m.category_code || "")}</td><td dir="ltr">${e(m.t24_account_ref || "")}</td><td>${e(m.t24_description || "")}</td><td dir="ltr">${e(m.t24_currency || "")}</td><td>${e(m.asset_category || "")}</td><td>${e(m.direction || "")}</td><td>${e(__(m.verification_status))}</td><td>${e(__(m.approval_status))}</td><td dir="ltr">${e(m.last_synchronization || "")}</td></tr>`).join("");
			const html = `<div class="mb-2"><b>${__("T24 Mapping Status")}:</b> ${e(__(d.status || "Unmapped"))}</div>` + (rows
				? `<div class="table-responsive"><table class="table table-sm table-bordered"><thead><tr><th>${__("Mapping")}</th><th>${__("Mapping Type")}</th><th>${__("T24 Category")}</th><th>${__("T24 Account")}</th><th>${__("T24 Description")}</th><th>${__("Currency")}</th><th>${__("Asset Category")}</th><th>${__("Direction")}</th><th>${__("Verification Status")}</th><th>${__("Approval Status")}</th><th>${__("Last Synchronization")}</th></tr></thead><tbody>${rows}</tbody></table></div>`
				: `<p class="text-muted">${__("No T24 mapping for this account.")}</p>`);
			frm.dashboard.add_section(html, __("T24 Mapping"));
			if (d.mappings.length) {
				frm.add_custom_button(__("View T24 Mapping"), () => frappe.set_route("List", "T24 Account Mapping", { erpnext_account: frm.doc.name }), __("T24"));
				const m = d.mappings.find((x) => x.t24_account);
				if (m) frm.add_custom_button(__("Open T24 Account Details"), () => frappe.set_route("Form", "T24 Account", m.t24_account), __("T24"));
			}
			frm.add_custom_button(__("Open Chart of Accounts Mapping"), () => { frappe.route_options = { company: frm.doc.company, account: frm.doc.name }; frappe.set_route("chart-of-accounts-mapping"); }, __("T24"));
		});
	},
});
