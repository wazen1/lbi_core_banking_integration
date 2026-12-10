import frappe
from frappe import _
from frappe.model.document import Document


class T24IntegrationAudit(Document):
	"""Append-only audit trail. Rows are created by the workflow code only and can never be edited or deleted."""

	def validate(self):
		if not self.is_new():
			frappe.throw(_("Audit records are immutable."))

	def on_trash(self):
		frappe.throw(_("Audit records cannot be deleted."))
