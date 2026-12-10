frappe.pages["customer-360"].on_page_load = function (wrapper) {
	const css = "/assets/lbi_core_banking_integration/css/customer_360.css";
	if (!$("#c360-stylesheet").length) {
		$('<link id="c360-stylesheet" rel="stylesheet" href="' + css + '">').appendTo("head");
	}
	frappe.require("lbi_core_banking_integration/css/customer_360.css");
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Customer 360"), single_column: true });
	wrapper.c360 = new Customer360(page);
};
frappe.pages["customer-360"].on_page_show = function (wrapper) {
	const c = frappe.get_route()[1] || frappe.utils.get_query_params?.().customer || frappe.route_options?.customer;
	if (c) wrapper.c360.load(decodeURIComponent(c));
};

const API = "lbi_core_banking_integration.customers.";
const DWH = "lbi_core_banking_integration.dwh.customer360.";
const TABS = [
	["overview", "Overview"],
	["profile", "Customer Profile"],
	["kyc", "KYC"],
	["accounts", "Accounts & Balances"],
	["transactions", "Transactions"],
	["cards", "Cards & Products"],
	["analytics", "Analytics"],
	["crm", "CRM Activities"],
	["quality", "Data Quality"],
	["sync", "Synchronization History"],
];

class Customer360 {
	constructor(page) {
		this.page = page;
		this.kycSection = 0;
		this.loaded = {};
		this.summary = null;
		this.field = page.add_field({
			fieldname: "customer",
			label: __("T24 Customer"),
			fieldtype: "Link",
			options: "T24 Customer",
			change: () => {
				const v = this.field.get_value();
				if (v && v !== this.name) this.load(v);
			},
		});
		$(page.main).addClass("c360-page-root");
		this.body = $('<div class="c360-page"></div>').appendTo(page.main);
		this.body.html(`<p class="text-muted p-3">${__("Select a T24 customer.")}</p>`);
		this.ensureFonts();
	}

	ensureFonts() {
		if (document.getElementById("c360-fonts")) return;
		const link = document.createElement("link");
		link.id = "c360-fonts";
		link.rel = "stylesheet";
		link.href =
			"https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+Arabic:wght@400;500;600;700&family=IBM+Plex+Sans:wght@400;500;600;700&display=swap";
		document.head.appendChild(link);
	}

	call(method, args, freeze = true) {
		return frappe.call({ method: API + method, args, freeze });
	}

	bcall(m, args, freeze = true) {
		return frappe.call({
			method: DWH + m,
			args: Object.assign({ t24_customer: this.name }, args || {}),
			freeze,
		});
	}

	esc(v) {
		return frappe.utils.escape_html(String(v ?? ""));
	}

	load(name) {
		this.name = name;
		this.field.set_value(name);
		this.loaded = {};
		this.summary = null;
		this.accounts = null;
		this.body.html(`<div class="c360-main"><div class="c360-skel"></div></div>`);
		this.call("get_customer_360", { t24_customer: name }).then((r) => {
			this.data = r.message;
			this.render();
		});
	}

	val(section, needles) {
		const list = this.data[section] || [];
		for (const needle of [].concat(needles)) {
			const n = String(needle).toLowerCase();
			const row = list.find((i) => String(i.label || "").toLowerCase().includes(n));
			if (row) {
				const v = String(row.value ?? "").trim();
				if (v && v.toUpperCase() !== "NULL") return v;
			}
		}
		return "";
	}

	initials(name) {
		const parts = String(name || "?").trim().split(/\s+/).filter(Boolean);
		if (!parts.length) return "?";
		if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
		return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
	}

	displayName() {
		return this.val("basic", ["Full Name", "Short Name"]) || this.val("overview", ["Customer Name"]) || this.name;
	}

	kycPill(status) {
		const st = {
			"Not yet fetched": "yellow",
			Available: "green",
			"Returned but empty": "gray",
			"Not returned by T24": "gray",
			"Excluded by policy": "orange",
			Restricted: "orange",
		};
		const tone = st[status] || "gray";
		return `<span class="indicator-pill ${tone}">${__(status)}</span>`;
	}

	panel(title, body, extra = "") {
		return `<section class="c360-panel"><header class="c360-panel-h"><span>${__(title)}</span>${extra}</header><div class="c360-panel-b">${body}</div></section>`;
	}

	denied(el) {
		el.html(`<div class="alert alert-warning">${__("You do not have permission to view banking data for this customer.")}</div>`);
	}

	unavailable(rows, html) {
		return rows === null ? `<span class="text-muted">${__("No permission")}</span>` : html;
	}

	grid(cols, rows, empty, tableClass = "c360-table") {
		if (!rows || !rows.length) return `<p class="c360-fine">${this.esc(empty || __("None"))}</p>`;
		const head = cols.map((c) => `<th scope="col">${__(c[1])}</th>`).join("");
		const body = rows
			.map(
				(r) =>
					`<tr>${cols
						.map((c) => {
							const cell = c[2] ? c[2](r) : this.esc(r[c[0]] ?? "");
							return `<td dir="auto">${cell}</td>`;
						})
						.join("")}</tr>`
			)
			.join("");
		return `<div class="c360-table-wrap"><table class="${tableClass}"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
	}

	table(cols, rows, doctype) {
		if (!rows || !rows.length) return `<span class="text-muted">${__("None")}</span>`;
		const head = cols.map((c) => `<th>${__(c[1])}</th>`).join("");
		const body = rows
			.map((r) => {
				const cells = cols.map((c, i) => {
					const v = this.esc(String(r[c[0]] ?? ""));
					if (i === 0 && doctype) {
						return `<td><a href="/app/${frappe.router.slug(doctype)}/${encodeURIComponent(r.name)}">${v || r.name}</a></td>`;
					}
					return `<td>${v}</td>`;
				});
				return `<tr>${cells.join("")}</tr>`;
			})
			.join("");
		return `<div class="c360-table-wrap"><table class="c360-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
	}

