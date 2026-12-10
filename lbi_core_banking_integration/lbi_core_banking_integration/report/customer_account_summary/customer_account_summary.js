frappe.query_reports["Customer Account Summary"] = {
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
	}
],
};
