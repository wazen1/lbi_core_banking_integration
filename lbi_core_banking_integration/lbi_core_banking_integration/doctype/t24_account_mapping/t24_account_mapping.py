import frappe
from frappe import _
from frappe.model.document import Document

APPROVER_ROLES = {"System Manager", "T24 Integration Manager", "Accounts Manager"}
# Changing any of these invalidates a previous approval.
KEY_FIELDS = ("erpnext_company", "erpnext_account", "asset_category", "t24_target_type", "t24_account",
	"t24_category", "t24_company", "transaction_code", "direction", "position_type", "currency")


class T24AccountMapping(Document):
	def validate(self):
		self.t24_target_type = self.t24_target_type or "Internal Account"
		dup = None
		for r in frappe.get_all("T24 Account Mapping", filters={"erpnext_company": self.erpnext_company,
				"erpnext_account": self.erpnext_account, "name": ["!=", self.name or ""]},
				fields=["name", "asset_category", "direction", "t24_target_type"]):
			if (r.asset_category or "") == (self.asset_category or "") and (r.direction or "") == (self.direction or "") \
					and (r.t24_target_type or "Internal Account") == self.t24_target_type:
				dup = r.name
		if dup:
			frappe.throw(_("ERPNext Account {0} is already mapped ({1}) for this asset category, target type and direction.")
				.format(self.erpnext_account, dup))
		self.guard_approval()
		self.check_ambiguity()
		self.run_validation()

	def guard_approval(self):
		"""Approval/verification only change through their buttons; material edits reset both
		and make the editor the "last changed by" user (who may not approve)."""
		old = self.get_doc_before_save()
		if self.is_new():
			self.approval_status, self.approved_by, self.verification_status = "Pending", None, "Unverified"
			self.last_changed_by = frappe.session.user
			return
		if not self.flags.review_change:
			if old and self.approval_status != old.approval_status:
				frappe.throw(_("Approval Status can only be changed with the Approve or Reject button."))
			if old and self.verification_status != old.verification_status:
				frappe.throw(_("Verification Status can only be changed with the Verify button."))
		if old and not self.flags.review_change and any((self.get(f) or "") != (old.get(f) or "") for f in KEY_FIELDS):
			self.last_changed_by = frappe.session.user
			if old.approval_status != "Pending" or old.verification_status != "Unverified":
				self.approval_status, self.approved_by, self.verification_status = "Pending", None, "Unverified"
				self.verified_on = self.verified_by = None
				frappe.msgprint(_("The mapping changed, so verification and approval were reset."), indicator="orange")

	def check_ambiguity(self):
		"""An account may not carry both a generic (no asset category) and an asset-category-specific mapping
		for the same direction: which one applies would be ambiguous."""
		others = frappe.get_all("T24 Account Mapping", filters={"erpnext_company": self.erpnext_company,
			"erpnext_account": self.erpnext_account, "direction": self.direction or "", "name": ["!=", self.name or ""]},
			fields=["name", "asset_category"])
		for o in others:
			if bool(o.asset_category) != bool(self.asset_category):
				frappe.throw(_("Ambiguous mapping: {0} already maps this account and direction {1} an asset category. "
					"Use asset-category mappings for every case or none.").format(o.name, _("with") if o.asset_category else _("without")))

	def on_trash(self):
		if self.approval_status == "Approved":
			frappe.throw(_("An approved mapping cannot be removed. Reject it first."))

	def run_validation(self):
		"""Set mapping_status/validation_message. Never alters the ERPNext Chart of Accounts."""
		problems = []
		acc = frappe.db.get_value("Account", self.erpnext_account,
			["company", "is_group", "disabled", "account_currency"], as_dict=True)
		if not acc:
			problems.append(_("ERPNext Account does not exist."))
		else:
			if acc.company != self.erpnext_company:
				problems.append(_("Account belongs to company {0}, not {1}.").format(acc.company, self.erpnext_company))
			if acc.is_group:
				problems.append(_("ERPNext Account is a group account."))
			if acc.disabled:
				problems.append(_("ERPNext Account is disabled."))
		if self.asset_category and not frappe.db.exists("Asset Category", self.asset_category):
			problems.append(_("Asset Category does not exist."))
		if self.direction not in ("Debit", "Credit"):
			problems.append(_("Debit/Credit Direction is required."))
		if not (self.transaction_code or "").strip():
			problems.append(_("Transaction Code is required."))

		if self.t24_target_type == "P&L Category":
			if self.t24_account:
				problems.append(_("A P&L Category target must not have a T24 Account."))
			if not self.t24_category:
				problems.append(_("T24 Category is required for a P&L Category target."))
			elif not frappe.db.exists("T24 Category", self.t24_category):
				problems.append(_("T24 Category has not been synchronised from T24."))
			if not (self.currency or "").strip():
				problems.append(_("Currency is required for a P&L Category target."))
			if not self.t24_company:
				problems.append(_("T24 Company is required for a P&L Category target."))
		else:
			t24 = frappe.db.get_value("T24 Account", self.t24_account, ["currency", "t24_company"], as_dict=True) \
				if self.t24_account else None
			if not t24:
				problems.append(_("T24 Account has not been retrieved from T24 (ACCOUNT enquiry)."))
			else:
				self.currency = t24.currency
				self.t24_company = t24.t24_company
		if acc and self.currency and acc.account_currency and self.currency != acc.account_currency:
			problems.append(_("Currency mismatch: ERPNext {0} vs T24 {1}.").format(acc.account_currency, self.currency))
		self.mapping_status = "Invalid" if problems else "Validated"
		self.validation_message = "\n".join(problems)

	@frappe.whitelist()
	def validate_mapping(self):
		self.run_validation()
		self.save()
		return {"status": self.mapping_status, "message": self.validation_message}

	def _require_approver(self):
		if not (APPROVER_ROLES & set(frappe.get_roles())):
			frappe.throw(_("You are not allowed to approve or reject mappings."), frappe.PermissionError)

	def _review_save(self, **vals):
		self.flags.review_change = True
		self.update(vals)
		try:
			self.save()
		finally:
			self.flags.review_change = False

	@frappe.whitelist()
	def verify(self):
		self._require_approver()
		self.run_validation()
		if self.mapping_status != "Validated":
			frappe.throw(_("Only a validated mapping can be verified:\n{0}").format(self.validation_message))
		self._review_save(verification_status="Verified", verified_on=frappe.utils.now_datetime(), verified_by=frappe.session.user)
		return self.verification_status

	@frappe.whitelist()
	def approve(self):
		self._require_approver()
		if frappe.session.user in (self.owner, self.last_changed_by):
			frappe.throw(_("Segregation of duties: the user who created or last changed a mapping cannot approve it."))
		self.run_validation()
		if self.mapping_status != "Validated":
			frappe.throw(_("Only a validated mapping can be approved:\n{0}").format(self.validation_message))
		if self.verification_status != "Verified":
			frappe.throw(_("Verify the mapping (target and transaction code confirmed in T24) before approving."))
		self._review_save(approval_status="Approved", approved_by=frappe.session.user)
		return self.approval_status

	@frappe.whitelist()
	def reject(self):
		self._require_approver()
		self._review_save(approval_status="Rejected", approved_by=frappe.session.user)
		return self.approval_status
