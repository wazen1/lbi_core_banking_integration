frappe.query_reports["T24 Balances and Branches Report"] = {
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
			fieldname: "currency",
			label: __("Currency"),
			fieldtype: "Link",
			options: "Currency",
		},
		{
			fieldname: "view_mode",
			label: __("View Mode"),
			fieldtype: "Select",
			options: "Summary by Branch & Currency\nAccount Balances by Branch\nGL Balances by Branch",
			default: "Summary by Branch & Currency",
		},
		{
			fieldname: "report_head",
			label: __("GL Report Head"),
			fieldtype: "Select",
			options: "MBGL\nGLSHORT\nIFRS9GL\nMBPL\nIFRS9PL",
			default: "MBGL",
		},
	],
};
