import frappe
from frappe import _

from lbi_core_banking_integration.dwh.classification import ReviewDocument, sign_evidence


class T24SignConvention(ReviewDocument):
	KEY_FIELDS = ("connection", "convention")

	def check_complete(self, strict=False):
		if not (self.evidence or "").strip():
			frappe.throw(_("Evidence is required."))
		ev = sign_evidence(self.connection)
		self.observed_evidence = _("Entries whose T24 narrative says Debit/Credit: {0} agree with the signs, {1} disagree. This is supporting evidence only.").format(ev["consistent"], ev["inconsistent"])

	def _on_approve(self):
		for n in frappe.get_all("T24 Sign Convention", filters={"connection": self.connection, "approval_status": "Approved", "name": ["!=", self.name]}, pluck="name"):
			frappe.db.set_value("T24 Sign Convention", n, "approval_status", "Superseded")
