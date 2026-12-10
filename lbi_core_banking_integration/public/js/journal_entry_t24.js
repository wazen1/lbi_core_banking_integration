frappe.ui.form.on("Journal Entry", {
	refresh(frm) {
		if (frm.is_new()) return;
		const roles = ["System Manager", "T24 Integration Manager", "Accounts Manager", "Accounts User"];
		if (!roles.some((r) => frappe.user.has_role(r))) return;
		const M = "lbi_core_banking_integration.accounting_engine.";
		const e = frappe.utils.escape_html;
		frappe.call({ method: M + "get_journal_entry_t24_info", args: { journal_entry: frm.doc.name } }).then((r) => {
			const d = r.message || {};
			if (!d.t24_enabled) return;
			const ev = d.event || {};
			const row = (k, v) => `<tr><th style="width:36%">${__(k)}</th><td dir="auto">${v}</td></tr>`;
			const html = `<table class="table table-sm table-bordered" style="max-width:820px">${row("Integration Status", e(__(ev.integration_status || "Not Integrated")))}${row("T24 Company", `<span dir="ltr">${e(d.t24_company || "")}</span>`)}
				${row("Mapping Status", e(__(ev.mapping_status || "Not Evaluated")))}${row("Validation Status", e(__(ev.validation_status || "Not Run")))}
				${row("T24 Posting Batch", ev.posting_batch ? `<a href="/app/t24-posting-batch/${encodeURIComponent(ev.posting_batch)}">${e(ev.posting_batch)}</a>` : "-")}
				${row("Total Debit", `<span dir="ltr">${e(ev.total_debit ?? "")}</span>`)}${row("Total Credit", `<span dir="ltr">${e(ev.total_credit ?? "")}</span>`)}${row("Difference", `<span dir="ltr">${e(ev.difference ?? "")}</span>`)}
				${row("Last Processing Attempt", e(ev.last_attempt || "-"))}${row("Reconciliation Status", e(__((d.reconciliation || {}).status || "Not Checked")))}
				${row("Integration Errors", e(ev.error_details || "-").replace(/\n/g, "<br>"))}</table><p class="text-muted">${__("Financial posting to T24 is disabled.")}</p>`;
			frm.dashboard.add_section(html, __("T24 Integration"));
			const G = __("T24");
			frm.add_custom_button(__("Prepare T24 Preview"), () => frappe.call({ method: M + "prepare_preview", args: { journal_entry: frm.doc.name } }).then((r) => {
				const p = r.message;
				const rows = p.lines.map((l) => `<tr><td>${e(l.account)}</td><td>${e(__(l.direction))}</td><td dir="ltr">${e(l.amount)}</td><td>${e(l.t24_target_type || "-")}</td><td dir="ltr">${e(l.t24_target || "-")}</td><td dir="ltr">${e(l.transaction_code || "-")}</td></tr>`).join("");
				const issues = [].concat(p.missing, p.validation, p.pending, p.blockers).map((x) => `<li>${e(x)}</li>`).join("");
				frappe.msgprint({ title: __("T24 Preview"), wide: true, message: `<div class="alert alert-warning">${e(p.label)}</div><table class="table table-sm table-bordered"><tbody>${rows}</tbody></table><ul>${issues}</ul>` });
			}), G);
			if (ev.name) {
				frm.add_custom_button(__("View Accounting Event"), () => frappe.set_route("Form", "T24 Accounting Event", ev.name), G);
				if (ev.posting_batch) frm.add_custom_button(__("View T24 Posting Batch"), () => frappe.set_route("Form", "T24 Posting Batch", ev.posting_batch), G);
				if (ev.error_details) frm.add_custom_button(__("View Validation Errors"), () => frappe.msgprint({ title: __("Validation Errors"), message: e(ev.error_details).replace(/\n/g, "<br>") }), G);
			}
			if (frm.doc.docstatus === 1) {
				const run = () => frappe.call({ method: M + "process_journal_entry_now", args: { journal_entry: frm.doc.name }, freeze: true }).then(() => frm.reload_doc());
				frm.add_custom_button(__("Run Dry Run"), run, G);
				frm.add_custom_button(__("Reprocess Integration"), run, G);
			}
		});
	},
});
