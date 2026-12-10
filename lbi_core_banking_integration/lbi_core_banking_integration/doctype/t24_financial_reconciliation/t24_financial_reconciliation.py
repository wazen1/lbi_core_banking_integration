import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

from lbi_core_banking_integration.t24 import reconcile
from lbi_core_banking_integration.t24.client import get_client
from lbi_core_banking_integration.t24.utils import redact


class T24FinancialReconciliation(Document):
	def validate(self):
		# the result is only ever written by run_check
		if not self.is_new() and not self.flags.in_check:
			old = self.get_doc_before_save()
			if old and (old.status != self.status):
				frappe.throw(_("Reconciliation status is set only by the check."))

	@frappe.whitelist()
	def run_check(self, client=None):
		"""Read-only. Never edits the posting batch; never sets it to posted."""
		batch = frappe.get_doc("T24 Posting Batch", self.posting_batch)
		client = client or get_client(batch.connection)
		conn_company = frappe.db.get_value("T24 Connection Settings", batch.connection, "company_id")
		verified = reconcile.sign_convention_verified()
		self.set("lines", [])
		statuses = []
		for table, side in (("debit_entries", "Debit"), ("credit_entries", "Credit")):
			for row in batch.get(table):
				m = frappe.db.get_value("T24 Account Mapping", row.mapping, ["t24_target_type", "t24_account", "t24_category",
					"transaction_code", "direction", "t24_company"], as_dict=True) if row.mapping else None
				line = {"side": side, "amount": row.amount, "currency": batch.currency, "status": "Inconclusive"}
				if not m:
					line["message"] = "No mapping on the posting batch entry."
				elif m.t24_company and conn_company and m.t24_company != conn_company:
					line.update(status="Verification Failed", message="Mapping T24 company differs from the connection profile.")
				else:
					line.update(target_type=m.t24_target_type, transaction_code=m.transaction_code)
					is_pl = m.t24_target_type == "P&L Category"
					target = frappe.db.get_value("T24 Category", m.t24_category, "t24_record_id") if is_pl else frappe.db.get_value("T24 Account", m.t24_account, "t24_record_id")
					line["target"] = target
					try:
						entries = reconcile.category_entries(client, category=target) if is_pl \
							else reconcile.statement_entries(client, target)
						res = reconcile.compare_line({"transaction_code": m.transaction_code, "direction": m.direction,
							"amount": row.amount, "currency": batch.currency, "date": self.accounting_date and str(self.accounting_date)},
							entries, self.expected_reference or batch.t24_batch_reference, verified)
						line.update(status=res["status"], matched_entry=res["matched_entry"], message=res["message"],
							retrieved_count=len(entries))
					except Exception as e:  # enquiry/auth failure: reported, never retried
						line.update(status="Verification Failed", message=redact(str(e), [])[:300])
				statuses.append(line["status"])
				self.append("lines", line)
		self.status = reconcile.overall_status(statuses)
		self.sign_convention_verified = 1 if verified else 0
		self.checked_on, self.checked_by = now_datetime(), frappe.session.user
		self.message = _("Result of a read-only check against T24. Posting is not confirmed unless every line is Fully Matched.")
		self.flags.in_check = True
		self.save()
		return self.status
