frappe.ui.form.on("Asset", {
	refresh(frm) {
		if (frm.is_new()) return;
		const roles = ["System Manager", "T24 Integration Manager", "Accounts Manager", "Accounts User"];
		if (!roles.some((r) => frappe.user.has_role(r))) return;
		frappe.call({ method: "lbi_core_banking_integration.asset_integration.get_asset_t24_info", args: { asset: frm.doc.name } }).then((r) => {
			const d = r.message || {};
			const e = frappe.utils.escape_html;
			const row = (k, v) => `<tr><th style="width:38%">${__(k)}</th><td dir="auto">${v}</td></tr>`;
			const mp = (m) => m && m.account ? `${e(m.account)}: ${e(__(m.status || ""))}${m.mapping ? ` (<a href="/app/t24-account-mapping/${encodeURIComponent(m.mapping)}">${e(m.mapping)}</a>${m.t24_category ? ", " + __("Category") + " " + e(m.t24_category) : ""}${m.t24_account ? ", " + e(m.t24_account) : ""}, ${e(__(m.verification_status))} / ${e(__(m.approval_status))})` : ""}` : "-";
			let html;
			if (!d.t24_enabled) {
				html = `<p class="text-muted">${e(d.note || __("Not integrated"))}</p>`;
			} else {
				const ev = d.last_event || {};
				const c = d.cost || {}, de = d.depreciation_expense || {}, ac = d.accumulated_depreciation || {};
				html = `<table class="table table-sm table-bordered" style="max-width:900px">${row("T24 Integration Status", e(__(d.status)))}${row("ERPNext Company", e(d.company))}${row("T24 Company", `<span dir="ltr">${e(d.t24_company || "")}</span>`)}${row("Asset Category", e(d.asset_category || ""))}
					${row("Asset Cost Account", mp(c))}${row("T24 Asset Category", e(c.t24_category || "-"))}${row("T24 Internal Account", e(c.t24_account || "-"))}
					${row("Depreciation Expense Mapping", mp(de))}${row("Accumulated Depreciation Mapping", mp(ac))}
					${row("Mapping Verification Status", e(__(de.verification_status || "-")) + " / " + e(__(ac.verification_status || "-")))}${row("Mapping Approval Status", e(__(de.approval_status || "-")) + " / " + e(__(ac.approval_status || "-")))}
					${row("Last Integration Event", ev.name ? `<a href="/app/t24-asset-event/${encodeURIComponent(ev.name)}">${e(ev.name)}</a> (${e(__(ev.integration_status))}, ${e(ev.last_processed || "")})` : "-")}
					${row("Last Posting Batch", ev.posting_batch ? `<a href="/app/t24-posting-batch/${encodeURIComponent(ev.posting_batch)}">${e(ev.posting_batch)}</a>` : "-")}
					${row("Reconciliation Status", e(__((d.reconciliation || {}).status || "Not Checked")))}</table>
					<p class="text-muted">${__("Financial posting to T24 is disabled.")}</p>`;
			}
			frm.dashboard.add_section(html, __("T24 Integration"));
		});
	},
});
