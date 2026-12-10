frappe.pages["customer-dashboard"].on_page_load = function (wrapper) {
	wrapper.cd = new CustomerDashboard(frappe.ui.make_app_page({ parent: wrapper, title: __("Customer Dashboard"), single_column: true }));
};
frappe.pages["customer-dashboard"].on_page_show = function (wrapper) {
	const c = frappe.get_route()[1];
	if (c) wrapper.cd.load(decodeURIComponent(c));
};

const CD_API = "lbi_core_banking_integration.dwh.customer360.";

class CustomerDashboard {
	constructor(page) {
		this.page = page;
		this.field = page.add_field({ fieldname: "customer", label: __("T24 Customer"), fieldtype: "Link", options: "T24 Customer",
			change: () => { const v = this.field.get_value(); if (v && v !== this.name) frappe.set_route("customer-dashboard", v); } });
		this.body = $('<div class="cd p-3"></div>').appendTo(page.main);
		this.style();
		this.body.html(`<div class="cd-empty">${__("Select a T24 customer to open the dashboard.")}</div>`);
	}

	style() {
		if ($("#cd-style").length) return;
		$(`<style id="cd-style">
		.cd{--cd-amber:#f59e0b;--cd-amber-d:#b45309;--cd-green:#16a34a;--cd-red:#dc2626;--cd-navy:#0f2a43;--cd-teal:#0e7490}
		.cd-empty{padding:48px;text-align:center;color:var(--text-muted)}
		.cd-hero{border-radius:16px;padding:20px 22px;background:linear-gradient(120deg,var(--cd-navy),var(--cd-teal));color:#fff;display:flex;gap:20px;flex-wrap:wrap;align-items:center;margin-bottom:16px}
		.cd-av{width:64px;height:64px;border-radius:50%;background:rgba(255,255,255,.16);border:2px solid rgba(255,255,255,.5);display:flex;align-items:center;justify-content:center;font-size:22px;font-weight:700;flex:none}
		.cd-hero h2{margin:0;font-size:22px;color:#fff;font-weight:700}
		.cd-chip{display:inline-block;padding:3px 10px;border-radius:999px;background:rgba(255,255,255,.16);font-size:12px;margin:6px 6px 0 0;color:#fff}
		[dir=rtl] .cd-chip{margin:6px 0 0 6px}
		.cd-kpis{display:grid;grid-template-columns:repeat(4,minmax(86px,1fr));gap:10px;margin-inline-start:auto;flex:1 1 360px;max-width:520px}
		.cd-kpi{background:rgba(255,255,255,.12);border-radius:12px;padding:10px 12px;text-align:center}
		.cd-kpi b{display:block;font-size:22px;font-variant-numeric:tabular-nums}.cd-kpi span{font-size:11px;opacity:.85}
		.cd-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px}
		.cd-c{background:var(--card-bg);border:1px solid var(--border-color);border-radius:16px;padding:16px;box-shadow:var(--shadow-sm);min-width:0}
		.cd-c.wide{grid-column:span 2}@media(max-width:760px){.cd-c.wide{grid-column:auto}}
		.cd-c h5{margin:0 0 12px;font-size:14px;font-weight:700;display:flex;align-items:center;gap:8px;justify-content:space-between}
		.cd-c h5 .t{display:flex;align-items:center;gap:8px}.cd-c h5 svg{width:18px;height:18px;color:var(--cd-amber-d)}
		.cd-row{display:flex;justify-content:space-between;gap:10px;padding:8px 0;border-bottom:1px solid var(--border-color);font-size:13px;align-items:center}.cd-row:last-child{border-bottom:0}
		.cd-muted{color:var(--text-muted);font-size:12px}
		.cd-acc{display:flex;justify-content:space-between;align-items:center;padding:12px;border-radius:12px;background:var(--control-bg);margin-bottom:8px}
		.cd-ccy{display:inline-block;min-width:42px;text-align:center;padding:2px 8px;border-radius:8px;background:#fef3c7;color:var(--cd-amber-d);font-weight:700;font-size:12px}
		.cd-num{font-variant-numeric:tabular-nums;font-weight:700;font-size:16px}
		.cd-card{border-radius:14px;padding:16px;color:#fff;background:linear-gradient(135deg,#1e293b,#b45309);margin-bottom:10px;position:relative;overflow:hidden}
		.cd-card .no{font-size:17px;letter-spacing:2px;margin:18px 0 10px;direction:ltr;text-align:start;font-variant-numeric:tabular-nums}
		.cd-card .sm{font-size:12px;opacity:.9;display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap}
		.cd-tx{display:flex;gap:12px;align-items:center;padding:9px 0;border-bottom:1px solid var(--border-color)}.cd-tx:last-child{border-bottom:0}
		.cd-ic{width:34px;height:34px;border-radius:50%;display:flex;align-items:center;justify-content:center;flex:none;font-weight:700}
		.cd-in{background:#dcfce7;color:var(--cd-green)}.cd-out{background:#fee2e2;color:var(--cd-red)}.cd-na{background:var(--control-bg);color:var(--text-muted)}
		.cd-tx .mid{flex:1;min-width:0}.cd-tx .mid div:first-child{font-size:13px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
		.cd-amt{font-variant-numeric:tabular-nums;font-weight:700;font-size:13px;direction:ltr}
		.cd-pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:11px;font-weight:600}
		.p-ok{background:#dcfce7;color:#166534}.p-no{background:var(--control-bg);color:var(--text-muted)}.p-wr{background:#fef3c7;color:#92400e}.p-lk{background:#e0e7ff;color:#3730a3}
		.cd-ring{width:84px;height:84px;flex:none}
		.cd-kycg{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:4px 28px}.cd-gt{font-weight:700;font-size:12px;color:var(--cd-amber-d);margin:10px 0 2px;text-transform:none}
		.cd-sk{height:120px;border-radius:16px;background:linear-gradient(90deg,var(--control-bg),var(--card-bg),var(--control-bg));background-size:200% 100%;animation:cdsk 1.4s infinite}
		@keyframes cdsk{from{background-position:200% 0}to{background-position:-200% 0}}
		@media(prefers-reduced-motion:reduce){.cd-sk{animation:none}}
		.cd .btn:focus-visible{outline:2px solid var(--cd-amber);outline-offset:2px}
		</style>`).appendTo("head");
	}

