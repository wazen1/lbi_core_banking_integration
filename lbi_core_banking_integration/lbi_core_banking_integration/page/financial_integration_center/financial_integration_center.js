frappe.pages["financial-integration-center"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Financial Integration Center"), single_column: true });
	const e = frappe.utils.escape_html;
	const company = page.add_field({ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", change: () => load() });
	const body = $('<div class="p-3"></div>').appendTo(page.main);
	const R = (n) => `/app/query-report/${encodeURIComponent(n)}`;
	const SECTIONS = [
		["Accounting Mapping", [["Chart of Accounts Mapping", "/app/chart-of-accounts-mapping"], ["T24 Account Mapping Report", R("T24 Account Mapping Report")], ["T24 Unmapped Accounts Report", R("T24 Unmapped Accounts Report")]]],
		["Accounting Operations", [["T24 Accounting Events Report", R("T24 Accounting Events Report")], ["Accounting Integration Dashboard", "/app/accounting-integration-dashboard"], ["Asset Integration Dashboard", "/app/asset-integration-dashboard"], ["T24 Asset Depreciation Reconciliation Report", R("T24 Asset Depreciation Reconciliation Report")]]],
		["Posting Queue", [["Financial Posting Queue", "/app/financial-posting-queue"], ["T24 Posting Queue Report", R("T24 Posting Queue Report")]]],
		["Approvals", [["T24 Pending Transactions Ageing Report", R("T24 Pending Transactions Ageing Report")], ["T24 Approval History Report", R("T24 Approval History Report")]]],
		["Reconciliation", [["T24 Transaction Reconciliation Report", R("T24 Transaction Reconciliation Report")], ["T24 Account Balance Reconciliation Report", R("T24 Account Balance Reconciliation Report")], ["Financial Verification", "/app/financial-reconciliation"]]],
		["Exceptions", [["T24 Integration Exceptions Report", R("T24 Integration Exceptions Report")]]],
		["Audit and Compliance", [["T24 Financial Audit Trail Report", R("T24 Financial Audit Trail Report")], ["T24 Integration Audit", "/app/t24-integration-audit"]]],
		["Synchronization", [["T24 Synchronization Activity Report", R("T24 Synchronization Activity Report")], ["T24 Sync Log", "/app/t24-sync-log"]]],
		["Execution Readiness", [["T24 Execution Readiness Report", R("T24 Execution Readiness Report")]]],
	];
	function load() {
		frappe.call({ method: "lbi_core_banking_integration.reporting.get_center_summary", args: { company: company.get_value() || null } }).then((r) => {
			const d = r.message;
			const cards = [["eligible_transactions", "Total eligible accounting transactions"], ["captured_events", "Captured accounting events"], ["missing_events", "Missing accounting events"], ["prepared_batches", "Successfully prepared batches"],
				["missing_mappings", "Missing mappings"], ["pending_mapping_approvals", "Pending mapping approvals"], ["validation_failures", "Validation failures"], ["successful_dry_runs", "Successful dry runs"],
				["pending_review", "Pending reviews"], ["pending_approval", "Pending approvals"], ["approved_on_hold", "Approved batches on hold"], ["rejected", "Rejected batches"], ["cancelled_sources", "Cancelled source documents"],
				["invalidated_approvals", "Invalidated approvals"], ["integration_exceptions", "Integration exceptions"]];
			const kp = d.kpis.map((k) => `<tr><td>${e(k.label)}</td><td dir="ltr"><b>${k.value}${k.unit}</b>${k.denominator !== undefined ? ` (${k.numerator ?? ""}/${k.denominator})` : ""}</td><td class="text-muted">${e(k.definition)}</td></tr>`).join("");
			const ccy = Object.entries(d.totals_by_currency).map(([c, m]) => `<tr><th>${e(c)}</th><td dir="ltr">${Object.entries(m).map(([s, v]) => `${e(__(s))}: ${format_number(v, null, 2)}`).join(" | ")}</td></tr>`).join("");
			const rec = Object.entries(d.reconciliation_results).map(([s, n]) => `<tr><td>${e(__(s))}</td><td dir="ltr">${n}</td></tr>`).join("");
			const nav = SECTIONS.map(([t, l]) => `<div class="col-md-4 mb-3"><h6>${__(t)}</h6>${l.map(([n, u]) => `<div><a href="${u}">${e(__(n))}</a></div>`).join("")}</div>`).join("");
			body.html(`<div class="alert alert-warning py-1">${e(d.label)}</div>
				<div style="display:flex;flex-wrap:wrap;gap:8px">${cards.map((c) => `<div style="border:1px solid var(--border-color);border-radius:8px;padding:8px 12px;min-width:190px"><div class="text-muted small">${__(c[1])}</div><b style="font-size:20px" dir="ltr">${d[c[0]]}</b></div>`).join("")}
				<div style="border:1px solid var(--border-color);border-radius:8px;padding:8px 12px;min-width:190px"><div class="text-muted small">${__("Executed in T24")}</div><b style="font-size:20px" dir="ltr">${d.t24_executed_transactions}</b></div>
				<div style="border:1px solid var(--border-color);border-radius:8px;padding:8px 12px;min-width:190px"><div class="text-muted small">${__("Unresolved T24 execution blockers")}</div><b style="font-size:20px" dir="ltr">${d.execution_readiness.unresolved} / ${d.execution_readiness.total}</b></div></div>
				<div class="row mt-4"><div class="col-md-6"><h6>${__("KPI definitions")}</h6><table class="table table-sm table-bordered"><tbody>${kp}</tbody></table></div>
				<div class="col-md-3"><h6>${__("Totals by currency (never summed across currencies)")}</h6><table class="table table-sm table-bordered">${ccy || `<tr><td class="text-muted">-</td></tr>`}</table></div>
				<div class="col-md-3"><h6>${__("Reconciliation results")}</h6><table class="table table-sm table-bordered">${rec || `<tr><td class="text-muted">${__("No events")}</td></tr>`}</table>
				<p class="text-muted small">${e(d.sync_activity.note)} (${d.sync_activity.success}/${d.sync_activity.total} ${__("successful retrievals")})</p></div></div>
				<div class="row mt-3">${nav}</div>`);
		});
	}
	load();
};
