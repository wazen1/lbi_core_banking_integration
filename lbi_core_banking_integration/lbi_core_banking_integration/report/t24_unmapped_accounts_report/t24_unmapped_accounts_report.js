frappe.query_reports["T24 Unmapped Accounts Report"] = {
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
		"fieldname": "currency",
		"label": "Currency",
		"fieldtype": "Link",
		"options": "Currency"
	},
	{
		"fieldname": "account",
		"label": "Account",
		"fieldtype": "Link",
		"options": "Account"
	},
	{
		"fieldname": "account_type",
		"label": "Account Type",
		"fieldtype": "Data"
	},
	{
		"fieldname": "mapping_status",
		"label": "Issue",
		"fieldtype": "Select",
		"options": "\nMissing mapping\nIncomplete mapping\nUnverified mapping\nUnapproved mapping\nCurrency mismatch\nAmbiguous mapping\nUnknown T24 classification\nNot eligible"
	},
	{
		"fieldname": "show_not_eligible",
		"label": "Show not-eligible accounts",
		"fieldtype": "Check"
	}
],
};
