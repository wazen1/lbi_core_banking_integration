import frappe


def after_install():
	ensure_custom_fields()
	if not frappe.db.exists("Role", "T24 Integration Manager"):
		frappe.get_doc({"doctype": "Role", "role_name": "T24 Integration Manager", "desk_access": 1}).insert(ignore_permissions=True)


def ensure_custom_fields():
	"""Add the T24 CIF external-reference field to ERPNext CRM records (custom fields, no core changes)."""
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	field = {"fieldname": "t24_cif", "label": "T24 CIF", "fieldtype": "Data", "read_only": 1,
		"search_index": 1, "insert_after": "naming_series", "no_copy": 1,
		"description": "External banking reference (T24 Customer ID)"}
	create_custom_fields({dt: [dict(field)] for dt in ("Customer", "Contact", "Address", "Opportunity", "Issue")},
		ignore_validate=True)
	company_fields = [
		{"fieldname": "t24_company_id", "label": "T24 Company ID", "fieldtype": "Data", "insert_after": "abbr",
			"description": "T24 company mnemonic this ERPNext company is mapped to (e.g. GB0010001)."},
		{"fieldname": "t24_connection", "label": "T24 Connection Profile", "fieldtype": "Link",
			"options": "T24 Connection Settings", "insert_after": "t24_company_id"},
	]
	create_custom_fields({"Company": company_fields}, ignore_validate=True)


def after_migrate():
	ensure_custom_fields()
	ensure_roles()
	sync_banking_doctype_schema()
	from lbi_core_banking_integration.t24.terminology import ensure_default_terms

	ensure_default_terms()


def sync_banking_doctype_schema():
	"""Reload integration DocTypes so new columns (e.g. T24 Card balance) exist after git pull without a forgotten migrate."""
	for name in ("T24 Card", "T24 Transaction Code Class"):
		frappe.reload_doc("LBI Core Banking Integration", "doctype", frappe.scrub(name), force=True)


POSTING_ROLES = ("T24 Posting Maker", "T24 Posting Checker", "T24 Integration Auditor")


def ensure_roles():
	"""Roles only; they are never assigned to any user automatically."""
	for r in POSTING_ROLES:
		if not frappe.db.exists("Role", r):
			frappe.get_doc({"doctype": "Role", "role_name": r, "desk_access": 1}).insert(ignore_permissions=True)
