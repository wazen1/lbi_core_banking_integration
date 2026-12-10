frappe.query_reports["Statement Entries by Transaction Code"] = {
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
		"fieldname": "account_number",
		"label": "Account Reference",
		"fieldtype": "Data"
	},
	{
		"fieldname": "currency",
		"label": "Currency",
		"fieldtype": "Link",
		"options": "Currency"
	},
	{
		"fieldname": "transaction_code",
		"label": "Transaction Code",
		"fieldtype": "Data"
	},
	{
		"fieldname": "from_date",
		"label": "Value Date From",
		"fieldtype": "Date"
	},
	{
		"fieldname": "to_date",
		"label": "Value Date To",
		"fieldtype": "Date"
	}
],
};
