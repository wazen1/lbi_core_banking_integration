frappe.ui.form.on("Asset Category", {
	refresh(frm) {
		if (frm.is_new()) return;
		const roles = ["System Manager", "T24 Integration Manager", "Accounts Manager", "Accounts User"];
		if (!roles.some((r) => frappe.user.has_role(r))) return;
		frappe.call({ method: "lbi_core_banking_integration.asset_integration.get_category_t24_info", args: { asset_category: frm.doc.name } }).then((r) => {
			const e = frappe.utils.escape_html;
			const cell = (m) => m && m.account ? `${e(m.account)}<br><span class="text-muted">${e(__(m.status || ""))}${m.mapping ? ` - ${e(m.mapping)} ${m.t24_category ? "/ " + e(m.t24_category) : ""} ${m.t24_account ? "/ " + e(m.t24_account) : ""}` : ""}</span>` : "-";
			const rows = (r.message || []).filter((x) => x.t24_enabled).map((x) => `<tr><td>${e(x.company)}</td><td>${cell(x.cost)}</td><td>${cell(x.depreciation_expense)}</td><td>${cell(x.accumulated_depreciation)}</td><td>${e(__(x.mapping_status))}</td></tr>`).join("");
			if (!rows) return;
			frm.dashboard.add_section(`<div class="table-responsive"><table class="table table-sm table-bordered"><thead><tr><th>${__("Company")}</th><th>${__("Asset Cost Account")}</th><th>${__("Depreciation Expense Account")}</th><th>${__("Accumulated Depreciation Account")}</th><th>${__("Mapping Status")}</th></tr></thead><tbody>${rows}</tbody></table></div>`, __("T24 Integration"));
		});
	},
});
