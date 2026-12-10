import frappe
from frappe.model.document import Document


class T24AccountingTerm(Document):
	def validate(self):
		self.term = (self.term or "").strip()
		self.expansion = (self.expansion or "").strip()

	def on_update(self):
		frappe.cache.delete_value("t24_accounting_terms")

	def on_trash(self):
		frappe.cache.delete_value("t24_accounting_terms")
