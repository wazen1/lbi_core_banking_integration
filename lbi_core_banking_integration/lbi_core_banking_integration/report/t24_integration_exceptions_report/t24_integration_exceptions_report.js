frappe.query_reports["T24 Integration Exceptions Report"] = {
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
		"fieldname": "exception_type",
		"label": "Exception Type",
		"fieldtype": "Select",
		"options": "\nMissing accounting events\nFailed integration events\nMissing mappings\nInvalid mappings\nFailed validations\nIncomplete posting batches\nInvalidated approvals\nChanged source fingerprints\nCancelled sources\nCurrency mismatches\nUnverified classifications\nAmbiguous mappings"
	}
],
};
