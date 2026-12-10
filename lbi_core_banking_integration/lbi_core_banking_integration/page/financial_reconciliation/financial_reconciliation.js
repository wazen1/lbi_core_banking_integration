frappe.pages["financial-reconciliation"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Financial Verification"), single_column: true });
	const API = "lbi_core_banking_integration.financial.";
	const conn = page.add_field({ fieldname: "connection", label: __("T24 Connection Profile"), fieldtype: "Link", options: "T24 Connection Settings" });
	const body = $('<div class="p-3"></div>').appendTo(page.main);
	body.html(`<div class="alert alert-warning">${__("Read-only. These previews never write to T24. A returned entry is not proof of posting.")}</div>
		<div class="row"><div class="col-md-4"><label>${__("Statement Entries: T24 account")}</label><input class="form-control" id="f-acc" placeholder="USD1620500010001"><button class="btn btn-sm btn-primary mt-2" id="b-acc">${__("Preview")}</button></div>
		<div class="col-md-4"><label>${__("Category Entries: entry ID")}</label><input class="form-control" id="f-ent" placeholder="198450167473518.040001"><button class="btn btn-sm btn-primary mt-2" id="b-ent">${__("Preview")}</button></div>
		<div class="col-md-4"><label>${__("Batch Verification: batch")}</label><input class="form-control" id="f-bat" placeholder="DC221090001002"><button class="btn btn-sm btn-primary mt-2" id="b-bat">${__("Check")}</button></div></div>
		<div id="out" class="mt-4"></div>`);
	const out = body.find("#out");
	const esc = frappe.utils.escape_html;
	const table = (rows, cols) => rows.length
		? `<div class="table-responsive"><table class="table table-bordered table-sm"><thead><tr>${cols.map((c) => `<th>${__(c[1])}</th>`).join("")}</tr></thead><tbody>${
			rows.map((r) => `<tr>${cols.map((c) => `<td dir="ltr">${esc(String(r[c[0]] ?? ""))}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`
		: `<p class="text-muted">${__("No matching entries.")}</p>`;
	const call = (m, args, render) => {
		if (!conn.get_value()) return frappe.msgprint(__("Select a connection profile."));
		frappe.call({ method: API + m, args: Object.assign({ connection: conn.get_value() }, args), freeze: true }).then((r) => out.html(render(r.message)));
	};
	const stmtCols = [["entry_id", "Entry ID"], ["account", "Account"], ["amount_lcy", "Amount LCY"], ["amount_fcy", "Amount FCY"], ["currency", "Currency"], ["exchange_rate", "Rate"], ["value_date", "Value Date"], ["reference", "Reference"], ["transaction_code", "Transaction Code"]];
	const catCols = [["entry_id", "Entry ID"], ["category", "Category"], ["product", "Product"], ["department", "Department"], ["amount_lcy", "Amount LCY"], ["amount_fcy", "Amount FCY"], ["currency", "Currency"], ["reference", "Reference"], ["transaction_code", "Transaction Code"]];
	body.find("#b-acc").on("click", () => call("preview_statement_entries", { account: body.find("#f-acc").val() }, (m) => table(m, stmtCols)));
	body.find("#b-ent").on("click", () => call("preview_category_entries", { entry_id: body.find("#f-ent").val() }, (m) => table(m, catCols)));
	body.find("#b-bat").on("click", () => call("check_batch", { batch_id: body.find("#f-bat").val() }, (m) => {
		if (!m.found) return `<p class="text-muted">${esc(m.note)}</p>`;
		const rows = [["Batch", m.batch], ["Items used", m.items_used], ["Items not authorised", m.items_not_authorized], ["LCY debit", m.lcy_debit], ["LCY credit", m.lcy_credit],
			["Balanced", m.balanced || "?"], ["Authorization", m.authorization], ["Posting", m.posting]];
		return `<table class="table table-bordered table-sm" style="max-width:520px">${rows.map((r) => `<tr><th>${__(r[0])}</th><td dir="ltr">${esc(String(r[1] ?? ""))}</td></tr>`).join("")}</table>${(m.notes || []).map((n) => `<div class="alert alert-info">${esc(n)}</div>`).join("")}`;
	}));
};
