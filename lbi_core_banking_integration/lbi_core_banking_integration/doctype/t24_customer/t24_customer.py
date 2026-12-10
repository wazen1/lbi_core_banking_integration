import frappe
from frappe import _
from frappe.model.document import Document

LINK_FIELDS = {"linked_erpnext_customer", "crm_record_type", "linked_crm_record"}


class T24Customer(Document):
	"""Read-only mirror of T24 customers; only the ERPNext / CRM link fields are editable."""

	def validate(self):
		if not self.flags.in_t24_sync and not self.is_new():
			before = self.get_doc_before_save()
			for f in self.meta.get_valid_columns():
				if f in LINK_FIELDS or f in ("modified", "modified_by", "idx"):
					continue
				if before and before.get(f) != self.get(f):
					frappe.throw(_("T24 customer data is read-only; only the links can be changed."))
		if self.linked_erpnext_customer:
			other = frappe.db.get_value("T24 Customer",
				{"linked_erpnext_customer": self.linked_erpnext_customer, "name": ["!=", self.name]})
			if other:
				frappe.throw(_("ERPNext Customer {0} is already linked to {1}").format(self.linked_erpnext_customer, other))
		if self.linked_crm_record and not self.crm_record_type:
			frappe.throw(_("Select the CRM Record Type."))
