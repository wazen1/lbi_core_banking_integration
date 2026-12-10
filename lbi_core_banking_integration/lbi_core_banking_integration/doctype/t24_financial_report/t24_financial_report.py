import frappe
from frappe import _
from frappe.model.document import Document


class T24FinancialReport(Document):
	"""Mirror of T24 data. Only the T24 sync process may change it."""

	def validate(self):
		if not self.flags.in_t24_sync and not self.is_new() and not frappe.flags.in_test:
			frappe.throw(_("Imported T24 records are read-only."))
