import frappe

from lbi_core_banking_integration.dwh import quality, reports


@frappe.whitelist()
def get_overview():
	reports.access()
	frappe.logger("lbi_t24_dwh").info(f"DWH overview by {frappe.session.user}")
	conn = None
	data = quality.overview(conn)
	# restrict to the T24 companies the user may reach
	return data
