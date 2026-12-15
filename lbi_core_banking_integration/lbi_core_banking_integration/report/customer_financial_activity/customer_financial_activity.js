const CFA_CSS = "/assets/lbi_core_banking_integration/css/customer_financial_activity.css";

function cfa_ensure_styles() {
	if (!$("#cfa-report-styles").length) {
		$('<link id="cfa-report-styles" rel="stylesheet" href="' + CFA_CSS + '">').appendTo("head");
	}
}

function cfa_render_kpis(report) {
	cfa_ensure_styles();
	const parent = report.page.main.find(".report-summary").parent();
	let box = report.page.main.find(".cfa-viz-wrap");
	if (!box.length) {
		box = $('<div class="cfa-viz-wrap"><div class="cfa-viz-grid"></div></div>');
		parent.before(box);
	}
	const grid = box.find(".cfa-viz-grid").empty();
	const summary = report.report_summary || [];
	const map = { green: "green", red: "red", orange: "orange", blue: "blue" };
	summary.forEach((s) => {
		const tone = map[s.indicator] || "blue";
		grid.append(
			`<article class="cfa-kpi"><p class="cfa-kpi-l">${frappe.utils.escape_html(s.label)}</p>` +
				`<p class="cfa-kpi-v ${tone}" dir="ltr">${frappe.utils.escape_html(String(s.value ?? "—"))}</p></article>`
		);
	});
}

function cfa_pill(value, kind) {
	if (value === null || value === undefined || value === "") return "";
	return `<span class="cfa-pill ${kind}" dir="ltr">${frappe.utils.escape_html(String(value))}</span>`;
}

frappe.query_reports["Customer Financial Activity"] = {
	filters: [
		{
			fieldname: "view",
			label: __("طريقة العرض"),
			fieldtype: "Select",
			options: [
				{ value: "Accounts", label: __("ملخص العملاء والحسابات") },
				{ value: "Movements", label: __("الحركات والتدفقات") },
				{ value: "Cards", label: __("البطاقات") },
			],
			default: "Accounts",
			reqd: 1,
		},
		{ fieldname: "connection", label: __("ملف الاتصال"), fieldtype: "Link", options: "T24 Connection Settings" },
		{ fieldname: "t24_company", label: __("رمز الشركة المصرفية"), fieldtype: "Data" },
		{ fieldname: "customer", label: __("العميل أو الشركة"), fieldtype: "Link", options: "T24 Customer" },
		{ fieldname: "customer_type", label: __("نوع العميل كما ورد من المصدر"), fieldtype: "Data" },
		{ fieldname: "account", label: __("الحساب"), fieldtype: "Link", options: "T24 Account" },
		{ fieldname: "currency", label: __("عملة الحساب"), fieldtype: "Link", options: "Currency" },
		{ fieldname: "from_date", label: __("الحركات من تاريخ"), fieldtype: "Date" },
		{ fieldname: "to_date", label: __("الحركات إلى تاريخ"), fieldtype: "Date" },
	],
	formatter: (value, row, column, data, default_formatter) => {
		const out = default_formatter(value, row, column, data);
		const f = column.fieldname;
		if (f === "deposit" || f === "deposits" || f === "card_deposits") return cfa_pill(value, "deposit") || out;
		if (f === "withdrawal" || f === "withdrawals" || f === "card_withdrawals") return cfa_pill(value, "withdrawal") || out;
		if (f === "classification" && value && String(value).indexOf(__("غير مصنف")) >= 0) return cfa_pill(value, "unclassified");
		if (f === "card_channel" && value) return cfa_pill(value, "card");
		return out;
	},
	onload(report) {
		cfa_ensure_styles();
		report.page.add_inner_button(__("جلب البطاقات من المصدر"), () => {
			const filters = report.get_filter_values();
			frappe.call({
				method: "lbi_core_banking_integration.dwh.customer_financial_report.refresh_cards_for_filters",
				args: { filters },
				freeze: true,
				freeze_message: __("جاري جلب البطاقات (قراءة فقط)…"),
				callback: (r) => {
					if (r.message?.ok) frappe.show_alert({ message: __("تم تحديث بيانات البطاقات"), indicator: "green" });
					else frappe.msgprint(__("لم تكتمل عملية الجلب. راجع سجل المزامنة."));
					report.refresh();
				},
			});
		});
	},
	after_datatable_render(report) {
		cfa_render_kpis(report);
	},
};