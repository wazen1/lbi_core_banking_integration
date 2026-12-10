frappe.pages["accounting-integration-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Accounting Integration Dashboard"), single_column: true });
	const M = "lbi_core_banking_integration.accounting_engine.";
	const f = {};
	const add = (n, l, t, o) => (f[n] = page.add_field({ fieldname: n, label: __(l), fieldtype: t, options: o, change: () => load() }));
	add("company", "Company", "Link", "Company"); add("from_date", "From Date", "Date"); add("to_date", "To Date", "Date");
	add("voucher_type", "Journal Entry Type", "Link", "Journal Entry Type"); add("finance_book", "Finance Book", "Link", "Finance Book"); add("cost_center", "Cost Center", "Link", "Cost Center");
	add("status", "Integration Status", "Select", "\nNot Integrated\nMissing Mapping\nPending Mapping Approval\nValidation Failed\nDraft Posting Batch\nDry Run Completed\nReady for Review\nPosting Disabled\nSource Cancelled");
	add("mapping_status", "Mapping Status", "Select", "\nComplete\nMissing\nPending\nAmbiguous\nNot Evaluated"); add("currency", "Currency", "Link", "Currency");
	const body = $('<div class="p-3"></div>').appendTo(page.main);
	const e = frappe.utils.escape_html;
	function args() { const a = {}; Object.keys(f).forEach((k) => (a[k] = f[k].get_value() || null)); return a; }
	function load() {
		frappe.call({ method: M + "get_accounting_dashboard", args: args() }).then((r) => {
			const d = r.message;
			const cards = [["eligible_journal_entries", "Total eligible Journal Entries"], ["captured_events", "Captured accounting events"], ["missing_events", "Missing integration events"], ["mapped_entries", "Mapped entries"],
				["missing_mapping_entries", "Entries with missing mappings"], ["pending_mapping_entries", "Entries with pending mappings"], ["draft_posting_batches", "Draft posting batches"], ["failed_validations", "Failed validations"],
				["completed_dry_runs", "Completed dry runs"], ["ready_for_review", "Ready-for-review events"], ["cancelled_events", "Cancelled events"], ["posting_disabled_events", "Posting disabled events"]];
			const ccy = Object.entries(d.total_debit_by_currency || {}).map(([c, v]) => `${e(c)} ${format_number(v, null, 2)}`).join(" , ") || "0";
			body.html(`<div class="alert alert-warning py-1">${__("Local integration view. Nothing is posted or reconciled; financial posting is disabled.")}</div>
				<div style="display:flex;flex-wrap:wrap;gap:8px">${cards.map((c) => `<div style="border:1px solid var(--border-color);border-radius:8px;padding:8px 12px;min-width:170px"><div class="text-muted small">${__(c[1])}</div><b style="font-size:20px" dir="ltr">${d[c[0]]}</b></div>`).join("")}
				<div style="border:1px solid var(--border-color);border-radius:8px;padding:8px 12px;min-width:170px"><div class="text-muted small">${__("Total amounts by currency")}</div><b dir="ltr">${ccy}</b></div></div>
				<h6 class="mt-4">${__("Missed accounting events")}</h6><div class="missed"></div>`);
			const box = body.find(".missed");
			frappe.call({ method: M + "get_missed_events", args: { company: f.company.get_value() || null, from_date: f.from_date.get_value() || null, to_date: f.to_date.get_value() || null } }).then((m) => {
				const rows = (m.message || []).map((x) => `<tr><td><a href="/app/journal-entry/${encodeURIComponent(x.name)}">${e(x.name)}</a></td><td>${e(x.company)}</td><td dir="ltr">${e(x.posting_date)}</td><td>${e(x.voucher_type)}</td><td>${e(__(x.reason))}</td></tr>`).join("");
				box.html(rows ? `<table class="table table-sm table-bordered"><tbody>${rows}</tbody></table><button class="btn btn-sm btn-default recover">${__("Recover missed events (local only)")}</button>` : `<p class="text-muted">${__("No missed events.")}</p>`);
				box.find(".recover").on("click", () => frappe.confirm(__("Reprocess these Journal Entries locally? Nothing is sent to T24."), () => frappe.call({ method: M + "recover_missed_events", args: { company: f.company.get_value() || null, from_date: f.from_date.get_value() || null, to_date: f.to_date.get_value() || null }, freeze: true }).then(() => load())));
			});
		});
	}
	load();
};
