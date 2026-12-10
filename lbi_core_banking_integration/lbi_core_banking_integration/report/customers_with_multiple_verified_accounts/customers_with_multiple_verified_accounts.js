frappe.query_reports["Customers with Multiple Verified Accounts"] = {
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
