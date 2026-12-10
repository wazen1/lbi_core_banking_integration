frappe.pages["banking-analytics-center"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Banking Analytics Overview"), single_column: true });
	const e = frappe.utils.escape_html;
	const body = $('<div class="p-3"></div>').appendTo(page.main);
	const dist = (o) => Object.entries(o || {}).sort((a, b) => b[1] - a[1]).slice(0, 12).map(([k, v]) => `<tr><td dir="auto">${e(k)}</td><td dir="ltr">${v}</td></tr>`).join("") || `<tr><td class="text-muted">-</td></tr>`;
	frappe.call({ method: "lbi_core_banking_integration.dwh.api.get_overview" }).then((r) => {
		const d = r.message, rel = d.relationships;
		const cards = [["customers", "Total synchronized customers"], ["accounts", "Total synchronized accounts"], ["categories", "Total synchronized categories"], ["verified_relationships", "Verified customer-account relationships"],
			["statement_entries", "Imported statement entries"], ["balance_observations_with_value", "Balance observations with a value"], ["reference_records", "Reference data records"], ["unresolved_relationships", "Accounts with unresolved ownership"]];
		const f = d.last_successful_sync;
		body.html(`<div class="alert alert-warning py-1">${e(d.scope_note)} ${__("Read-only extraction; nothing is posted.")}</div>
			<div style="display:flex;flex-wrap:wrap;gap:8px">${cards.map((c) => `<div style="border:1px solid var(--border-color);border-radius:8px;padding:8px 12px;min-width:200px"><div class="text-muted small">${__(c[1])}</div><b style="font-size:20px" dir="ltr">${d[c[0]]}</b></div>`).join("")}</div>
			<div class="row mt-3"><div class="col-md-3"><h6>${__("Accounts by currency")}</h6><table class="table table-sm table-bordered">${dist(d.accounts_by_currency)}</table></div>
			<div class="col-md-3"><h6>${__("Accounts by category")}</h6><table class="table table-sm table-bordered">${dist(d.accounts_by_category)}</table></div>
			<div class="col-md-3"><h6>${__("Customers by sector")}</h6><table class="table table-sm table-bordered">${dist(d.customers_by_sector)}</table></div>
			<div class="col-md-3"><h6>${__("Customers by nationality")}</h6><table class="table table-sm table-bordered">${dist(d.customers_by_nationality)}</table></div></div>
			<h6>${__("Extraction coverage")}</h6><table class="table table-sm table-bordered" style="max-width:640px"><tbody>
			<tr><td>${__("Customers with verified accounts")}</td><td dir="ltr">${rel.customers_with_verified_accounts}</td></tr><tr><td>${__("Customers with multiple accounts")}</td><td dir="ltr">${rel.customers_with_multiple_accounts}</td></tr>
			<tr><td>${__("Customers queried for accounts")}</td><td dir="ltr">${rel.customers_queried_for_accounts}</td></tr><tr><td>${__("Customers not queried (coverage incomplete)")}</td><td dir="ltr">${rel.customers_not_queried}</td></tr>
			<tr><td>${__("Internal accounts (verified)")}</td><td dir="ltr">${rel.internal_accounts}</td></tr>
			<tr><td>${__("Fields not returned by any verified enquiry")}</td><td dir="ltr">${d.fields_not_returned} / ${d.fields_total}</td></tr>
			<tr><td>${__("Data sources verified")}</td><td dir="ltr">${d.data_sources_verified} / ${d.data_sources_tested}</td></tr>
			<tr><td>${__("Last successful synchronization")} (${__("data freshness")})</td><td dir="ltr">${f ? e(f.sync_type + " " + f.end_time) : "-"}</td></tr></tbody></table>`);
	});
};
