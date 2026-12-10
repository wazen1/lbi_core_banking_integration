frappe.query_reports["T24 Pending Transactions Ageing Report"] = {
	filters: [
	{
		"fieldname": "company",
		"label": "ERPNext Company",
		"fieldtype": "Link",
		"options": "Company"
	},
	{
		"fieldname": "t24_company",
		"label": "T24 Company",
		"fieldtype": "Data"
	},
	{
		"fieldname": "connection",
		"label": "Connection Profile",
		"fieldtype": "Link",
		"options": "T24 Connection Settings"
	},
	{
		"fieldname": "from_date",
		"label": "From Date",
		"fieldtype": "Date"
	},
	{
		"fieldname": "to_date",
		"label": "To Date",
		"fieldtype": "Date"
	},
	{
		"fieldname": "currency",
		"label": "Currency",
		"fieldtype": "Link",
		"options": "Currency"
	},
	{
		"fieldname": "maker",
		"label": "Maker",
		"fieldtype": "Link",
		"options": "User"
	},
	{
		"fieldname": "checker",
		"label": "Checker",
		"fieldtype": "Link",
		"options": "User"
	},
	{
		"fieldname": "source_doctype",
		"label": "Source DocType",
		"fieldtype": "Data"
	}
],
};
