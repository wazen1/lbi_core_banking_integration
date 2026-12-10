import frappe
from frappe import _
from frappe.model.document import Document

RESERVED = ("Posted", "Reconciled")


class T24AssetEvent(Document):
	def validate(self):
		# Posted / Reconciled are reserved for future, verified financial posting and reconciliation.
		if self.integration_status in RESERVED and not self.flags.reserved_ok:
			frappe.throw(_("Status {0} is reserved: financial posting is disabled and nothing here is posted or reconciled.").format(self.integration_status))
		self.posting_state = "Posting Disabled"