	kvGrid(items) {
		return `<div class="c360-fields">${items
			.map((i) => {
				const v = String(i.value ?? "").trim();
				const shown = !v || v.toUpperCase() === "NULL" ? `<span class="text-muted">${__("Not Available")}</span>` : this.esc(v);
				return `<div class="c360-field"><div class="c360-field-l">${this.esc(i.label)}</div><div class="c360-field-v" dir="auto">${shown}</div></div>`;
			})
			.join("")}</div>`;
	}

	sectionBlock(title, items) {
		return this.panel(title, this.kvGrid(items));
	}

	render() {
		const d = this.data;
		const name = this.displayName();
		const facts = [
			[__("Customer ID / CIF"), this.val("overview", ["Customer ID", "Customer Number"]) || d.sync.cif || "", "ltr"],
			[__("Mnemonic"), this.val("basic", ["Mnemonic"]), "ltr"],
			[__("Status"), this.val("overview", ["Client Status", "Customer Status"]) || "", "auto"],
			[__("Segment"), this.val("classification", ["Customer Segment", "Target Group"]), "auto"],
			[__("Account Officer"), this.val("overview", ["Account Officer"]), "auto"],
			[__("Branch"), this.val("overview", ["Branch"]), "auto"],
			[__("Last Synchronization"), d.sync.last ? String(d.sync.last).slice(0, 19) : "", "ltr"],
			[__("Connection Profile"), d.sync.connection || "", "ltr"],
		];
		const factsHtml = facts.map(([l, v, dir]) => `<div class="c360-fact"><span class="c360-fact-l">${l}</span><span class="c360-fact-v" dir="${dir}">${v ? this.esc(v) : "—"}</span></div>`).join("");
		const tabHtml = TABS.map(([k, l], i) => `<button type="button" role="tab" class="${i ? "" : "is-active"}" data-tab="${k}" aria-selected="${i ? "false" : "true"}" tabindex="${i ? "-1" : "0"}">${__(l)}</button>`).join("");
		const panes = TABS.map(([k], i) => `<div class="c360-pane" data-pane="${k}" ${i ? 'style="display:none"' : ""}></div>`).join("");

		this.body.html(`
			<p class="c360-banner" dir="auto">${__(
				"Extracted banking data is read-only towards T24. Balances are shown per account and currency and are never added together."
			)}</p>
			<header class="c360-mast">
				<div class="c360-mast-main">
					<div class="c360-who">
						<div class="c360-avatar" aria-hidden="true">${this.esc(this.initials(name))}</div>
						<div>
							<p class="c360-eyebrow">${__("Read-only towards T24")}</p>
							<h1 class="c360-name" dir="auto">${this.esc(name)}</h1>
							<p class="c360-riskline">${__("Authorized risk ratings are not shown on this page unless your role may view them in KYC.")}</p>
						</div>
					</div>
					<div class="c360-mast-actions">
						<button type="button" class="btn btn-sm c360-btn-primary c360-refresh">${__("Refresh Customer")}</button>
						<div class="c360-menu-wrap">
							<button type="button" class="btn btn-sm btn-default c360-btn-ghost c360-menu-btn" aria-haspopup="true" aria-expanded="false">${__("More actions")}</button>
							<div class="c360-menu" hidden></div>
						</div>
					</div>
				</div>
				<div class="c360-facts">${factsHtml}</div>
			</header>
			<nav class="c360-tabs" role="tablist" aria-label="${__("Customer 360")}">${tabHtml}</nav>
			<div class="c360-main">${panes}</div>`);

		this.body.find('[data-pane="profile"]').html(this.buildProfilePane());
		this.body.find('[data-pane="crm"]').html(this.buildCrmPane());
		this.body.find('[data-pane="sync"]').html(this.buildSyncPane());
		this.bindTabs();
		this.buildActionsMenu();
		this.tab("overview");
	}

	buildProfilePane() {
		const d = this.data;
		return [
			this.sectionBlock(__("Customer Overview"), d.overview),
			`<div class="c360-split">${this.sectionBlock(__("Basic Information"), d.basic)}${this.sectionBlock(__("Customer Classification"), d.classification)}</div>`,
			`<div class="c360-split">${this.sectionBlock(__("Contact Information"), d.contact)}${this.sectionBlock(__("Address Information"), d.address)}</div>`,
			this.sectionBlock(__("Electronic Banking Services"), d.electronic),
		].join("");
	}