	call(m, args, freeze) { return frappe.call({ method: CD_API + m, args: Object.assign({ t24_customer: this.name }, args || {}), freeze: !!freeze }); }
	e(v) { return frappe.utils.escape_html(String(v ?? "")); }
	svg(p) { return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${p}</svg>`; }
	icon(n) {
		return { wallet: this.svg('<path d="M3 7h16a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z"/><path d="M3 7l12-3v3"/><circle cx="17" cy="13" r="1"/>'),
			card: this.svg('<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20"/>'), user: this.svg('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>'),
			shield: this.svg('<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6l8-3z"/><path d="M9 12l2 2 4-4"/>'), swap: this.svg('<path d="M7 7h13l-3-3M17 17H4l3 3"/>'),
			chart: this.svg('<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>'), pie: this.svg('<path d="M21 12A9 9 0 1 1 12 3v9h9z"/>'), phone: this.svg('<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z"/>'),
			bolt: this.svg('<path d="M13 2L4 14h7l-1 8 9-12h-7l1-8z"/>') }[n];
	}

	load(name) {
		this.name = name;
		this.field.set_value(name);
		this.body.html(`<div class="cd-sk" style="height:110px;margin-bottom:16px"></div><div class="cd-grid">${'<div class="cd-sk"></div>'.repeat(6)}</div>`);
		Promise.all([this.call("get_summary_tab"), frappe.call({ method: "lbi_core_banking_integration.customers.get_customer_360", args: { t24_customer: name } }).catch(() => null)])
			.then(([s, c]) => this.render(s.message, c && c.message))
			.catch(() => this.body.html(`<div class="alert alert-warning">${__("You do not have permission to view banking data for this customer.")}</div>`));
	}

	pill(status) {
		const m = { Available: ["p-ok", "Available"], "Returned but empty": ["p-no", "Returned but empty"], "Not returned by T24": ["p-no", "Not returned by T24"], "Not yet fetched": ["p-wr", "Not yet fetched"], "Excluded by policy": ["p-wr", "Excluded by policy"], Restricted: ["p-lk", "Restricted"] }[status] || ["p-no", status];
		return `<span class="cd-pill ${m[0]}">${__(m[1])}</span>`;
	}
	kv(a, b) { const v = b === null || b === undefined || String(b).trim() === ""; return `<div class="cd-row"><span class="cd-muted">${a}</span><span dir="auto">${v ? `<span class="cd-muted">${__("Not Available")}</span>` : this.e(b)}</span></div>`; }

	ring(done, total) {
		const pct = total ? Math.round((100 * done) / total) : 0, r = 34, c = 2 * Math.PI * r, off = c * (1 - pct / 100);
		return `<svg class="cd-ring" viewBox="0 0 84 84" role="img" aria-label="${pct}%"><circle cx="42" cy="42" r="${r}" fill="none" stroke="var(--control-bg)" stroke-width="9"/><circle cx="42" cy="42" r="${r}" fill="none" stroke="#f59e0b" stroke-width="9" stroke-linecap="round" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${off.toFixed(1)}" transform="rotate(-90 42 42)"/><text x="42" y="47" text-anchor="middle" font-size="17" font-weight="700" fill="currentColor">${pct}%</text></svg>`;
	}

