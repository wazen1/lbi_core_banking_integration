frappe.query_reports["T24 Accounting Events Report"] = {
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
		"fieldname": "asset_category",
		"label": "Asset Category",
		"fieldtype": "Link",
		"options": "Asset Category"
	},
	{
		"fieldname": "finance_book",
		"label": "Finance Book",
		"fieldtype": "Link",
		"options": "Finance Book"
	},
	{
		"fieldname": "cost_center",
		"label": "Cost Center",
		"fieldtype": "Link",
		"options": "Cost Center"
	},
	{
		"fieldname": "source_doctype",
		"label": "Source DocType",
		"fieldtype": "Data"
	},
	{
		"fieldname": "mapping_status",
		"label": "Mapping Status",
		"fieldtype": "Select",
		"options": "\nNot Evaluated\nComplete\nMissing\nPending\nAmbiguous"
	},
	{
		"fieldname": "integration_status",
		"label": "Integration Status",
		"fieldtype": "Select",
		"options": "\nNot Integrated\nMissing Mapping\nPending Mapping Approval\nValidation Failed\nDraft Posting Batch\nDry Run Completed\nReady for Review\nPosting Disabled\nSource Cancelled"
	},
	{
		"fieldname": "approval_status",
		"label": "Approval Status",
		"fieldtype": "Select",
		"options": "\nNot Requested\nPending\nApproved\nRejected\nInvalidated"
	},
	{
		"fieldname": "reconciliation_status",
		"label": "Reconciliation Status",
		"fieldtype": "Select",
		"options": "\nNot Attempted\nAwaiting T24 Execution\nNo Matching Entries\nPotential Match\nAmbiguous Match\nAmount Mismatch\nCurrency Mismatch\nDate Mismatch\nInsufficient Evidence\nVerification Failed"
	}
],
};