	buildCrmPane() {
		const crm = this.data.crm;
		const R = (rows, cols, dt) => this.unavailable(rows, this.table(cols, rows, dt));
		const notes = crm.notes.length
			? crm.notes.map((n) => `<div class="c360-row"><span dir="auto">${this.esc(n.content)}</span><span class="c360-fine">${this.esc(n.owner)}</span></div>`).join("")
			: `<span class="text-muted">${__("Not Available")}</span>`;
		return [
			this.panel(__("Leads"), R(crm.leads, [["name", "Lead"], ["lead_name", "Name"], ["status", "Status"]], "Lead")),
			this.panel(__("Contacts"), R(crm.contacts, [["name", "Contact"], ["email_id", "Email"], ["mobile_no", "Mobile"]], "Contact")),
			this.panel(__("Communication History"), R(crm.communications, [["name", "Communication"], ["subject", "Subject"], ["communication_date", "Date"]], "Communication")),
			this.panel(__("Follow-up Activities"), R(crm.followups, [["name", "ToDo"], ["description", "Description"], ["status", "Status"], ["date", "Due"]], "ToDo")),
			this.panel(__("Notes"), notes),
			this.panel(__("Opportunities"), R(crm.opportunities, [["name", "Opportunity"], ["party_name", "Party"], ["status", "Status"]], "Opportunity")),
			this.panel(__("Customer Requests"), R(crm.requests, [["name", "Issue"], ["subject", "Subject"], ["status", "Status"]], "Issue")),
			this.panel(__("Complaints"), R(crm.complaints, [["name", "Issue"], ["subject", "Subject"], ["status", "Status"]], "Issue")),
		].join("");
	}

	buildSyncPane() {
		const d = this.data;
		const hist =
			this.unavailable(
				d.history,
				this.table(
					[
						["name", "Log"],
						["sync_type", "Type"],
						["status", "Status"],
						["end_time", "End"],
						["retrieved_records", "Retrieved"],
						["failed_records", "Failed"],
					],
					(d.history || []).map((h) => ({ ...h, end_time: h.end_time ? String(h.end_time).slice(0, 19) : "" })),
					"T24 Sync Log"
				)
			) +
			this.kvGrid([
				{ label: __("Last Synchronization"), value: d.sync.last ? String(d.sync.last).slice(0, 19) : "" },
				{ label: __("Synchronization Status"), value: d.sync.status || "" },
				{ label: __("Connection Profile"), value: d.sync.connection || "" },
			]);
		return this.panel(__("Synchronization History"), hist);
	}

