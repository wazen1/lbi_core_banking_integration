frappe.query_reports["T24 Synchronization Activity Report"] = {
	filters: [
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
	}
],
};
