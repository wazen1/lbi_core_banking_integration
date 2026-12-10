frappe.query_reports["T24 Financial Position and GL"] = {
	filters: [
		{
			fieldname: "connection",
			label: __("Connection Profile"),
			fieldtype: "Link",
			options: "T24 Connection Settings",
		},
		{
			fieldname: "t24_company",
			label: __("Branch Code"),
			fieldtype: "Data",
		},
		{
			fieldname: "report_head",
			label: __("Report Head"),
			fieldtype: "Select",
			options: "\nMBGL\nGLSHORT\nIFRS9GL\nMBPL\nIFRS9PL",
			default: "MBGL",
		},
		{
			fieldname: "currency",
			label: __("Currency"),
			fieldtype: "Link",
			options: "Currency",
		},
		{
			fieldname: "detail_level",
			label: __("Detail Level"),
			fieldtype: "Select",
			options: "All Rows\nLine Totals Only\nConsol Details Only",
			default: "All Rows",
		},
		{
			fieldname: "non_zero_only",
			label: __("Non-Zero Balances Only"),
			fieldtype: "Check",
			default: 1,
		},
	],
};