	bindTabs() {
		const root = this.body;
		root.find(".c360-tabs button").on("click", (e) => {
			e.preventDefault();
			this.tab($(e.currentTarget).data("tab"));
		});
		root.find(".c360-tabs button").on("keydown", (e) => {
			const btns = root.find(".c360-tabs button").toArray();
			const i = btns.indexOf(e.currentTarget);
			if (i < 0) return;
			let n = i;
			if (e.key === "Home") n = 0;
			else if (e.key === "End") n = btns.length - 1;
			else if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
				const dir = (document.documentElement.dir === "rtl" ? -1 : 1) * (e.key === "ArrowRight" ? 1 : -1);
				n = (i + dir + btns.length) % btns.length;
				e.preventDefault();
			} else return;
			btns[n].focus();
			this.tab($(btns[n]).data("tab"));
		});
	}

	tab(k) {
		this.body.find(".c360-tabs button").removeClass("is-active").attr({ "aria-selected": "false", tabindex: "-1" });
		const active = this.body.find(`.c360-tabs button[data-tab="${k}"]`).addClass("is-active").attr({ "aria-selected": "true", tabindex: "0" });
		this.body.find(".c360-pane").hide().filter(`[data-pane="${k}"]`).show();
		const loaders = {
			overview: "load_overview",
			kyc: "load_kyc",
			accounts: "load_accounts",
			transactions: "load_transactions",
			cards: "load_cards",
			analytics: "load_analytics",
			quality: "load_quality",
		};
		if (loaders[k] && !this.loaded[k]) {
			this.loaded[k] = true;
			this[loaders[k]]();
		}
		if (!loaders[k] && k !== "profile" && k !== "crm" && k !== "sync") active.focus();
	}

	buildActionsMenu() {
		const d = this.data;
		const cif = d.sync.cif;
		const conn = d.sync.connection;
		const t24 = this.name;
		const run = (m, args, msg) =>
			this.call(m, args).then((r) => {
				frappe.show_alert({ message: __(msg), indicator: "green" });
				if (r.message && r.message.status) this.showLog(r.message);
				this.load(t24);
			});
		const menu = this.body.find(".c360-menu");
		const items = [
			{ label: __("Sync Customer Accounts"), fn: () => run("sync_customer_accounts", { cif, connection: conn }, "Accounts synchronized") },
			{ label: __("Customer Dashboard"), fn: () => frappe.set_route("customer-dashboard", t24) },
			{ label: __("View Synchronization Log"), fn: () => frappe.set_route("List", "T24 Sync Log", { connection: conn }) },
			{ label: __("Open Customer Record"), fn: () => frappe.set_route("Form", "T24 Customer", t24) },
		];
		const crm = [
			{
				label: __("Create ERPNext Customer"),
				fn: () =>
					frappe.prompt(
						{ fieldname: "t", label: __("Customer Type (T24 type is not verified)"), fieldtype: "Select", options: "\nIndividual\nCompany", reqd: 1 },
						(v) => run("create_erpnext_customer", { t24_customer: t24, customer_type: v.t }, "Customer created"),
						__("Create ERPNext Customer")
					),
			},
			{
				label: __("Link to Existing Customer"),
				fn: () =>
					frappe.prompt({ fieldname: "c", label: __("Customer"), fieldtype: "Link", options: "Customer", reqd: 1 }, (v) =>
						frappe.call({ method: "lbi_core_banking_integration.api.link_customer", args: { t24_customer: t24, erpnext_customer: v.c } }).then(() => this.load(t24))
					),
			},
			{ label: __("Create Contact"), fn: () => run("create_contact", { t24_customer: t24 }, "Contact created") },
			{
				label: __("Link to Existing Contact"),
				fn: () =>
					frappe.prompt({ fieldname: "c", label: __("Contact"), fieldtype: "Link", options: "Contact", reqd: 1 }, (v) =>
						run("link_contact", { t24_customer: t24, contact: v.c }, "Contact linked")
					),
			},
			{ label: __("Create Address"), fn: () => run("create_address", { t24_customer: t24 }, "Address created") },
			{ label: __("Create Opportunity"), fn: () => run("create_opportunity", { t24_customer: t24 }, "Opportunity created") },
			{
				label: __("Create Customer Request"),
				fn: () =>
					frappe.prompt(
						[
							{ fieldname: "t", label: __("Type"), fieldtype: "Select", options: "Customer Request\nComplaint", default: "Customer Request", reqd: 1 },
							{ fieldname: "s", label: __("Subject"), fieldtype: "Data", reqd: 1 },
							{ fieldname: "d", label: __("Description"), fieldtype: "Small Text" },
						],
						(v) => run("create_customer_request", { t24_customer: t24, issue_type: v.t, subject: v.s, description: v.d }, "Request created")
					),
			},
			{
				label: __("Link to CRM"),
				fn: () =>
					frappe.prompt(
						[
							{ fieldname: "t", label: __("CRM Record Type"), fieldtype: "Select", options: "Lead\nProspect\nOpportunity", default: "Lead", reqd: 1 },
							{ fieldname: "r", label: __("CRM Record"), fieldtype: "Dynamic Link", options: "t", reqd: 1 },
						],
						(v) =>
							frappe.call({ method: "lbi_core_banking_integration.api.link_crm", args: { t24_customer: t24, crm_type: v.t, crm_record: v.r } }).then(() => this.load(t24))
					),
			},
		];
		menu.html(
			items.map((x) => `<button type="button" class="c360-menu-item">${__(x.label)}</button>`).join("") +
				`<div class="c360-menu-label">${__("ERPNext / CRM")}</div>` +
				crm.map((x) => `<button type="button" class="c360-menu-item">${__(x.label)}</button>`).join("")
		);
		const all = items.concat(crm);
		menu.find(".c360-menu-item").each((i, el) => {
			$(el).on("click", () => {
				menu.attr("hidden", true);
				this.body.find(".c360-menu-btn").attr("aria-expanded", "false");
				all[i].fn();
			});
		});
		const btn = this.body.find(".c360-menu-btn");
		btn.on("click", (e) => {
			e.stopPropagation();
			const open = menu.is("[hidden]");
			menu.attr("hidden", !open ? true : null);
			btn.attr("aria-expanded", open ? "true" : "false");
		});
		$(document).off("click.c360menu").on("click.c360menu", (e) => {
			if (!$(e.target).closest(".c360-menu-wrap").length) {
				menu.attr("hidden", true);
				btn.attr("aria-expanded", "false");
			}
		});
		this.body.find(".c360-refresh").on("click", () => run("sync_customer", { cif, connection: conn }, "Customer refreshed"));
		this.page.clear_menu();
		this.page.clear_actions_menu?.();
	}

	cacheSummary() {
		if (this.summary) return Promise.resolve(this.summary);
		return this.bcall("get_summary_tab").then((r) => {
			this.summary = r.message;
			return this.summary;
		});
	}

	load_overview() {
		const el = this.body.find('[data-pane="overview"]');
		el.html(`<div class="c360-skel"></div>`);
		this.cacheSummary()
			.then((d) => this.paintOverview(el, d))
			.catch(() => this.denied(el));
	}

	paintOverview(el, d) {
		const p = d.profile;
		const k = d.kyc;
		const E = (v) => this.esc(v);
		const products = new Set((this.data.accounts || []).map((a) => a.product).filter(Boolean)).size;
		const kpis = [
			[__("Accounts"), d.accounts_total, __("Verified links")],
			[__("Banking cards"), (d.cards || []).length, __("On checked accounts")],
			[__("Stored transactions"), d.stored_entries, __("Count only")],
			[__("KYC completeness"), `${k.available} / ${k.with_source}`, __("Fields with a source")],
			[__("Banking products"), products, __("Distinct products on accounts")],
			[__("Data quality"), "—", __("Open Data Quality tab")],
		];
		const kpiHtml = kpis
			.map(([l, v, h]) => `<article class="c360-kpi"><p class="c360-kpi-l">${l}</p><p class="c360-kpi-v" dir="ltr">${E(v)}</p><p class="c360-kpi-h">${h}</p></article>`)
			.join("");
		const balances = d.balances.length
			? d.balances
					.map(
						(b) =>
							`<div class="c360-row"><span dir="ltr">${E(b.account)} · ${E(b.currency)}</span><span class="c360-tx-amt">${b.balance === null ? "—" : E(b.balance)}</span></div>`
					)
					.join("")
			: `<span class="text-muted">${__("No verified accounts.")}</span>`;
		const cards = d.cards.length
			? d.cards
					.map(
						(c) =>
							`<div class="c360-panel" style="margin:0 0 8px;padding:10px;border:1px solid var(--c360-line)"><div dir="ltr" style="font-weight:600">${E(c.card)}</div><div class="c360-fine">${E(c.type)} · ${E(c.status)} · <span dir="ltr">${E(c.account)} · ${E(c.currency)}</span></div></div>`
					)
					.join("")
			: `<span class="text-muted">${__("No cards found for the checked accounts.")}</span>`;
		const recent = d.recent.length
			? d.recent
					.map((m) => {
						const amt = String(m.amount || "").replace(/^-/, "−");
						return `<button type="button" class="c360-row c360-jump-tx" style="width:100%;border:0;background:none;cursor:pointer;text-align:inherit">
					<span><span style="font-weight:600" dir="auto">${E(m.classification ? __(m.classification) : m.narrative || m.code)}</span>
					<span class="c360-fine" dir="ltr">${E(m.date)} · ${E(m.reference)} ${m.code ? "· " + E(m.code) : ""}</span></span>
					<span class="c360-tx-amt">${m.sign && m.sign !== "Negative" ? "" : ""}${E(amt || "—")} ${E(m.currency)}</span></button>`;
					})
					.join("")
			: `<span class="text-muted">${__("No stored movements. Use the Transactions tab to fetch them.")}</span>`;
		const crm = (this.data.crm.communications || []).slice(0, 5);
		const inter = crm.length
			? crm
					.map(
						(c) =>
							`<div class="c360-row"><span dir="ltr">${E(String(c.communication_date || "").slice(0, 10))}</span><span>${E(c.sent_or_received || "")}</span><span dir="auto">${E(c.subject || "")}</span></div>`
					)
					.join("")
			: `<span class="text-muted">${__("No CRM communications.")}</span>`;

		el.html(`
			<div class="alert alert-warning py-2">${E(d.scope_note)}</div>
			<div class="c360-kpi-grid">${kpiHtml}</div>
			<div class="c360-split">
				${this.panel(__("Balances by account"), balances + `<p class="c360-fine">${__("ONLINE.ACTUAL.BAL as returned by T24: meaning and date unverified; never added together.")}</p>`, `<span class="indicator-pill gray">${__("No combined balance")}</span>`)}
				${this.panel(__("Recent Transactions"), recent, `<button type="button" class="btn btn-xs btn-default c360-jump-tx-tab">${__("View all")}</button>`)}
			</div>
			<div class="c360-split">
				${this.panel(__("Banking cards"), cards + `<p class="c360-fine">${__("Expiry, holder and limits are not available from T24.")}</p>`)}
				${this.panel(__("Last interactions (CRM)"), inter, `<button type="button" class="btn btn-xs btn-default c360-jump-crm">${__("View all")}</button>`)}
			</div>
			<div class="c360-chart-grid">
				${this.panel(__("Entries per month"), `<div class="c360-chart-slot c360-bar"></div><p class="c360-fine">${__("Counts only; amounts appear after classification is approved.")}</p>`)}
				${this.panel(__("Movement distribution"), `<div class="c360-chart-slot c360-pie"></div><p class="c360-fine">${d.classification_active ? __("By approved classification.") : __("By sign as returned (classification not approved).")}</p>`)}
			</div>`);

		el.find(".c360-jump-tx, .c360-jump-tx-tab").on("click", () => this.tab("transactions"));
		el.find(".c360-jump-crm").on("click", () => this.tab("crm"));
		this.drawCharts(el, d);
	}

	drawCharts(el, d) {
		try {
			if (d.monthly.labels.length && frappe.Chart) {
				new frappe.Chart(el.find(".c360-bar")[0], {
					type: "bar",
					height: 210,
					colors: ["#1d4e74"],
					data: { labels: d.monthly.labels, datasets: [{ values: d.monthly.values }] },
				});
			} else el.find(".c360-bar").html(`<div class="c360-empty-hint">${__("No stored movements.")}</div>`);
			const keys = Object.keys(d.distribution);
			if (keys.length && frappe.Chart) {
				new frappe.Chart(el.find(".c360-pie")[0], {
					type: "donut",
					height: 210,
					colors: ["#1d4e74", "#8a6230", "#4e5d73", "#b0b0b0"],
					data: { labels: keys.map((x) => __(x)), datasets: [{ values: keys.map((x) => d.distribution[x]) }] },
				});
			} else el.find(".c360-pie").html(`<div class="c360-empty-hint">${__("No stored movements.")}</div>`);
		} catch (e) {
			/* charts optional */
		}
	}

	load_kyc() {
		const el = this.body.find('[data-pane="kyc"]');
		el.html(`<div class="c360-skel"></div>`);
		this.cacheSummary()
			.then((d) => {
				const k = d.kyc;
				const E = (v) => this.esc(v);
				const groups = k.groups || [];
				const tabs = groups
					.map(
						(g, i) =>
							`<button type="button" class="c360-kyc-tab ${i === this.kycSection ? "active" : ""}" data-kyc-idx="${i}">${__(g.title)}</button>`
					)
					.join("");
				const active = groups[this.kycSection] || groups[0];
				const fields = (active ? active.items : [])
					.map((i) => {
						const val =
							i.status === "Restricted"
								? `<span class="text-muted">${__("Restricted")}</span>`
								: i.value
									? `<span dir="auto">${E(i.value)}</span>`
									: "";
						return `<div class="c360-field"><div class="c360-field-l">${__(i.item)}</div><div class="c360-field-v">${val} ${this.kycPill(i.status)}</div></div>`;
					})
					.join("");
				const docs = k.documents.length
					? k.documents.map((x) => `<span class="indicator-pill blue" title="${E(x.document_type)}">${E(x.type_description || x.document_type)}</span> `).join("")
					: `<span class="text-muted">${k.documents_checked ? __("T24 returned no document records for this customer") : __("Not yet queried: use Fetch KYC documents")}</span>`;
				el.html(`
					${this.panel(
						__("KYC"),
						`<p class="c360-fine">${__("Personal groups are shown with their T24 status. Restricted fields are never exported here.")}</p>
						<div>${docs}</div>
						<nav class="c360-kyc-tabs" role="tablist">${tabs}</nav>
						<div class="c360-fields">${fields}</div>
						<p class="c360-fine">${E(k.note)}</p>`,
						d.can_fetch ? `<button type="button" class="btn btn-xs btn-primary c360-fetch-kyc">${__("Fetch KYC data (read-only)")}</button> <span dir="ltr" class="c360-fine">${k.available} / ${k.with_source}</span>` : `<span dir="ltr" class="c360-fine">${k.available} / ${k.with_source}</span>`
					)}`);
				el.find(".c360-kyc-tab").on("click", (e) => {
					this.kycSection = parseInt($(e.currentTarget).data("kyc-idx"), 10) || 0;
					this.loaded.kyc = false;
					this.load_kyc();
				});
				el.find(".c360-fetch-kyc").on("click", () =>
					this.bcall("fetch_kyc").then((x) => {
						const m = x.message;
						const pr = m.profile || {};
						const dc = m.documents || {};
						frappe.msgprint({
							title: __("KYC data"),
							indicator: pr.ok && dc.ok ? "green" : "orange",
							message: `${__("Personal groups fetched")}: ${this.esc((pr.groups || []).join(", ") || "-")}${pr.message ? "<br>" + this.esc(pr.message) : ""}<br>${__("Documents returned")}: ${dc.documents} &nbsp; ${__("New")}: ${dc.new}${dc.message ? "<br>" + this.esc(dc.message) : ""}`,
						});
						this.summary = null;
						this.loaded.overview = false;
						this.loaded.kyc = false;
						this.loaded.analytics = false;
						this.load_kyc();
						if (this.body.find('[data-pane="overview"]').is(":visible")) {
							this.loaded.overview = false;
							this.load_overview();
						}
					})
				);
			})
			.catch(() => this.denied(el));
	}

	load_accounts() {
		const el = this.body.find('[data-pane="accounts"]');
		this.bcall("get_accounts_tab")
			.then((r) => {
				const d = r.message;
				this.accounts = d.accounts;
				const ccy = Object.entries(d.by_currency)
					.map(([c, n]) => `${this.esc(c)}: ${n}`)
					.join(" · ");
				el.html(`
					<div class="c360-kpi-grid" style="grid-template-columns:repeat(auto-fit,minmax(140px,1fr))">
						<article class="c360-kpi"><p class="c360-kpi-l">${__("Verified accounts")}</p><p class="c360-kpi-v" dir="ltr">${d.total}</p></article>
						<article class="c360-kpi"><p class="c360-kpi-l">${__("Currencies")}</p><p class="c360-kpi-v" dir="ltr">${Object.keys(d.by_currency).length}</p></article>
					</div>
					<p class="c360-fine">${ccy}</p>
					<div class="alert ${d.customer_queried ? "alert-info" : "alert-warning"} py-2">${this.esc(d.coverage)}</div>
					${this.panel(
						__("Accounts and balances"),
						this.grid(
							[
								["account", "Account"],
								["category", "Category"],
								["product", "Product"],
								["currency", "Currency"],
								["balance", "Balance as returned (ONLINE.ACTUAL.BAL)"],
								["balance_retrieved", "Retrieved", (row) => this.esc(String(row.balance_retrieved || "").slice(0, 19))],
								["posting_restriction", "Posting Restriction"],
								["stored_movements", "Stored movements"],
							],
							d.accounts,
							__("No verified accounts.")
						) + `<p class="c360-fine">${this.esc(d.balance_note)}</p>${d.accounts_masked ? `<p class="c360-fine">${__("Account numbers are masked for your role.")}</p>` : ""}`
					)}`);
			})
			.catch(() => this.denied(el));
	}

	load_cards() {
		const el = this.body.find('[data-pane="cards"]');
		const paint = (d) => {
			el.html(`
				${this.panel(
					__("Bank cards"),
					this.grid(
						[
							["card", "Card (masked)"],
							["type", "Card Type"],
							["status", "Card Status (T24)"],
							["account", "Account"],
							["currency", "Currency"],
							["retrieved", "Retrieved", (row) => this.esc(String(row.retrieved || "").slice(0, 19))],
						],
						d.cards,
						__("No cards found for the checked accounts.")
					) +
						`<p class="c360-fine">${__("Accounts checked for cards")}: ${d.cards_checked_accounts} / ${d.cards_total_accounts}</p>
						<p class="c360-fine">${this.esc(d.card_note)}</p>`,
					d.can_fetch_cards ? `<button type="button" class="btn btn-xs btn-primary c360-fetch-cards">${__("Fetch cards from T24 (read-only)")}</button>` : ""
				)}`);
			el.find(".c360-fetch-cards").on("click", () =>
				this.bcall("fetch_cards").then((x) => {
					const m = x.message;
					frappe.msgprint({
						title: __("Bank cards"),
						indicator: m.ok ? "green" : "orange",
						message: `${__("Accounts queried")}: ${m.accounts_queried} &nbsp; ${__("Cards returned")}: ${m.cards_returned} &nbsp; ${__("New")}: ${m.new}${m.message ? "<br>" + this.esc(m.message) : ""}`,
					});
					this.loaded.cards = false;
					this.load_cards();
				})
			);
		};
		if (this.accounts) {
			this.bcall("get_accounts_tab").then((r) => paint(r.message)).catch(() => this.denied(el));
		} else {
			this.bcall("get_accounts_tab")
				.then((r) => {
					this.accounts = r.message.accounts;
					paint(r.message);
				})
				.catch(() => this.denied(el));
		}
	}

	load_analytics() {
		const el = this.body.find('[data-pane="analytics"]');
		el.html(`<div class="c360-skel"></div>`);
		this.cacheSummary()
			.then((d) => {
				el.html(`
					<div class="c360-chart-grid">
						${this.panel(__("Entries per month"), `<div class="c360-chart-slot c360-bar-a"></div><p class="c360-fine">${__("Counts only; amounts appear after classification is approved.")}</p>`)}
						${this.panel(__("Movement distribution"), `<div class="c360-chart-slot c360-pie-a"></div><p class="c360-fine">${d.classification_active ? __("By approved classification.") : __("By sign as returned (classification not approved).")}</p>`)}
					</div>`);
				try {
					if (d.monthly.labels.length && frappe.Chart) {
						new frappe.Chart(el.find(".c360-bar-a")[0], {
							type: "bar",
							height: 240,
							colors: ["#1d4e74"],
							data: { labels: d.monthly.labels, datasets: [{ values: d.monthly.values }] },
						});
					} else el.find(".c360-bar-a").html(`<div class="c360-empty-hint">${__("No stored movements.")}</div>`);
					const keys = Object.keys(d.distribution);
					if (keys.length && frappe.Chart) {
						new frappe.Chart(el.find(".c360-pie-a")[0], {
							type: "donut",
							height: 240,
							colors: ["#1d4e74", "#8a6230", "#4e5d73", "#b0b0b0"],
							data: { labels: keys.map((x) => __(x)), datasets: [{ values: keys.map((x) => d.distribution[x]) }] },
						});
					} else el.find(".c360-pie-a").html(`<div class="c360-empty-hint">${__("No stored movements.")}</div>`);
				} catch (e) {
					/* optional */
				}
			})
			.catch(() => this.denied(el));
	}

	load_transactions() {
		const el = this.body.find('[data-pane="transactions"]');
		const accts = this.accounts;
		const draw = () => {
			this.bcall("get_movements_tab", {})
				.then((r) => {
					const d = r.message;
					const today = frappe.datetime.get_today();
					const from = d.default_from || frappe.datetime.add_days(today, -90);
					const to = d.default_to || today;
					const opts = (this.accounts || [])
						.map((a) => `<option value="${this.esc(a.ref)}">${this.esc(a.account)} ${this.esc(a.currency || "")}</option>`)
						.join("");
					el.html(`
						<div class="alert alert-warning py-2">${this.esc(d.note)}</div>
						<div class="row mb-2" style="align-items:end">
							<div class="col-sm-3"><label class="small text-muted">${__("Account")}</label>
							<select class="form-control input-sm m-acc"><option value="">${__("All verified accounts")}</option>${opts}</select></div>
							<div class="col-sm-2"><label class="small text-muted">${__("From")}</label><input type="date" class="form-control input-sm m-from" value="${this.esc(from)}"></div>
							<div class="col-sm-2"><label class="small text-muted">${__("To")}</label><input type="date" class="form-control input-sm m-to" value="${this.esc(to)}"></div>
							<div class="col-sm-5">
								<button class="btn btn-sm btn-default m-show">${__("Show stored movements")}</button>
								${d.can_fetch ? `<button class="btn btn-sm btn-primary m-fetch">${__("Fetch from T24 (read-only)")}</button>` : ""}
							</div>
						</div>
						<p class="c360-fine">${__("The value date is the T24 business date, not necessarily today's date.")} ${__("Window limit")}: ${d.max_window_days} ${__("days")}; ${__("stored range")}: ${this.esc(d.stored_min_date || "-")} — ${this.esc(d.stored_max_date || "-")}</p>
						<div class="m-out"></div>`);
					const show = () =>
						this.bcall("get_movements_tab", {
							account: el.find(".m-acc").val() || null,
							from_date: el.find(".m-from").val(),
							to_date: el.find(".m-to").val(),
						}).then((rr) => this.paintMovements(el.find(".m-out"), rr.message));
					el.find(".m-show").on("click", () => show());
					el.find(".m-fetch").on("click", () => {
						const acc = el.find(".m-acc").val();
						if (!acc) return frappe.msgprint(__("Select one account to fetch."));
						const row = (this.accounts || []).find((a) => a.ref === acc);
						frappe.confirm(__("Run a read-only T24 enquiry for this account and window?"), () =>
							this.bcall("fetch_movements", { account: row.ref, from_date: el.find(".m-from").val(), to_date: el.find(".m-to").val() }).then((x) => {
								const m = x.message;
								frappe.msgprint({
									title: __("Movements"),
									indicator: m.ok ? "green" : "orange",
									message: `${__("Returned")}: ${m.returned} &nbsp; ${__("New")}: ${m.stored_new} &nbsp; ${__("Already stored")}: ${m.skipped_existing}${m.message ? "<br>" + this.esc(m.message) : ""}`,
								});
								show();
							})
						);
					});
					show();
				})
				.catch(() => this.denied(el));
		};
		if (accts) draw();
		else this.bcall("get_accounts_tab").then((r) => { this.accounts = r.message.accounts; draw(); }).catch(() => this.denied(el));
	}

	paintMovements(container, e) {
		const badge = (r) =>
			r.sign === "Negative"
				? `<span class="indicator-pill red">${__("Negative as returned")}</span>`
				: r.sign === "Positive"
					? `<span class="indicator-pill green">${__("Positive as returned")}</span>`
					: `<span class="text-muted">${__("No amount returned")}</span>`;
		container.html(`
			<div class="alert ${e.classification_active ? "alert-info" : "alert-warning"} py-2">${this.esc(e.classification_status)} (${__("approved code classes")}: ${e.approved_code_classes})</div>
			${this.panel(
				__("Financial Transactions"),
				this.grid(
					[
						["value_date", "Value Date"],
						["reference", "Reference"],
						["transaction_code", "Transaction Code"],
						["account", "Account"],
						["currency", "Currency"],
						["amount", "Amount (as returned)", (r) => `<span class="c360-tx-amt" dir="ltr">${this.esc(r.amount || "—")}</span>`],
						["sign", "Sign", badge],
						[
							"classification",
							"Classification",
							(r) =>
								r.classification
									? `<b>${__(r.classification)}</b>`
									: `<span class="text-muted" title="${this.esc(r.class_reason || "")}">${__("Unclassified")}</span>`,
						],
						["direction", "Direction", (r) => (r.direction ? __(r.direction) : "")],
					],
					e.entries,
					__("No stored movements.")
				) + (e.truncated ? `<p class="c360-fine text-warning">${__("Only the first rows are shown; narrow the window.")}</p>` : "")
			)}`);
	}

	load_quality() {
		const el = this.body.find('[data-pane="quality"]');
		this.bcall("get_quality_tab")
			.then((r) => {
				const d = r.message;
				const st = {
					"Verified and available": "green",
					"Unverified meaning": "orange",
					"Returned but empty": "gray",
					"Not returned by the enquiry": "red",
					Restricted: "gray",
				};
				const verified = d.customer_fields.filter((x) => x.has_value).length;
				el.html(`
					${d.warnings.map((w) => `<div class="alert alert-warning py-2">${this.esc(w)}</div>`).join("")}
					<div class="c360-kpi-grid" style="grid-template-columns:repeat(auto-fit,minmax(160px,1fr))">
						<article class="c360-kpi"><p class="c360-kpi-l">${__("Customer fields verified")}</p><p class="c360-kpi-v" dir="ltr">${verified} / ${d.customer_fields.length}</p></article>
					</div>
					${this.panel(
						__("Customer fields"),
						this.grid(
							[
								["field", "Field"],
								["status", "Status", (x) => `<span class="indicator-pill ${st[x.status] || "gray"}">${__(x.status)}</span>`],
								["has_value", "Has value for this customer", (x) => (x.has_value ? "✔" : "—")],
								["note", "Note"],
							],
							d.customer_fields
						)
					)}
					${this.panel(__("Account coverage"), `<p class="c360-fine">${d.account_query ? `${__("Customer queried for accounts")}: ${this.esc(String(d.account_query.retrieved_on).slice(0, 19))} (${d.account_query.records_returned} ${__("accounts")})` : __("Not queried for accounts.")}</p>`)}
					${this.panel(
						__("Movement windows retrieved"),
						this.grid(
							[
								["account", "Account"],
								["window", "Window"],
								["returned", "Returned"],
								["imported", "Imported"],
								["retrieved_on", "Retrieved", (x) => this.esc(String(x.retrieved_on || "").slice(0, 19))],
							],
							d.movement_windows,
							__("No movement window has been retrieved yet.")
						)
					)}
					${this.panel(
						__("Not available from T24 (no verified enquiry returns these)"),
						`<p class="c360-fine">${d.not_available.map((n) => this.esc(n.entity + ": " + n.field)).join(" · ")}</p>`
					)}`);
				const kpi = this.body.find('[data-pane="overview"] .c360-kpi-v').eq(5);
				if (kpi.length) kpi.text(`${verified} / ${d.customer_fields.length}`);
			})
			.catch(() => this.denied(el));
	}

	showLog(r) {
		const steps = (r.steps || []).map((x) => `${__(x.step)}: ${x.status}`).join("<br>");
		frappe.msgprint({
			title: __("Synchronization"),
			indicator: r.status === "Success" ? "green" : "orange",
			message:
				`${r.status}: ${__("retrieved")} ${r.retrieved_records}, ${__("created")} ${r.created_records}, ${__("updated")} ${r.updated_records}, ${__("failed")} ${r.failed_records}` +
				(steps ? `<br>${steps}` : "") +
				(r.error_message ? `<br><small>${frappe.utils.escape_html(r.error_message)}</small>` : ""),
		});
	}
}