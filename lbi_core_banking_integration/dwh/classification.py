"""Deposit / withdrawal classification of statement entries.

An entry is classified only when BOTH are independently verified and approved: (1) the sign convention of the connection, (2) the class of its
transaction code. Otherwise it stays unclassified with the reason shown. Totals use only classified entries, per currency, never mixed."""
from decimal import Decimal

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

APPROVER_ROLES = ("System Manager", "T24 Integration Manager", "Accounts Manager")
CUST = "Customer deposit/withdrawal"
NATURES = (CUST, "Transfer", "Fee or charge", "Interest", "Reversal or correction", "Other (not a deposit or withdrawal)")
CREDIT_POSITIVE = "Positive = credit (increase), negative = debit (decrease)"
DEBIT_POSITIVE = "Positive = debit (decrease), negative = credit (increase)"
LABELS = {  # (nature, direction) -> label
	(CUST, "Credit"): "Deposit", (CUST, "Debit"): "Withdrawal", ("Transfer", "Credit"): "Transfer in", ("Transfer", "Debit"): "Transfer out",
	("Fee or charge", "Credit"): "Fee refund", ("Fee or charge", "Debit"): "Fee or charge", ("Interest", "Credit"): "Interest credited", ("Interest", "Debit"): "Interest debited",
	("Reversal or correction", "Credit"): "Reversal (credit)", ("Reversal or correction", "Debit"): "Reversal (debit)",
	(NATURES[5], "Credit"): "Other credit", (NATURES[5], "Debit"): "Other debit"}
KEYWORDS = [("Customer deposit/withdrawal", ("deposit", "withdraw")), ("Transfer", ("transfer",)), ("Interest", ("interest",)), ("Fee or charge", ("charge", "fee", "commission")),
	("Reversal or correction", ("revers", "cancel", "correction"))]


class ReviewDocument(Document):
	"""Verify / approve with segregation of duties: the creator or last material editor cannot approve; material edits reset the review."""
	KEY_FIELDS = ()

	def _before(self):
		return self.get_doc_before_save()

	def validate(self):
		old = self._before()
		if self.is_new():
			self.verification_status, self.approval_status, self.last_changed_by = "Unverified", "Pending", frappe.session.user
			self.verified_by = self.verified_on = self.approved_by = self.approved_on = None
		elif not self.flags.review_change:
			if old and (self.verification_status != old.verification_status or self.approval_status != old.approval_status):
				frappe.throw(_("Verification and approval change only with the Verify and Approve buttons."))
			if old and any((self.get(f) or "") != (old.get(f) or "") for f in self.KEY_FIELDS):
				self.last_changed_by = frappe.session.user
				if old.verification_status != "Unverified" or old.approval_status != "Pending":
					self.verification_status, self.approval_status = "Unverified", "Pending"
					self.verified_by = self.verified_on = self.approved_by = self.approved_on = None
					frappe.msgprint(_("The record changed, so verification and approval were reset."), indicator="orange")
		self.check_complete()

	def check_complete(self):
		pass

	def _need_role(self):
		if not (set(APPROVER_ROLES) & set(frappe.get_roles())):
			frappe.throw(_("You are not allowed to verify or approve."), frappe.PermissionError)

	def _save_review(self, **vals):
		self.flags.review_change = True
		self.update(vals)
		try:
			self.save()
		finally:
			self.flags.review_change = False

	@frappe.whitelist()
	def verify(self):
		self._need_role()
		self.check_complete(strict=True)
		self._save_review(verification_status="Verified", verified_by=frappe.session.user, verified_on=now_datetime())

	@frappe.whitelist()
	def approve(self):
		self._need_role()
		if frappe.session.user in (self.owner, self.last_changed_by):
			frappe.throw(_("Segregation of duties: the user who created or last changed this record cannot approve it."))
		if self.verification_status != "Verified":
			frappe.throw(_("Verify the record before approving it."))
		self._on_approve()
		self._save_review(approval_status="Approved", approved_by=frappe.session.user, approved_on=now_datetime())

	@frappe.whitelist()
	def reject(self):
		self._need_role()
		self._save_review(approval_status="Rejected", approved_by=frappe.session.user, approved_on=now_datetime())

	def _on_approve(self):
		pass


# ---------------------------------------------------------------- engine
def active_convention(connection):
	rec = frappe.get_all("T24 Sign Convention", filters={"connection": connection, "approval_status": "Approved", "verification_status": "Verified"}, order_by="approved_on desc", limit=1, pluck="convention")
	return {CREDIT_POSITIVE: "credit_positive", DEBIT_POSITIVE: "debit_positive"}.get(rec[0]) if rec else None


def approved_classes(connection):
	return {r.transaction_code: r.movement_nature for r in frappe.get_all("T24 Transaction Code Class", filters={"connection": connection, "approval_status": "Approved", "verification_status": "Verified", "movement_nature": ["is", "set"]},
		fields=["transaction_code", "movement_nature"])}


