frappe.query_reports["T24 Financial Audit Trail Report"] = {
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
		"fieldname": "event",
		"label": "Accounting Event",
		"fieldtype": "Link",
		"options": "T24 Accounting Event"
	},
	{
		"fieldname": "action",
		"label": "Action",
		"fieldtype": "Data"
	},
	{
		"fieldname": "user",
		"label": "User",
		"fieldtype": "Link",
		"options": "User"
	}
],
};
