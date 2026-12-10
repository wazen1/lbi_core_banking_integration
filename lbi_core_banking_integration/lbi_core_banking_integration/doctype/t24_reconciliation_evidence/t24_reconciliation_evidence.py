import frappe
from frappe import _
from frappe.model.document import Document


class T24ReconciliationEvidence(Document):
	"""Append-only evidence of one read-only reconciliation check."""

	def validate(self):
		if not self.is_new():
			frappe.throw(_("Reconciliation evidence is immutable."))
		if self.reconciliation_status == "Reconciled":
			frappe.throw(_("Reconciled is reserved: it needs verified T24 execution and reliable final posting evidence, which do not exist while posting is disabled."))

	def on_trash(self):
		frappe.throw(_("Reconciliation evidence cannot be deleted."))
