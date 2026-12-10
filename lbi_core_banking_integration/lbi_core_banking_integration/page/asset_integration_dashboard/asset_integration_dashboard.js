frappe.pages["asset-integration-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Asset Integration Dashboard"), single_column: true });
	const f = {};
	const add = (name, label, type, options) => (f[name] = page.add_field({ fieldname: name, label: __(label), fieldtype: type, options, change: () => load() }));
	add("company", "Company", "Link", "Company"); add("asset_category", "Asset Category", "Link", "Asset Category"); add("finance_book", "Finance Book", "Link", "Finance Book");
	add("from_date", "From Date", "Date"); add("to_date", "To Date", "Date");
	add("status", "Integration Status", "Select", "\nNot Integrated\nMissing Mapping\nPending Mapping Approval\nValidation Failed\nDraft Posting Batch\nDry Run Completed\nReady for Review\nPosting Disabled\nSource Cancelled");
	const body = $('<div class="p-3"></div>').appendTo(page.main);
	const e = frappe.utils.escape_html;
	function load() {
		const args = {}; Object.keys(f).forEach((k) => (args[k] = f[k].get_value() || null));
		frappe.call({ method: "lbi_core_banking_integration.asset_integration.get_asset_dashboard", args }).then((r) => {
			const d = r.message;
			const cards = [["eligible_assets", "Total eligible assets"], ["assets_complete_mappings", "Assets with complete mappings"], ["assets_missing_mappings", "Assets with missing mappings"], ["assets_pending_mappings", "Assets with pending mappings"], ["assets_depreciation_ready", "Depreciation mapping readiness"], ["assets_cost_mapping_ready", "Asset cost mapping readiness"], ["assets_fully_ready", "Full asset integration readiness"],
				["depreciation_events", "Depreciation events"], ["draft_posting_batches", "Draft posting batches"], ["failed_validations", "Failed validations"], ["ready_for_review", "Ready for review"]];
			const ccy = Object.entries(d.total_depreciation_by_currency || {}).map(([c, v]) => `${e(c)} ${format_number(v, null, 2)}`).join(" , ") || "0";
			const status = Object.entries(d.by_status || {}).map(([s, n]) => `<tr><td>${e(__(s))}</td><td dir="ltr">${n}</td></tr>`).join("");
			body.html(`<div class="alert alert-warning py-1">${__("Local integration view. Financial posting is disabled.")}</div>
				<div style="display:flex;flex-wrap:wrap;gap:8px">${cards.map((c) => `<div style="border:1px solid var(--border-color);border-radius:8px;padding:8px 12px;min-width:170px"><div class="text-muted small">${__(c[1])}</div><b style="font-size:20px" dir="ltr">${d[c[0]]}</b></div>`).join("")}
				<div style="border:1px solid var(--border-color);border-radius:8px;padding:8px 12px;min-width:170px"><div class="text-muted small">${__("Total depreciation amount by currency")}</div><b dir="ltr">${ccy}</b></div></div>
				<h6 class="mt-4">${__("Events by status")}</h6><table class="table table-sm table-bordered" style="max-width:420px"><tbody>${status || `<tr><td class="text-muted">${__("No events")}</td></tr>`}</tbody></table>`);
		});
	}
	load();
};