	render(d, crm) {
		const p = d.profile, k = d.kyc, e = (v) => this.e(v);
		const initials = (p.mnemonic || p.customer || "").toString().replace(/\W/g, "").slice(0, 2).toUpperCase() || "CU";
		const accTiles = d.balances.length ? d.balances.map((b) => `<div class="cd-acc"><div><span class="cd-ccy">${e(b.currency)}</span> <span class="cd-muted" dir="ltr">${e(b.account)}</span></div><div class="cd-num" dir="ltr">${b.balance === null ? "-" : e(b.balance)}</div></div>`).join("") : `<div class="cd-muted">${__("No verified accounts.")}</div>`;
		const cards = d.cards.length ? d.cards.map((c) => `<div class="cd-card"><div class="sm"><span>${e(c.type)}</span><span>${e(c.status)}</span></div><div class="no">${e(String(c.card).replace(/^[A-Z]+\./, "").replace(/(.{4})(?=.)/g, "$1 "))}</div><div class="sm"><span dir="ltr">${e(c.account)}</span><span>${e(c.currency)}</span></div></div>`).join("") : `<div class="cd-muted">${__("No cards found for the checked accounts.")}</div>`;
		const tx = d.recent.length ? d.recent.map((m) => {
			const neg = m.sign === "Negative", pos = m.sign === "Positive";
			return `<div class="cd-tx"><div class="cd-ic ${pos ? "cd-in" : neg ? "cd-out" : "cd-na"}">${pos ? "↓" : neg ? "↑" : "•"}</div><div class="mid"><div>${e(m.classification ? __(m.classification) : (m.narrative || m.code))}</div><div class="cd-muted" dir="ltr">${e(m.date)} · ${e(m.reference || "")}</div></div><div class="cd-amt" style="color:${pos ? "var(--cd-green)" : neg ? "var(--cd-red)" : "inherit"}">${pos ? "+" : ""}${e(String(m.amount || "").replace(/^-/, "−"))} ${e(m.currency)}</div></div>`;
		}).join("") : `<div class="cd-muted">${__("No stored movements. Use the Financial Movements tab to fetch them.")}</div>`;
		const kyc = k.groups.map((g) => `<div class="cd-grp"><div class="cd-gt">${__(g.title)}</div>` + g.items.filter((i) => i.item !== "Customer number").map((i) => `<div class="cd-row"><span>${__(i.item)}</span><span dir="auto">${i.value ? e(i.value) + " " : ""}${this.pill(i.status)}</span></div>`).join("") + `</div>`).join("");
		const docs = k.documents.length ? k.documents.map((x) => `<span class="cd-pill p-ok" title="${e(x.document_type)}">${e(x.type_description || x.document_type)}</span>`).join(" ") : `<span class="cd-muted">${k.documents_checked ? __("T24 returned no document records for this customer") : __("Not yet queried: use Fetch KYC documents")}</span>`;
		const comms = ((crm && crm.crm && crm.crm.communications) || []).slice(0, 5);
		const inter = comms.length ? comms.map((c) => `<div class="cd-row"><span dir="ltr">${e(String(c.communication_date || "").slice(0, 10))}</span><span>${e(c.subject || "")}</span></div>`).join("") : `<div class="cd-muted">${__("No CRM communications.")}</div>`;
		const kpi = (n, l) => `<div class="cd-kpi"><b dir="ltr">${n}</b><span>${l}</span></div>`;
		this.body.html(`
			<div class="alert alert-warning py-1" style="border-radius:12px">${e(d.scope_note)}</div>
			<div class="cd-hero"><div class="cd-av" aria-hidden="true">${e(initials)}</div>
				<div style="min-width:200px"><h2 dir="auto">${e(p.name || p.customer)}</h2><div class="cd-muted" style="color:rgba(255,255,255,.8)" dir="ltr">${e(p.customer)}${p.mnemonic ? " · " + e(p.mnemonic) : ""}</div>
				<div>${[p.client_status, p.target_group, p.sector, p.nationality].filter(Boolean).map((x) => `<span class="cd-chip">${e(x)}</span>`).join("")}</div></div>
				<div class="cd-kpis">${kpi(d.accounts_total, __("accounts"))}${kpi(d.cards.length, __("Bank cards"))}${kpi(k.with_source ? Math.round((100 * k.available) / k.with_source) + "%" : "-", "KYC")}${kpi(d.stored_entries, __("Stored movements"))}</div></div>
			<div class="cd-grid">
				<div class="cd-c"><h5><span class="t">${this.icon("wallet")}${__("Balances by account")}</span></h5>${accTiles}<div class="cd-muted">${__("ONLINE.ACTUAL.BAL as returned by T24: meaning and date unverified; never added together.")}</div></div>
				<div class="cd-c"><h5><span class="t">${this.icon("card")}${__("Bank cards")}</span></h5>${cards}<div class="cd-muted">${__("Expiry, holder and limits are not available from T24.")}</div></div>
				<div class="cd-c"><h5><span class="t">${this.icon("swap")}${__("Recent Transactions")}</span><a href="#" class="cd-more cd-muted">${__("View all")}</a></h5>${tx}</div>
				<div class="cd-c"><h5><span class="t">${this.icon("chart")}${__("Entries per month")}</span></h5><div class="cd-bar"></div><div class="cd-muted">${__("Counts only; amounts appear after classification is approved.")}</div></div>
				<div class="cd-c"><h5><span class="t">${this.icon("pie")}${__("Movement distribution")}</span></h5><div class="cd-pie"></div><div class="cd-muted">${d.classification_active ? __("By approved classification.") : __("By sign as returned (classification not approved).")}</div></div>
				<div class="cd-c"><h5><span class="t">${this.icon("user")}${__("Customer Information")}</span></h5>
					${this.kv(__("Nationality"), p.nationality)}${this.kv(__("Country of residence"), p.residence)}${this.kv(__("Sector"), p.sector)}${this.kv(__("Industry"), p.industry)}${this.kv(__("Account officer"), p.account_officer)}${this.kv(__("Customer since"), p.customer_since)}</div>
				<div class="cd-c wide"><h5><span class="t">${this.icon("shield")}${__("KYC Information")}</span>${d.can_fetch ? `<button class="btn btn-xs btn-primary cd-docs">${__("Fetch KYC data (read-only)")}</button>` : ""}</h5>
					<div style="display:flex;gap:16px;align-items:center;flex-wrap:wrap;margin-bottom:10px">${this.ring(k.available, k.with_source)}<div><b>${k.available} / ${k.with_source}</b> <span class="cd-muted">${__("fields available")}</span><div style="margin-top:6px">${docs}</div></div></div>
					<div class="cd-kycg">${kyc}</div><div class="cd-muted" style="margin-top:8px">${e(k.note)}</div></div>
				<div class="cd-c"><h5><span class="t">${this.icon("phone")}${__("Last interactions (CRM)")}</span></h5>${inter}</div>
				<div class="cd-c"><h5><span class="t">${this.icon("bolt")}${__("Quick Links")}</span></h5><div style="display:flex;gap:8px;flex-wrap:wrap">
					<button class="btn btn-sm btn-default cd-360">Customer 360</button><button class="btn btn-sm btn-default cd-mov">${__("Financial Movements")}</button><button class="btn btn-sm btn-default cd-ref">${__("Refresh Customer")}</button><button class="btn btn-sm btn-default cd-acc">${__("Sync Customer Accounts")}</button></div></div>
			</div>`);
		const go360 = (tab) => { frappe.route_options = null; frappe.set_route("customer-360", this.name); };
		this.body.find(".cd-360, .cd-mov, .cd-more").on("click", (ev) => { ev.preventDefault(); go360(); });
		const sync = (m, msg) => frappe.call({ method: "lbi_core_banking_integration.customers." + m, args: { cif: String(this.name).split("::").pop(), connection: String(this.name).split("::")[0] }, freeze: true }).then(() => { frappe.show_alert({ message: __(msg), indicator: "green" }); this.load(this.name); });
		this.body.find(".cd-ref").on("click", () => sync("sync_customer", "Customer refreshed"));
		this.body.find(".cd-acc").on("click", () => sync("sync_customer_accounts", "Accounts synchronized"));
		this.body.find(".cd-docs").on("click", () => this.call("fetch_kyc", {}, true).then((r) => { const m = r.message, pr = m.profile || {}, dc = m.documents || {}; frappe.msgprint({ title: __("KYC data"), indicator: pr.ok && dc.ok ? "green" : "orange", message: `${__("Personal groups fetched")}: ${e((pr.groups || []).join(", ") || "-")}${pr.message ? "<br>" + e(pr.message) : ""}<br>${__("Documents returned")}: ${dc.documents} &nbsp; ${__("New")}: ${dc.new}${dc.message ? "<br>" + e(dc.message) : ""}` }); this.load(this.name); }));
		try {
			const bar = this.body.find(".cd-bar")[0], pie = this.body.find(".cd-pie")[0];
			if (d.monthly.labels.length && frappe.Chart) new frappe.Chart(bar, { type: "bar", height: 170, colors: ["#f59e0b"], barOptions: { spaceRatio: 0.45 }, data: { labels: d.monthly.labels, datasets: [{ values: d.monthly.values }] } });
			else $(bar).html(`<span class="cd-muted">${__("No stored movements.")}</span>`);
			const keys = Object.keys(d.distribution);
			if (keys.length && frappe.Chart) new frappe.Chart(pie, { type: "donut", height: 170, colors: ["#f59e0b", "#0e7490", "#16a34a", "#94a3b8"], data: { labels: keys.map((x) => __(x)), datasets: [{ values: keys.map((x) => d.distribution[x]) }] } });
			else $(pie).html(`<span class="cd-muted">${__("No stored movements.")}</span>`);
		} catch (err) { /* charts are optional */ }
	}
}
