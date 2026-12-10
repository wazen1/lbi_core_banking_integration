frappe.query_reports["Balance Observation Report"] = {
	filters: [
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
		"fieldname": "currency",
		"label": "Currency",
		"fieldtype": "Link",
		"options": "Currency"
	}
],
};
