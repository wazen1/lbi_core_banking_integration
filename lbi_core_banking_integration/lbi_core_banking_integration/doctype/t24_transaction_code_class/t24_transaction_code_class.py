import frappe
from frappe import _

from lbi_core_banking_integration.dwh.classification import ReviewDocument


class T24TransactionCodeClass(ReviewDocument):
	KEY_FIELDS = ("movement_nature", "transaction_code", "connection")

	def check_complete(self, strict=False):
		self.class_key = f"{self.connection}::{self.transaction_code}"
		other = frappe.db.get_value("T24 Transaction Code Class", {"class_key": self.class_key, "name": ["!=", self.name or ""]})
		if other:
			frappe.throw(_("Transaction code {0} already has a class record ({1}).").format(self.transaction_code, other), frappe.DuplicateEntryError)
		if not self.narrative:
			self.narrative = frappe.db.get_value("T24 Reference Data", {"connection": self.connection, "ref_type": "Transaction Code", "ref_id": self.transaction_code}, "description")
		if strict and not self.movement_nature:
			frappe.throw(_("Choose the movement nature before verifying."))
