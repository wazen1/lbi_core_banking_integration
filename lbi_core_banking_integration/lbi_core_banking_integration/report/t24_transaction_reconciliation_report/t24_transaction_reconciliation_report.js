frappe.query_reports["T24 Transaction Reconciliation Report"] = {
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
		"fieldname": "reconciliation_status",
		"label": "Reconciliation Status",
		"fieldtype": "Select",
		"options": "\nNot Attempted\nAwaiting T24 Execution\nNo Matching Entries\nPotential Match\nAmbiguous Match\nAmount Mismatch\nCurrency Mismatch\nDate Mismatch\nInsufficient Evidence\nVerification Failed"
	},
	{
		"fieldname": "source_doctype",
		"label": "Source DocType",
		"fieldtype": "Data"
	}
],
};