def approved_card_codes(connection):
	meta = frappe.get_meta("T24 Transaction Code Class")
	if not meta.has_field("applies_to_card"):
		return set()
	return {r.transaction_code for r in frappe.get_all("T24 Transaction Code Class", filters={"connection": connection, "approval_status": "Approved", "verification_status": "Verified", "applies_to_card": 1},
		pluck="transaction_code")}


def direction_of(sign, convention):
	if sign not in ("Positive", "Negative") or not convention:
		return None
	credit = (sign == "Positive") == (convention == "credit_positive")
	return "Credit" if credit else "Debit"


def classify(sign, code, convention, classes):
	"""-> {'direction','classification','reason'}; classification is None unless both conditions hold."""
	if not convention:
		return {"direction": None, "classification": None, "reason": _("Sign convention not approved")}
	d = direction_of(sign, convention)
	if not d:
		return {"direction": None, "classification": None, "reason": _("No amount sign returned")}
	nature = classes.get(code)
	if not nature:
		return {"direction": d, "classification": None, "reason": _("Transaction code {0} has no approved class").format(code or "-")}
	return {"direction": d, "classification": LABELS[(nature, d)], "reason": None}


def amount_of(e):
	"""Absolute amount in the entry's own currency: the foreign amount, or the local amount when none is returned."""
	v = e.get("amount_fcy") if e.get("amount_fcy") not in (None, "") else e.get("amount_lcy")
	return abs(Decimal(v)) if v not in (None, "") else None


def summarize(entries, convention, classes):
	"""Per currency counts and totals of classified entries only. Unclassified entries are counted, never summed."""
	out = {}
	for e in entries:
		c = classify(e.get("amount_sign"), e.get("transaction_code"), convention, classes)
		d = out.setdefault(e.get("currency") or "(empty)", {"entries": 0, "deposits": 0, "deposit_total": Decimal(0), "withdrawals": 0, "withdrawal_total": Decimal(0), "other_classified": 0, "unclassified": 0})
		d["entries"] += 1
		amt = amount_of(e)
		if c["classification"] == "Deposit" and amt is not None:
			d["deposits"] += 1
			d["deposit_total"] += amt
		elif c["classification"] == "Withdrawal" and amt is not None:
			d["withdrawals"] += 1
			d["withdrawal_total"] += amt
		elif c["classification"]:
			d["other_classified"] += 1
		else:
			d["unclassified"] += 1
	return {k: dict(v, deposit_total=str(v["deposit_total"]), withdrawal_total=str(v["withdrawal_total"])) for k, v in out.items()}


# ---------------------------------------------------------------- suggestions and evidence (never approved automatically)
def suggest_nature(narrative):
	n = (narrative or "").lower()
	for nature, kws in KEYWORDS:
		if any(k in n for k in kws):
			return nature, f"Narrative keyword: {next(k for k in kws if k in n)}"
	return None, None


@frappe.whitelist()
def suggest_code_classes(connection: str):
	"""Creates PENDING, UNVERIFIED records for the transaction codes found in stored statement entries (keyword suggestions only)."""
	frappe.only_for(APPROVER_ROLES)
	codes = frappe.db.sql("select distinct transaction_code from `tabT24 Statement Entry` where connection=%s and transaction_code is not null and transaction_code!=''", connection)
	created = 0
	for (code,) in codes:
		key = f"{connection}::{code}"
		if frappe.db.exists("T24 Transaction Code Class", {"class_key": key}):
			continue
		narrative = frappe.db.get_value("T24 Reference Data", {"connection": connection, "ref_type": "Transaction Code", "ref_id": code}, "description")
		nature, why = suggest_nature(narrative)
		frappe.get_doc({"doctype": "T24 Transaction Code Class", "class_key": key, "connection": connection, "transaction_code": code, "narrative": narrative,
			"movement_nature": nature, "suggestion": why}).insert()
		created += 1
	return {"created": created, "codes": len(codes)}


def sign_evidence(connection):
	"""Cross-checks stored entries whose T24 narrative says Debit or Credit against the sign of the amount."""
	rows = frappe.db.sql("""select s.amount_sign, r.description, count(*) from `tabT24 Statement Entry` s join `tabT24 Reference Data` r
		on r.ref_type='Transaction Code' and r.ref_id=s.transaction_code and r.connection=s.connection where s.connection=%s and s.amount_sign in ('Positive','Negative') group by 1,2""", connection)
	cons = incons = 0
	for sign, narrative, n in rows:
		t = f" {narrative.lower()} "
		is_dr, is_cr = (" debit" in t or " dr " in t or "in.dr." in t), (" credit" in t or " cr " in t or "in.cr." in t)
		if is_dr == is_cr:
			continue
		if (is_cr and sign == "Positive") or (is_dr and sign == "Negative"):
			cons += n
		else:
			incons += n
	return {"consistent": int(cons), "inconsistent": int(incons)}
