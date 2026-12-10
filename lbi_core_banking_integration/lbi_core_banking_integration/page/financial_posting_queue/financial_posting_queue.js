frappe.pages["financial-posting-queue"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Financial Posting Queue"), single_column: true });
	const Q = "lbi_core_banking_integration.financial_queue.";
	const e = frappe.utils.escape_html;
	const STAT = "\nDraft\nMissing Mapping\nPending Mapping Approval\nValidation Failed\nDry Run Completed\nPending Review\nPending Approval\nRejected\nApproved - Posting On Hold\nSource Cancelled";
	const f = {};
	const add = (n, l, t, o) => (f[n] = page.add_field({ fieldname: n, label: __(l), fieldtype: t, options: o, change: () => { state.page = 1; load(); } }));
	add("company", "Company", "Link", "Company"); add("t24_company", "T24 Company", "Data"); add("connection", "Connection Profile", "Link", "T24 Connection Settings");
	add("source_doctype", "Source Document Type", "Data"); add("journal_entry_type", "Journal Entry Type", "Link", "Journal Entry Type"); add("asset_category", "Asset Category", "Link", "Asset Category");
	add("currency", "Currency", "Link", "Currency"); add("posting_date", "Posting Date", "Date"); add("from_date", "From Date", "Date"); add("to_date", "To Date", "Date");
	add("integration_status", "Integration Status", "Select", STAT); add("validation_status", "Validation Status", "Select", "\nNot Run\nPassed\nIncomplete\nFailed");
	add("mapping_status", "Mapping Status", "Select", "\nNot Evaluated\nComplete\nMissing\nPending\nAmbiguous"); add("approval_status", "Approval Status", "Select", "\nNot Requested\nPending\nApproved\nRejected\nInvalidated");
	add("maker", "Maker", "Link", "User"); add("checker", "Checker", "Link", "User"); add("search", "Search source document", "Data");
	const state = { page: 1 };
	const body = $('<div class="p-3"></div>').appendTo(page.main);
	body.html(`<div class="alert alert-warning py-1">${__("Local approval is not a T24 authorization. Financial posting is disabled; nothing is sent to T24.")}</div>
		<div class="mb-2"><button class="btn btn-sm btn-primary t-q">${__("Queue")}</button> <button class="btn btn-sm btn-default t-d">${__("Dashboard")}</button> <button class="btn btn-sm btn-default t-r">${__("T24 Execution Readiness")}</button></div>
		<div class="v-q"></div><div class="v-d" style="display:none"></div><div class="v-r" style="display:none"></div>`);
	const show = (v) => { ["q", "d", "r"].forEach((k) => body.find(".v-" + k).toggle(k === v)); if (v === "d") loadDash(); if (v === "r") loadReady(); };
	body.find(".t-q").on("click", () => show("q")); body.find(".t-d").on("click", () => show("d")); body.find(".t-r").on("click", () => show("r"));
	const IND = { "Approved - Posting On Hold": "green", "Dry Run Completed": "blue", "Pending Review": "orange", "Pending Approval": "orange", Rejected: "red", "Validation Failed": "red", "Missing Mapping": "red", "Pending Mapping Approval": "orange", "Source Cancelled": "gray", Draft: "gray" };
	const pill = (s) => `<span class="indicator-pill ${IND[s] || "gray"}">${e(__(s || ""))}</span>`;
	function args() { const a = {}; Object.keys(f).forEach((k) => { if (k !== "search") a[k] = f[k].get_value() || null; }); return a; }
	function load() {
		frappe.call({ method: Q + "get_queue", args: { filters: args(), page: state.page, page_size: 20, search: f.search.get_value() || null } }).then((r) => {
			const d = r.message;
			const cols = [["event", "Accounting Event ID"], ["source_name", "Source Document"], ["source_doctype", "Source DocType"], ["company", "ERPNext Company"], ["t24_company", "T24 Company"], ["posting_date", "Posting Date"], ["currency", "Currency"],
				["total_debit", "Total Debit"], ["total_credit", "Total Credit"], ["difference", "Difference"], ["mapping_status", "Mapping Status"], ["validation_status", "Validation Status"], ["dry_run_status", "Dry Run Status"],
				["review_status", "Review Status"], ["approval_status", "Approval Status"], ["posting_availability", "Posting Availability"], ["last_attempt", "Last Processing Attempt"], ["created_by", "Created By"],
				["reviewed_by", "Reviewed By"], ["approved_by", "Approved By"], ["current_errors", "Current Errors"]];
			const rows = d.rows.map((x) => `<tr><td>${pill(x.queue_status)}</td>${cols.map((c) => `<td dir="auto">${e(__(String(x[c[0]] ?? "")))}</td>`).join("")}<td><button class="btn btn-xs btn-default rv" data-e="${e(x.event)}">${__("Review")}</button></td></tr>`).join("");
			body.find(".v-q").html(`<div class="table-responsive"><table class="table table-sm table-bordered"><thead><tr><th>${__("Queue Status")}</th>${cols.map((c) => `<th>${__(c[1])}</th>`).join("")}<th></th></tr></thead><tbody>${rows || `<tr><td colspan="${cols.length + 2}" class="text-muted">${__("No events")}</td></tr>`}</tbody></table></div>
				<div class="d-flex gap-2 align-items-center"><button class="btn btn-xs btn-default pg-p">&lsaquo;</button><span dir="ltr">${d.page} / ${d.pages} (${d.total})</span><button class="btn btn-xs btn-default pg-n">&rsaquo;</button></div>`);
			body.find(".pg-p").on("click", () => { if (state.page > 1) { state.page--; load(); } }); body.find(".pg-n").on("click", () => { if (state.page < d.pages) { state.page++; load(); } });
			body.find(".rv").on("click", (ev) => review($(ev.currentTarget).data("e")));
		});
	}
	function call(m, args, msg) { return frappe.call({ method: Q + m, args, freeze: true }).then((r) => { if (msg) frappe.show_alert({ message: __(msg), indicator: "green" }); return r; }); }
	function table(rows, cols) { return rows && rows.length ? `<div class="table-responsive"><table class="table table-sm table-bordered"><thead><tr>${cols.map((c) => `<th>${__(c[1])}</th>`).join("")}</tr></thead><tbody>${rows.map((x) => `<tr>${cols.map((c) => `<td dir="auto">${e(String(x[c[0]] ?? ""))}</td>`).join("")}</tr>`).join("")}</tbody></table></div>` : `<p class="text-muted">-</p>`; }
	function review(name) {
		call("get_batch_review", { event: name }).then((r) => {
			const d = r.message, i = d.info, s = d.source;
			const dlg = new frappe.ui.Dialog({ title: `${__("Batch Review")} ${name}`, size: "extra-large", fields: [{ fieldtype: "HTML", fieldname: "h" }] });
			const checks = d.checks.map((c) => `<tr><td>${c.ok ? "✔" : "✖"}</td><td>${e(c.check)}</td><td>${c.ok ? "" : e(c.detail)}</td></tr>`).join("");
			const blockers = d.execution_blockers.map((b) => `<tr><td>${e(b.requirement)}</td><td>${pill("Validation Failed").replace("Validation Failed", e(__(b.status)))}</td><td>${e(b.detail)}</td></tr>`).join("");
			dlg.fields_dict.h.$wrapper.html(`<p>${pill(i.queue_status)} ${__("Maker")}: <b>${e(i.maker || "-")}</b> ${__("Reviewed By")}: <b>${e(i.reviewed_by || "-")}</b> ${__("Approved By")}: <b>${e(i.approved_by || "-")}</b></p>
				<div class="alert alert-info py-1">${e(d.note)}</div>
				<h6>${__("Source Document")}</h6><p dir="auto">${e(s.doctype)} <a href="/app/${frappe.router.slug(s.doctype)}/${encodeURIComponent(s.name)}">${e(s.name)}</a> | ${e(s.posting_date)} | ${e(s.company)} | ${e(s.currency)} | ${__("Finance Book")}: ${e(s.finance_book || "-")} | ${__("Cost Center")}: ${e(s.cost_center || "-")} | ${e(__(s.status))} ${s.accounting_dimensions ? "| " + e(JSON.stringify(s.accounting_dimensions)) : ""}</p>
				<h6>${__("ERPNext Accounting Entries")} <span class="badge badge-primary">${__("actual")}</span></h6>${table(d.erpnext_entries, [["account", "ERPNext Account"], ["debit", "Debit"], ["credit", "Credit"], ["account_currency", "Account Currency"], ["cost_center", "Cost Center"], ["reference", "Reference"], ["asset_category", "Asset Category"]])}
				<h6>${__("Proposed T24 Entries")} <span class="badge badge-warning">${__("proposal")}</span></h6>${table(d.proposed_t24_entries, [["side", "Side"], ["t24_target_type", "T24 Target Type"], ["t24_internal_account", "T24 Internal Account"], ["t24_category", "T24 Category"], ["transaction_code", "Transaction Code"], ["direction", "Direction"], ["amount", "Amount"], ["currency", "Currency"], ["position_type", "Position Type"], ["mapping", "Mapping"]])}
				<h6>${__("Validation Results")}</h6><table class="table table-sm table-bordered"><tbody>${checks}</tbody></table>
				<p dir="auto">${__("Dry Run")}: <b>${e((d.dry_run || {}).verification_status || "-")}</b> <span class="text-muted">${e(((d.dry_run || {}).error_message || "").replace(/\n/g, " | "))}</span></p>
				<h6>${__("T24 Execution Blockers")}</h6><table class="table table-sm table-bordered"><tbody>${blockers}</tbody></table>`);
			const act = (label, fn, primary) => dlg.add_custom_action ? dlg.add_custom_action(__(label), fn, primary ? "btn-primary" : "btn-default") : null;
			const done = (m) => () => { dlg.hide(); load(); };
			const reason = (m, label) => () => frappe.prompt({ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 }, (v) => call(m, { event: name, reason: v.reason }, label).then(done()), __(label));
			act("Validate Batch", () => call("validate_batch", { event: name }, "Validated").then(done()));
			act("Run Dry Run", () => call("run_dry_run", { event: name }, "Dry run finished").then(done()));
			act("Submit for Review", () => call("submit_for_review", { event: name }, "Submitted for review").then(done()), true);
			act("Start Review", () => call("start_review", { event: name }, "Review started").then(done()));
			act("Approve", () => frappe.confirm(__("Approve locally? This is NOT a T24 authorization and posts nothing."), () => call("approve", { event: name }, "Approved - Posting On Hold").then(done())), true);
			act("Reject", reason("reject", "Rejected")); act("Return for Correction", reason("return_for_correction", "Returned for correction"));
			act("Reprocess", () => call("reprocess", { event: name }, "Reprocessed").then(done()));
			act("View Audit History", () => call("get_audit_history", { event: name }).then((a) => frappe.msgprint({ title: __("Audit History"), wide: true, message: table(a.message, [["timestamp", "Timestamp"], ["user", "User"], ["action", "Action"], ["previous_status", "Previous Status"], ["new_status", "New Status"], ["reason", "Reason"]]) })));
			act("View Accounting Event", () => frappe.set_route("Form", "T24 Accounting Event", name));
			if (i.integration_status) act("View Source Document", () => frappe.set_route("Form", s.doctype, s.name));
			const sendBtn = act("Send to T24 (disabled)", () => {}); // disabled: execution is not implemented
			dlg.$wrapper.find(".modal-footer button").filter((_, b) => $(b).text().includes("disabled")).prop("disabled", true);
			dlg.show();
		});
	}
	function loadDash() {
		call("get_queue_dashboard", { company: f.company.get_value() || null }).then((r) => {
			const d = r.message;
			const cards = [["total_events", "Total accounting events"], ["draft_batches", "Draft batches"], ["missing_mappings", "Missing mappings"], ["pending_mapping_approvals", "Pending mapping approvals"], ["validation_failures", "Validation failures"], ["successful_dry_runs", "Successful dry runs"],
				["pending_review", "Pending review"], ["pending_approval", "Pending approval"], ["rejected", "Rejected batches"], ["approved_on_hold", "Approved batches on hold"], ["cancelled_sources", "Cancelled sources"], ["invalidated_approvals", "Invalidated approvals"], ["integration_exceptions", "Integration exceptions"], ["execution_blockers_unresolved", "Unresolved T24 execution blockers"]];
			const ccy = Object.entries(d.totals_by_currency).map(([c, m]) => `<tr><th>${e(c)}</th><td dir="ltr">${Object.entries(m).map(([s, v]) => `${e(__(s))}: ${format_number(v, null, 2)}`).join(" | ")}</td></tr>`).join("");
			const age = (k) => Object.entries(d.ageing[k]).map(([b, n]) => `${e(b)}: <b dir="ltr">${n}</b>`).join(" &nbsp; ");
			body.find(".v-d").html(`<div style="display:flex;flex-wrap:wrap;gap:8px">${cards.map((c) => `<div style="border:1px solid var(--border-color);border-radius:8px;padding:8px 12px;min-width:170px"><div class="text-muted small">${__(c[1])}</div><b style="font-size:20px" dir="ltr">${d[c[0]]}</b></div>`).join("")}</div>
				<h6 class="mt-3">${__("Totals by currency (never aggregated across currencies)")}</h6><table class="table table-sm table-bordered">${ccy || `<tr><td class="text-muted">-</td></tr>`}</table>
				<h6>${__("Ageing: pending review")}</h6><p>${age("pending_review")}</p><h6>${__("Ageing: pending approval")}</h6><p>${age("pending_approval")}</p>`);
		});
	}
	function loadReady() {
		call("get_execution_readiness", {}).then((r) => {
			body.find(".v-r").html(`<div class="alert alert-danger py-1">${__("All requirements below must be resolved and independently verified before any execution. Local approval does not remove them.")}</div>` +
				table(r.message, [["requirement", "Requirement"], ["status", "Status"], ["detail", "Detail"]]));
		});
	}
	load();
};
