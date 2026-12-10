frappe.query_reports["T24 Account Mapping Report"] = {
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
		"fieldname": "asset_category",
		"label": "Asset Category",
		"fieldtype": "Link",
		"options": "Asset Category"
	},
	{
		"fieldname": "approval_status",
		"label": "Approval Status",
		"fieldtype": "Select",
		"options": "\nPending\nApproved\nRejected"
	},
	{
		"fieldname": "mapping_status",
		"label": "Mapping Record Status",
		"fieldtype": "Select",
		"options": "\nDraft\nValidated\nInvalid"
	}
],
};
