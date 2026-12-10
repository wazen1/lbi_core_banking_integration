frappe.pages["chart-of-accounts-mapping"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Chart of Accounts Mapping"), single_column: true });
	wrapper.coa = new CoaMapping(page);
};
frappe.pages["chart-of-accounts-mapping"].on_page_show = function (wrapper) {
	const o = frappe.route_options || {};
	if (o.company) { wrapper.coa.company.set_value(o.company); }
	if (o.account) { wrapper.coa.pending_account = o.account; }
	frappe.route_options = null;
	wrapper.coa.refresh();
};

const CM = "lbi_core_banking_integration.coa_mapping.";
const esc = (v) => frappe.utils.escape_html(String(v ?? ""));
const BADGE = { Approved: "green", Verified: "blue", Pending: "orange", Unmapped: "gray", Invalid: "red", Ambiguous: "red", Rejected: "red" };
const badge = (s) => `<span class="indicator-pill ${BADGE[s] || "gray"} coa-badge">${esc(__(s || ""))}</span>`;

class CoaMapping {
	constructor(page) {
		this.page = page;
		this.sel = { acc: null, t24: null, mapping: null };
		this.company = page.add_field({ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", change: () => this.refresh() });
		this.connection = page.add_field({ fieldname: "connection", label: __("T24 Connection Profile"), fieldtype: "Link", options: "T24 Connection Settings", change: () => this.loadDirectory() });
		this.f = {
			account_type: page.add_field({ fieldname: "account_type", label: __("Account Type"), fieldtype: "Select", options: ["", "Asset Received But Not Billed", "Accumulated Depreciation", "Bank", "Capital Work in Progress", "Cash", "Depreciation", "Equity", "Expense Account", "Fixed Asset", "Payable", "Receivable", "Stock", "Tax"].join("\n"), change: () => this.loadTree() }),
			classification: page.add_field({ fieldname: "classification", label: __("Accounting Classification"), fieldtype: "Select", options: "\nAsset\nLiability\nEquity\nIncome\nExpense", change: () => this.loadTree() }),
			currency: page.add_field({ fieldname: "currency", label: __("Currency"), fieldtype: "Link", options: "Currency", change: () => this.loadTree() }),
			mapping_status: page.add_field({ fieldname: "mapping_status", label: __("Mapping Status"), fieldtype: "Select", options: "\nUnmapped\nPending\nVerified\nApproved\nRejected\nInvalid\nAmbiguous", change: () => this.loadTree() }),
			asset_category: page.add_field({ fieldname: "asset_category_f", label: __("Asset Category"), fieldtype: "Link", options: "Asset Category", change: () => this.loadTree() }),
		};
		this.build();
		frappe.db.get_single_value("Global Defaults", "default_company").then((c) => {
			if (c && !this.company.get_value()) this.company.set_value(c);
		});
	}

	build() {
		this.body = $(`<div class="coa p-2">
			<style>
			.coa .coa-main{display:flex;flex-direction:row-reverse;gap:12px;align-items:flex-start}
			[dir=rtl] .coa .coa-main{flex-direction:row}
			.coa .coa-panel{flex:1 1 0;min-width:0;border:1px solid var(--border-color);border-radius:8px;background:var(--card-bg);padding:10px;max-height:72vh;overflow:auto}
			.coa .coa-mid{flex:1.2 1 0}
			.coa h6{margin:0 0 6px;font-weight:600}
			.coa .node{padding:2px 4px;border-radius:4px;cursor:pointer;display:flex;align-items:center;gap:6px;white-space:nowrap}
			.coa .node:hover{background:var(--control-bg)} .coa .node.sel{background:var(--control-bg);outline:1px solid var(--primary)}
			.coa .kids{margin-inline-start:16px} .coa .tog{width:14px;display:inline-block;color:var(--text-muted)}
			.coa .coa-badge{font-size:11px} .coa .cards{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:10px}
			.coa .card-s{border:1px solid var(--border-color);border-radius:8px;padding:6px 10px;min-width:120px;background:var(--card-bg)}
			.coa .card-s b{display:block;font-size:18px} .coa .muted{color:var(--text-muted);font-size:12px}
			.coa .tag-erp{border-inline-start:3px solid var(--blue-500)} .coa .tag-t24{border-inline-start:3px solid var(--orange-500)}
			@media(max-width:900px){.coa .coa-main,[dir=rtl] .coa .coa-main{flex-direction:column}.coa .coa-panel{width:100%;max-height:none}}
			</style>
			<div class="alert alert-warning py-1">${__("Read-only toward T24. Suggestions are never saved or approved automatically. Financial posting is disabled.")}</div>
			<div class="cards"></div>
			<div class="coa-main">
				<div class="coa-panel tag-erp"><h6>${__("ERPNext Chart of Accounts")}</h6><input class="form-control input-sm mb-2 q-erp" placeholder="${__("Search")}"><div class="erp-tree"></div></div>
				<div class="coa-panel coa-mid"><h6>${__("Mapping Details")}</h6><div class="details"></div></div>
				<div class="coa-panel tag-t24"><h6>${__("T24 Accounting Directory")}</h6>
					<div class="mb-2"><button class="btn btn-xs btn-default b-rc">${__("Refresh Categories")}</button>
					<button class="btn btn-xs btn-default b-sa">${__("Sync Accounts by Category")}</button>
					<button class="btn btn-xs btn-default b-ra">${__("Refresh Selected Account")}</button>
					<button class="btn btn-xs btn-default b-log">${__("View Synchronization Logs")}</button></div>
					<input class="form-control input-sm mb-1 q-t24" placeholder="${__("Search")}">
					<select class="form-control input-sm mb-1 dir-view">
						<option value="with_accounts">${__("Categories with synchronized accounts")}</option>
						<option value="all">${__("All synchronized categories")}</option>
						<option value="with_mappings">${__("Categories with mappings")}</option>
						<option value="unmapped">${__("Unmapped categories")}</option>
						<option value="no_accounts">${__("Categories without synchronized account records")}</option></select>
					<div class="d-flex align-items-center gap-2 mb-1"><button class="btn btn-xs btn-default pg-prev">&lsaquo;</button><span class="muted pg-info" dir="ltr"></span><button class="btn btn-xs btn-default pg-next">&rsaquo;</button></div>
					<div class="muted dir-note mb-1"></div><div class="t24-tree"></div></div>
			</div></div>`).appendTo(this.page.main);
		const b = this.body;
		this.assetCat = frappe.ui.form.make_control({ df: { fieldtype: "Link", options: "Asset Category", fieldname: "ac", label: __("Asset Category (optional)") }, parent: $("<div>").appendTo(b.find(".details")), render_input: true });
		b.find(".details").empty();
		b.find(".q-erp").on("input", frappe.utils.debounce(() => this.renderTree(), 200));
		this.page_no = 1;
		b.find(".q-t24").on("input", frappe.utils.debounce(() => { this.page_no = 1; this.loadDirectory(); }, 300));
		b.find(".dir-view").on("change", () => { this.page_no = 1; this.loadDirectory(); });
		b.find(".pg-prev").on("click", () => { if (this.page_no > 1) { this.page_no--; this.loadDirectory(); } });
		b.find(".pg-next").on("click", () => { if (this.dir && this.page_no < this.dir.pages) { this.page_no++; this.loadDirectory(); } });
		b.find(".b-rc").on("click", () => this.sync("lbi_core_banking_integration.api.run_sync", { connection: this.conn(), entity: "Category" }, __("Refresh all categories from T24?")));
		b.find(".b-sa").on("click", () => this.sel.t24 && this.sel.t24.category ? this.sync("lbi_core_banking_integration.customers.sync_accounts_by_category", { category: this.sel.t24.category }) : frappe.msgprint(__("Select a T24 category or account first.")));
		b.find(".b-ra").on("click", () => this.sel.t24 && this.sel.t24.category ? this.sync("lbi_core_banking_integration.customers.sync_accounts_by_category", { category: this.sel.t24.category }) : frappe.msgprint(__("Select a T24 account first.")));
		b.find(".b-log").on("click", () => frappe.set_route("List", "T24 Sync Log"));
		this.detailsEl = b.find(".details");
		this.renderDetails();
	}

	conn() { return this.connection.get_value(); }
	call(m, args, freeze = true) { return frappe.call({ method: CM + m, args, freeze }); }

	sync(method, args, confirmMsg) {
		const run = () => frappe.call({ method, args, freeze: true, freeze_message: __("Synchronizing (read-only)...") }).then(() => { frappe.show_alert({ message: __("Synchronization finished"), indicator: "green" }); this.loadDirectory(); });
		confirmMsg ? frappe.confirm(confirmMsg, run) : run();
	}

	refresh() { if (!this.company.get_value()) return; this.loadStats(); this.loadTree(); this.loadDirectory(); }

	loadStats() {
		const v = (f) => f.get_value() || null;
		this.call("get_stats", { company: this.company.get_value(), account_type: v(this.f.account_type), classification: v(this.f.classification), currency: v(this.f.currency), asset_category: v(this.f.asset_category) }, false).then((r) => {
			const s = r.message, L = [["total_leaf_accounts", "Total leaf accounts"], ["eligible_accounts", "Eligible accounts"], ["mapped_accounts", "Mapped accounts"], ["unmapped_accounts", "Unmapped accounts"], ["verified_mappings", "Verified mappings"], ["approved_mappings", "Approved mappings"], ["pending_mappings", "Pending mappings"], ["currency_mismatches", "Currency mismatches"], ["ambiguous_accounts", "Ambiguous mappings"]];
			this.body.find(".cards").html(L.map((x) => `<div class="card-s"><span class="muted">${__(x[1])}</span><b dir="ltr">${s[x[0]]}</b></div>`).join("") +
				`<div class="card-s"><span class="muted">${__("Completion (approved / eligible)")}</span><b dir="ltr">${s.completion_percent}%</b><span class="muted" dir="ltr">${__("mapped")}: ${s.mapped_percent}%</span></div>`);
		});
	}

	loadTree() {
		if (!this.company.get_value()) return;
		const v = (f) => f.get_value() || null;
		this.call("get_account_tree", { company: this.company.get_value(), account_type: v(this.f.account_type), classification: v(this.f.classification), currency: v(this.f.currency), mapping_status: v(this.f.mapping_status), asset_category: v(this.f.asset_category) }, false).then((r) => {
			this.accounts = r.message; this.renderTree();
			if (this.pending_account) { this.selectAccount(this.pending_account); this.pending_account = null; }
		});
		this.loadStats();
	}

	renderTree() {
		const q = (this.body.find(".q-erp").val() || "").toLowerCase();
		const kids = {}; const names = new Set((this.accounts || []).map((a) => a.name));
		(this.accounts || []).forEach((a) => { const p = names.has(a.parent_account) ? a.parent_account : ""; (kids[p] = kids[p] || []).push(a); });
		const match = (a) => !q || (a.account_name + " " + (a.account_number || "")).toLowerCase().includes(q) || (kids[a.name] || []).some(match);
		const node = (a, d) => {
			if (!match(a)) return "";
			const ch = kids[a.name] || [];
			const open = d < 1 || q;
			const label = `<span dir="ltr">${esc(a.account_number || "")}</span> ${esc(a.account_name)}`;
			const meta = a.is_group ? "" : `<span class="muted">${esc(a.account_type || "")} ${esc(a.account_currency || "")}</span> ${a.eligible ? badge(a.mapping_status) : `<span class="muted">${__("not eligible")}</span>`}`;
			return `<div class="n" data-name="${esc(a.name)}"><div class="node ${this.sel.acc && this.sel.acc.name === a.name ? "sel" : ""}" data-name="${esc(a.name)}" data-group="${a.is_group ? 1 : 0}"><span class="tog">${ch.length ? (open ? "▾" : "▸") : ""}</span>${label} ${meta}</div>${ch.length ? `<div class="kids" style="${open ? "" : "display:none"}">${ch.map((c) => node(c, d + 1)).join("")}</div>` : ""}</div>`;
		};
		const el = this.body.find(".erp-tree").html((kids[""] || []).map((a) => node(a, 0)).join("") || `<p class="muted">${__("No accounts.")}</p>`);
		el.find(".node").on("click", (e) => {
			const $n = $(e.currentTarget);
			if ($n.data("group")) { const k = $n.next(".kids"); k.toggle(); $n.find(".tog").text(k.is(":visible") ? "▾" : "▸"); } else this.selectAccount($n.data("name"));
		});
	}

	selectAccount(name) {
		this.sel.acc = (this.accounts || []).find((a) => a.name === name) || null;
		this.sel.mapping = this.sel.acc && this.sel.acc.mappings.length ? this.sel.acc.mappings[0] : null;
		this.renderTree(); this.renderDetails();
	}

	loadDirectory() {
		this.call("get_t24_directory", { connection: this.conn() || null, search: this.body.find(".q-t24").val(), view: this.body.find(".dir-view").val(), page: this.page_no, page_size: 100 }, false).then((r) => {
			const d = r.message; if (d.connection && !this.conn()) this.connection.set_value(d.connection);
			this.dir = d; this.body.find(".dir-note").text(`${d.note || ""} (${d.total_matching || 0}/${d.total_categories || 0} ${__("categories")}, ${d.total_accounts || 0} ${__("accounts")})`);
			this.body.find(".pg-info").text(`${d.page || 1} / ${d.pages || 1}`);
			const html = (d.groups || []).map((g) => `<div><div class="node grp"><span class="tog">▸</span><b dir="ltr">${esc(g.group)}</b> <span class="muted">${g.categories.length}</span></div><div class="kids" style="display:none">${g.categories.map((c) =>
				`<div><div class="node cat" data-cat="${esc(c.name)}"><span class="tog">${c.accounts.length ? "▸" : ""}</span><span dir="ltr">${esc(c.category_code)}</span> ${esc(c.description)} ${badge(c.mapping_status)} <span class="muted" title="${esc(c.classification_source || "")}">${esc(__(c.classification))}</span> <span class="muted">${esc(this.stateLabel(c))}</span></div><div class="kids" style="display:none">${c.accounts.map((a) =>
					`<div class="node acct" data-acc="${esc(a.name)}" data-cat="${esc(c.name)}"><span dir="ltr">${esc(a.t24_record_id)}</span> ${esc(a.description || "")} <span class="muted">${esc(a.currency || "")} ${esc(a.t24_company || "")}</span> ${badge(a.mapping_status)}</div>`).join("")}</div></div>`).join("")}</div></div>`).join("");
			const el = this.body.find(".t24-tree").html(html || `<p class="muted">${__("No synchronized categories.")}</p>`);
			el.find(".grp").on("click", (e) => { const k = $(e.currentTarget).next(".kids"); k.toggle(); $(e.currentTarget).find(".tog").text(k.is(":visible") ? "▾" : "▸"); });
			el.find(".cat").on("click", (e) => { const $n = $(e.currentTarget); const k = $n.next(".kids"); k.toggle(); $n.find(".tog").text(k.is(":visible") ? "▾" : "▸"); this.pickCategory($n.data("cat")); });
			el.find(".acct").on("click", (e) => { e.stopPropagation(); this.pickAccount($(e.currentTarget).data("acc"), $(e.currentTarget).data("cat")); });
			if (this.body.find(".q-t24").val()) el.find(".kids").show();
		});
	}

	stateLabel(c) {
		if (c.accounts_state === "synchronized") return __("accounts synchronized");
		if (c.accounts_state === "confirmed_none") return __("confirmed: no accounts in T24") + " (" + String(c.accounts_checked_on || "").slice(0, 10) + ")";
		if (c.accounts_state === "not_synchronized") return __("accounts exist in T24 but are not synchronized");
		return __("accounts not checked in T24");
	}
	findCat(name) { for (const g of this.dir.groups) for (const c of g.categories) if (c.name === name) return c; }
	pickCategory(name) { const c = this.findCat(name); this.sel.t24 = { classification: c.classification, classification_source: c.classification_source, type: "P&L Category", category: c.name, code: c.category_code, desc: c.description, company: c.t24_company }; this.renderDetails(); }
	pickAccount(name, cat) { const c = this.findCat(cat); const a = c.accounts.find((x) => x.name === name); this.sel.t24 = { classification: c.classification, classification_source: c.classification_source, type: "Internal Account", account: a.name, ref: a.t24_record_id, desc: a.description, currency: a.currency, company: a.t24_company, category: c.name, code: c.category_code, catdesc: c.description }; this.renderDetails(); }

	renderDetails() {
		const a = this.sel.acc, t = this.sel.t24, m = this.sel.mapping;
		const el = this.detailsEl;
		this.assetCat.$wrapper.detach();
		const row = (k, v) => `<tr><th style="width:42%">${__(k)}</th><td dir="auto">${v}</td></tr>`;
		let h = `<div class="muted mb-1">${__("ERPNext account")}</div>`;
		h += a ? `<table class="table table-sm table-bordered">${row("Account", `<span dir="ltr">${esc(a.account_number || "")}</span> ${esc(a.account_name)}`)}${row("Account Type", esc(a.account_type))}${row("Accounting Classification", esc(a.root_type))}${row("Currency", esc(a.account_currency))}${row("Mapping Status", badge(a.mapping_status))}</table>` : `<p class="muted">${__("Select a leaf account in the ERPNext tree.")}</p>`;
		if (a && a.mappings.length) {
			h += `<div class="muted">${__("Existing mappings")}</div>` + a.mappings.map((x) => `<div class="node ${m && m.name === x.name ? "sel" : ""} mrow" data-m="${esc(x.name)}"><span dir="ltr">${esc(x.name)}</span> ${esc(__(x.t24_target_type))} ${esc(x.t24_account_ref || x.t24_category_code || "")} ${x.asset_category ? `[${esc(x.asset_category)}]` : ""} ${esc(x.direction || "")} ${badge(x.approval_status)} ${x.currency_mismatch ? badge("Invalid") : ""}</div>`).join("");
		}
		h += `<div class="muted mt-3 mb-1">${__("T24 target")}</div>`;
		h += t ? `<table class="table table-sm table-bordered">${row("Mapping Type", esc(__(t.type)))}${row("T24 Category", `<span dir="ltr">${esc(t.code)}</span> ${esc(t.catdesc || t.desc || "")}`)}${t.ref ? row("T24 Account", `<span dir="ltr">${esc(t.ref)}</span>`) : ""}${row("Currency", esc(t.currency || (a ? a.account_currency + " (" + __("entered by user") + ")" : "")))}${row("Accounting Classification", esc(__(t.classification || "Unknown")) + (t.classification_source ? ` <span class="muted">(${esc(t.classification_source)})</span>` : ""))}</table>` : `<p class="muted">${__("Select a T24 category (P&L Category target) or account (Internal Account target).")}</p>`;
		if (a && t && a.account_currency && t.currency) h += t.currency === a.account_currency ? `<div class="text-success">✔ ${__("Currency compatible")}</div>` : `<div class="text-danger">✖ ${__("Currency mismatch")}: ${esc(a.account_currency)} / ${esc(t.currency)}</div>`;
		const src = m || {};
		h += `<div class="mt-2"><div class="row"><div class="col-6"><label class="muted">${__("Transaction Code")}</label><input class="form-control input-sm f-tc" dir="ltr" value="${esc(src.transaction_code)}"></div>
			<div class="col-6"><label class="muted">${__("Debit/Credit Direction")}</label><select class="form-control input-sm f-dir"><option></option><option ${src.direction === "Debit" ? "selected" : ""} value="Debit">${__("Debit")}</option><option ${src.direction === "Credit" ? "selected" : ""} value="Credit">${__("Credit")}</option></select></div></div>
			<div class="row mt-1"><div class="col-6"><label class="muted">${__("Position Type")}</label><input class="form-control input-sm f-pos" dir="ltr" value="${esc(src.position_type)}"></div>
			<div class="col-6 ac-slot"></div></div></div>`;
		el.html(h);
		this.assetCat.$wrapper.appendTo(el.find(".ac-slot")); this.assetCat.set_value(src.asset_category || "");
		const mm = m ? `<table class="table table-sm table-bordered mt-2">${row("Mapping Status", badge(m.mapping_status))}${row("Verification Status", badge(m.verification_status))}${row("Approval Status", badge(m.approval_status))}${m.validation_message ? row("Validation", esc(m.validation_message)) : ""}</table>` : "";
		el.append(mm + `<div class="mt-2 btns"></div><div class="suggest mt-3"></div>`);
		const btn = (label, cls, fn) => $(`<button class="btn btn-xs ${cls} me-1 mb-1">${__(label)}</button>`).appendTo(el.find(".btns")).on("click", fn);
		el.find(".mrow").on("click", (e) => { const n = $(e.currentTarget).data("m"); this.sel.mapping = a.mappings.find((x) => x.name === n); this.renderDetails(); });
		btn("Create Mapping", "btn-primary", () => this.save(false));
		if (m) { btn("Edit Mapping", "btn-default", () => this.save(true)); btn("Remove Mapping", "btn-default", () => frappe.confirm(__("Remove this mapping?"), () => this.act("remove"))); btn("Verify Mapping", "btn-default", () => this.act("verify")); btn("Approve Mapping", "btn-success", () => this.act("approve")); btn("Reject Mapping", "btn-danger", () => this.act("reject")); }
		btn("Suggest Mappings", "btn-default", () => this.suggest());
	}

	vals() {
		const t = this.sel.t24 || {}, a = this.sel.acc;
		return { erpnext_company: this.company.get_value(), erpnext_account: a.name, asset_category: this.assetCat.get_value() || null, t24_target_type: t.type,
			t24_account: t.type === "Internal Account" ? t.account : null, t24_category: t.category, t24_company: t.company,
			currency: t.type === "P&L Category" ? a.account_currency : t.currency, transaction_code: this.detailsEl.find(".f-tc").val(),
			direction: this.detailsEl.find(".f-dir").val(), position_type: this.detailsEl.find(".f-pos").val() };
	}

	save(edit) {
		if (!this.sel.acc) return frappe.msgprint(__("Select an ERPNext account."));
		if (!this.sel.t24) return frappe.msgprint(__("Select a T24 target."));
		this.call("save_mapping", { values: this.vals(), name: edit ? this.sel.mapping.name : null }).then((r) => {
			frappe.show_alert({ message: `${r.message.name}: ${__(r.message.mapping_status)}`, indicator: r.message.mapping_status === "Validated" ? "green" : "orange" });
			this.afterChange(r.message.name);
		});
	}

	act(what) {
		const n = this.sel.mapping.name;
		const p = what === "remove" ? this.call("remove_mapping", { name: n }) : this.call("review_mapping", { name: n, action: what });
		p.then(() => { frappe.show_alert({ message: __("Done"), indicator: "green" }); this.afterChange(what === "remove" ? null : n); });
	}

	afterChange(mname) {
		const acc = this.sel.acc.name;
		this.call("get_account_tree", { company: this.company.get_value() }, false).then((r) => {
			this.accounts = r.message; this.sel.acc = this.accounts.find((x) => x.name === acc);
			this.sel.mapping = mname ? this.sel.acc.mappings.find((x) => x.name === mname) : null;
			this.renderTree(); this.renderDetails(); this.loadStats(); this.loadDirectory();
		});
	}

	suggest() {
		if (!this.sel.acc) return frappe.msgprint(__("Select an ERPNext account."));
		this.call("suggest_mappings", { company: this.company.get_value(), account: this.sel.acc.name, asset_category: this.assetCat.get_value() || null, connection: this.conn() || null }).then((r) => {
			const S = r.message, box = this.detailsEl.find(".suggest");
			box.html(`<div class="muted">${__("Suggestions (unverified, nothing is saved)")}</div>` + (S.length ? S.map((s, i) => `<div class="border rounded p-2 mb-1"><b dir="ltr">${esc(s.account_reference || s.category_code)}</b> ${esc(s.category_description)} <span class="muted">${esc(__(s.t24_target_type))} ${esc(s.currency || "")}</span><div class="muted">${esc(s.reason)}</div>${s.currency_note ? `<div class="text-danger muted">${esc(s.currency_note)}</div>` : ""}${s.classification_note ? `<div class="text-warning muted">${esc(s.classification_note)}</div>` : ""}<div class="muted">${esc(__(s.classification))}</div><button class="btn btn-xs btn-default use" data-i="${i}">${__("Use as target")}</button></div>`).join("") : `<p class="muted">${__("No suggestion has two independent signals.")}</p>`));
			box.find(".use").on("click", (e) => {
				const s = S[$(e.currentTarget).data("i")];
				this.sel.t24 = s.t24_target_type === "Internal Account" ? { type: s.t24_target_type, account: s.t24_account, ref: s.account_reference, currency: s.currency, category: s.t24_category, code: s.category_code, catdesc: s.category_description }
					: { type: s.t24_target_type, category: s.t24_category, code: s.category_code, desc: s.category_description };
				this.sel.t24.company = (this.dir && this.dir.groups.flatMap((g) => g.categories).find((c) => c.name === s.t24_category) || {}).t24_company;
				this.renderDetails();
			});
		});
	}
}
