"""T24 Posting Batch: LOCAL SIMULATION ONLY.

Nothing in this module talks to T24 or creates/changes ERPNext financial records.
There is deliberately no post/authorize method; the status fields are forced to
their dry-run values on every save.
"""
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, escape_html

PRECISION = 2
SIDES = (("debit_entries", "Debit"), ("credit_entries", "Credit"))


class T24PostingBatch(Document):
	def validate(self):
		# posting is disabled: these can never be set to anything else
		self.authorization_status = "Not Authorized"
		self.posting_status = "Not Posted - Dry Run Only"
		self.t24_batch_reference = None
		self.block_duplicates()
		self.protect_reviewed_batch()
		self.run_checks()

	def protect_reviewed_batch(self):
		"""A batch under review or approved cannot be edited directly; only the integration engine may refresh it
		(which invalidates the review/approval if anything material changed)."""
		if self.is_new() or frappe.flags.get("t24_engine_running"):
			return
		ev = frappe.db.get_value("T24 Accounting Event", {"posting_batch": self.name}, ["name", "approval_status", "review_status"], as_dict=True)
		if ev and (ev.approval_status == "Approved" or ev.review_status == "Submitted for Review"):
			frappe.throw(_("This batch is under review or approved (event {0}) and cannot be modified. Return or reject it first.").format(ev.name))

	def block_duplicates(self):
		for field in ("external_reference", "journal_entry"):
			if self.get(field):
				other = frappe.db.get_value("T24 Posting Batch", {field: self.get(field), "name": ["!=", self.name or ""]})
				if other:
					frappe.throw(_("{0} {1} is already used by batch {2}.").format(self.meta.get_label(field), self.get(field), other),
						frappe.DuplicateEntryError)

	def resolve_mapping(self, row, direction):
		if row.mapping:
			return row.mapping
		# exact, approved match only; never guess
		names = frappe.get_all("T24 Account Mapping", filters={
			"erpnext_company": self.company, "erpnext_account": row.erpnext_account,
			"asset_category": row.asset_category or "", "direction": direction,
			"approval_status": "Approved"}, pluck="name")
		if not names and not row.asset_category:
			names = frappe.get_all("T24 Account Mapping", filters={
				"erpnext_company": self.company, "erpnext_account": row.erpnext_account,
				"direction": direction, "approval_status": "Approved"}, pluck="name")
		return names[0] if len(names) == 1 else None

	def run_checks(self):
		errors, lines = [], []
		self.total_debit = sum(flt(r.amount, PRECISION) for r in self.debit_entries)
		self.total_credit = sum(flt(r.amount, PRECISION) for r in self.credit_entries)
		self.total_debit, self.total_credit = flt(self.total_debit, PRECISION), flt(self.total_credit, PRECISION)
		self.difference = flt(self.total_debit - self.total_credit, PRECISION)
		if not self.debit_entries or not self.credit_entries:
			errors.append(_("A batch needs at least one debit and one credit entry."))
		if self.difference != 0 or not (self.total_debit and self.total_credit):
			self.balanced_status = "Unbalanced"
			errors.append(_("Debit {0} does not equal Credit {1} (difference {2}).").format(
				self.total_debit, self.total_credit, self.difference))
		else:
			self.balanced_status = "Balanced"

		conn_company = frappe.db.get_value("T24 Connection Settings", self.connection, "company_id")
		if self.external_reference:
			for other in frappe.get_all("T24 Posting Batch", filters={"external_reference": self.external_reference,
					"name": ["!=", self.name or ""]}, pluck="name"):
				errors.append(_("Duplicate external reference {0} (batch {1}).").format(self.external_reference, other))
		if self.journal_entry and frappe.db.get_value("Journal Entry", self.journal_entry, "docstatus") == 2:
			errors.append(_("Source Journal Entry {0} is cancelled: this batch is invalid and cannot be used.").format(self.journal_entry))
		if self.journal_entry:
			for other in frappe.get_all("T24 Posting Batch", filters={"journal_entry": self.journal_entry,
					"name": ["!=", self.name or ""]}, pluck="name"):
				errors.append(_("Journal Entry {0} is already referenced by batch {1}.").format(self.journal_entry, other))

		for table, direction in SIDES:
			for row in self.get(table):
				row.currency = self.currency
				tag = f"{direction} #{row.idx} {row.erpnext_account}"
				if flt(row.amount, PRECISION) <= 0:
					errors.append(_("{0}: amount must be positive.").format(tag))
				name = self.resolve_mapping(row, direction)
				m = frappe.db.get_value("T24 Account Mapping", name, "*", as_dict=True) if name else None
				for fld in ("t24_target_type", "t24_account", "t24_category", "transaction_code", "mapping_direction", "position_type"):
					row.set(fld, None)
				if not m:
					errors.append(_("{0}: no approved mapping found; select a mapping.").format(tag))
					lines.append((direction, row, None))
					continue
				row.mapping = m.name
				row.t24_target_type, row.t24_account, row.t24_category = m.t24_target_type, m.t24_account, m.t24_category
				row.transaction_code, row.mapping_direction, row.position_type = m.transaction_code, m.direction, m.position_type
				if m.erpnext_account != row.erpnext_account:
					errors.append(_("{0}: mapping {1} belongs to account {2}.").format(tag, m.name, m.erpnext_account))
				if m.approval_status != "Approved":
					errors.append(_("{0}: mapping {1} is {2}, not Approved.").format(tag, m.name, m.approval_status))
				if m.verification_status != "Verified":
					errors.append(_("{0}: mapping {1} is not Verified.").format(tag, m.name))
				if m.mapping_status != "Validated":
					errors.append(_("{0}: mapping {1} is {2}.").format(tag, m.name, m.mapping_status))
				target = m.t24_category if m.t24_target_type == "P&L Category" else m.t24_account
				if not target or not m.transaction_code or not m.direction:
					errors.append(_("{0}: mapping {1} is incomplete (target/transaction code/direction).").format(tag, m.name))
				if m.direction != direction:
					errors.append(_("{0}: mapping direction is {1} but the entry is on the {2} side.").format(tag, m.direction, direction))
				acc = frappe.db.get_value("Account", row.erpnext_account, ["company", "account_currency"], as_dict=True)
				if not acc:
					errors.append(_("{0}: ERPNext account does not exist.").format(tag))
				else:
					if acc.company != self.company:
						errors.append(_("{0}: account belongs to company {1}, batch is {2}.").format(tag, acc.company, self.company))
					if acc.account_currency != self.currency:
						errors.append(_("{0}: ERPNext account currency {1} differs from batch currency {2}.").format(tag, acc.account_currency, self.currency))
				if m.erpnext_company != self.company:
					errors.append(_("{0}: mapping company {1} differs from batch company {2}.").format(tag, m.erpnext_company, self.company))
				if m.currency != self.currency or row.currency != self.currency:
					errors.append(_("{0}: currency mismatch (batch {1}, entry {2}, T24 target {3}).").format(tag, self.currency, row.currency, m.currency))
				if conn_company and m.t24_company and m.t24_company != conn_company:
					errors.append(_("{0}: T24 company {1} differs from the connection profile company {2}.").format(tag, m.t24_company, conn_company))
				lines.append((direction, row, m))

		self.error_message = "\n".join(errors) or None
		self.verification_status = "Dry Run Failed" if errors else "Dry Run Passed"
		self.preview = self.render_preview(lines, bool(errors))
		return errors

	def render_preview(self, lines, failed):
		e = escape_html
		rows = "".join(
			"<tr><td>{d}</td><td>{tt}</td><td>{tgt}</td><td>{cat}</td><td>{tc}</td><td>{pos}</td><td style='text-align:right'>{amt:,.2f} {ccy}</td><td>{erp}</td></tr>".format(
				d=e(d), tt=e(r.t24_target_type or "—"), tgt=e(r.t24_account or "—"), cat=e(r.t24_category or "—"),
				tc=e(r.transaction_code or "—"), pos=e(r.position_type or "—"), amt=flt(r.amount, PRECISION),
				ccy=e(r.currency or ""), erp=e(r.erpnext_account or "")) for d, r, m in lines)
		status = _("Dry run FAILED") if failed else _("Dry run passed")
		return ("<p><b>{s}</b> — {n}</p><table class='table table-bordered'><thead><tr><th>Side</th><th>Target</th><th>T24 Account</th>"
			"<th>T24 Category</th><th>Txn Code</th><th>Position</th><th>Amount</th><th>ERPNext Account</th></tr></thead><tbody>{r}</tbody></table>"
			"<p class='text-muted'>{note}</p>").format(s=e(status), n=e(_("SIMULATION ONLY — nothing was sent to T24.")), r=rows,
			note=e(_("Total Debit {0} / Total Credit {1} / Difference {2}. Not authorised. Not posted.").format(
				self.total_debit, self.total_credit, self.difference)))

	@frappe.whitelist()
	def run_dry_run(self):
		self.save()
		return {"verification_status": self.verification_status, "error_message": self.error_message}
