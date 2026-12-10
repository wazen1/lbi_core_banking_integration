import frappe
from frappe import _
from frappe.model.document import Document

RESERVED = ("Posting", "Posting Failed", "Posted", "Reconciled", "Reversal Pending", "Reversed")
PROTECTED = ("queue_status", "review_status", "approval_status", "submitted_by", "submitted_on", "reviewed_by", "approved_by",
	"approved_on", "last_decision_reason", "last_material_editor", "submitted_signature", "approved_signature", "current_signature",
	"signature_parts")


class T24AccountingEvent(Document):
	def validate(self):
		# Posted / Reconciled and every other execution status are reserved: local events can never reach them.
		if self.integration_status in ("Posted", "Reconciled") or self.queue_status in RESERVED:
			frappe.throw(_("Status {0} is reserved: financial posting is disabled.").format(self.queue_status if self.queue_status in RESERVED else self.integration_status))
		self.posting_state = "Posting Disabled"
		# workflow fields can only change through the controlled workflow (financial_queue), never by a direct edit or API call
		if not self.is_new() and not self.flags.workflow:
			old = self.get_doc_before_save()
			if old and any((self.get(f) or "") != (old.get(f) or "") for f in PROTECTED):
				frappe.throw(_("Queue, review and approval fields can only be changed through the posting workflow."))
