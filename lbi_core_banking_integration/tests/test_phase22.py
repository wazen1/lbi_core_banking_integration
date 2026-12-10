"""Phase 2.2 tests: mapping extension and Posting Batch dry run.

All data is synthetic (TEST- prefixed). No request is sent to T24 and no
ERPNext financial record is created: ERPNext accounts are existing leaf accounts
that are only read.
"""
import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration.tests.test_phase1 import make_settings, cleanup as cleanup1

DEP, ACC = "Depreciation - A", "Accumulated Depreciation - A"


REVIEWER = "t24reviewer@example.com"


def ensure_reviewer():
	if not frappe.db.exists("User", REVIEWER):
		frappe.get_doc({"doctype": "User", "email": REVIEWER, "first_name": "T24 Reviewer", "send_welcome_email": 0,
			"roles": [{"role": "T24 Integration Manager"}]}).insert(ignore_permissions=True)
	return REVIEWER


def verify_and_approve(m):
	"""Maker/checker: the creator verifies, an independent reviewer approves."""
	m.verify()
	frappe.set_user(ensure_reviewer())
	try:
		frappe.get_doc("T24 Account Mapping", m.name).approve()
	finally:
		frappe.set_user("Administrator")
	m.reload()
	return m


def cleanup():
	frappe.db.delete("T24 Posting Batch", {"external_reference": ["like", "TEST-%"]})
	frappe.db.delete("T24 Account Mapping", {"notes": ["like", "TEST-%"]})
	if frappe.db.exists("User", REVIEWER):
		frappe.delete_doc("User", REVIEWER, force=1, ignore_permissions=True)
	frappe.db.commit()
	cleanup1()


class TestPhase22(IntegrationTestCase):
	def setUp(self):
		cleanup()
		if not (frappe.db.exists("Account", DEP) and frappe.db.exists("Account", ACC)):
			self.skipTest("ERPNext depreciation accounts not available")
		self.company = frappe.db.get_value("Account", DEP, "company")
		self.ccy = frappe.db.get_value("Account", DEP, "account_currency")
		self.cat = frappe.db.get_value("T24 Category", {}, "name")
		if not self.cat:
			self.skipTest("no synchronised T24 Category")
		self.conn = make_settings().name
		self.t24 = self.t24acc("TEST-ACC-1", self.ccy)

	def tearDown(self):
		cleanup()

	def t24acc(self, rid, ccy):
		return frappe.get_doc({"doctype": "T24 Account", "t24_key": f"{self.conn}::GB0010001::{rid}", "connection": self.conn,
			"t24_company": "GB0010001", "t24_record_id": rid, "account_number": rid, "currency": ccy}).insert(ignore_permissions=True).name

	def mapping(self, account, direction, ptype, **kw):
		d = {"doctype": "T24 Account Mapping", "erpnext_company": self.company, "erpnext_account": account,
			"direction": direction, "transaction_code": "116" if direction == "Debit" else "166", "notes": "TEST-map", **kw}
		if ptype == "P&L":
			d.update(t24_target_type="P&L Category", t24_category=self.cat, currency=self.ccy, t24_company="GB0010001")
		else:
			d.update(t24_target_type="Internal Account", t24_account=kw.pop("t24", self.t24), position_type="TR")
		d.pop("t24", None)
		return frappe.get_doc(d).insert(ignore_permissions=True)

	def approve(self, m):
		return verify_and_approve(m)

	def batch(self, ref, debit=100, credit=100, mdr=None, mcr=None, ccy=None):
		d = {"doctype": "T24 Posting Batch", "external_reference": ref, "connection": self.conn, "company": self.company,
			"currency": ccy or self.ccy,
			"debit_entries": [{"erpnext_account": DEP, "amount": debit, "mapping": mdr.name}],
			"credit_entries": [{"erpnext_account": ACC, "amount": credit, "mapping": mcr.name}]}
		return frappe.get_doc(d)

	def good(self):
		return self.approve(self.mapping(DEP, "Debit", "P&L")), self.approve(self.mapping(ACC, "Credit", "Internal"))

	def test_mapping_targets_and_validation(self):
		pl, inte = self.mapping(DEP, "Debit", "P&L"), self.mapping(ACC, "Credit", "Internal")
		self.assertEqual(pl.mapping_status, "Validated", pl.validation_message)
		self.assertEqual(inte.mapping_status, "Validated", inte.validation_message)
		self.assertEqual((pl.approval_status, inte.approval_status), ("Pending", "Pending"))
		bad = self.mapping("Furniture and Fixtures - A", "Debit", "Internal", t24=self.t24acc("TEST-USD", "USD")) \
			if self.ccy != "USD" else None
		if bad:
			self.assertEqual(bad.mapping_status, "Invalid")
			self.assertIn("Currency mismatch", bad.validation_message)

	def test_approval_is_manual_and_resets(self):
		m = self.mapping(DEP, "Debit", "P&L")
		m.approval_status = "Approved"
		with self.assertRaises(frappe.ValidationError):
			m.save(ignore_permissions=True)
		m = frappe.get_doc("T24 Account Mapping", m.name)
		with self.assertRaises(frappe.ValidationError):  # unverified cannot be approved
			m.approve()
		self.approve(m)
		m.reload()
		self.assertEqual(m.approval_status, "Approved")
		m.transaction_code = "117"
		m.save(ignore_permissions=True)
		self.assertEqual(m.approval_status, "Pending")

	def test_balanced_dry_run(self):
		mdr, mcr = self.good()
		b = self.batch("TEST-1", mdr=mdr, mcr=mcr).insert(ignore_permissions=True)
		self.assertEqual(b.verification_status, "Dry Run Passed", b.error_message)
		self.assertEqual((b.balanced_status, b.difference), ("Balanced", 0))
		self.assertEqual(b.posting_status, "Not Posted - Dry Run Only")
		self.assertEqual(b.authorization_status, "Not Authorized")
		self.assertFalse(b.t24_batch_reference)
		self.assertIn("116", b.preview)
		self.assertIn("SIMULATION ONLY", b.preview)

	def test_unbalanced_rejected(self):
		mdr, mcr = self.good()
		b = self.batch("TEST-2", debit=100, credit=99.5, mdr=mdr, mcr=mcr).insert(ignore_permissions=True)
		self.assertEqual((b.verification_status, b.balanced_status), ("Dry Run Failed", "Unbalanced"))
		self.assertIn("does not equal", b.error_message)

	def test_currency_mismatch_rejected(self):
		mdr, mcr = self.good()
		other = "EUR" if self.ccy != "EUR" else "USD"
		b = self.batch("TEST-3", mdr=mdr, mcr=mcr, ccy=other).insert(ignore_permissions=True)
		self.assertEqual(b.verification_status, "Dry Run Failed")
		self.assertIn("currency", b.error_message.lower())

	def test_duplicate_reference_prevented(self):
		mdr, mcr = self.good()
		self.batch("TEST-4", mdr=mdr, mcr=mcr).insert(ignore_permissions=True)
		with self.assertRaises(frappe.DuplicateEntryError):
			self.batch("TEST-4", mdr=mdr, mcr=mcr).insert(ignore_permissions=True)

	def test_unapproved_mapping_and_direction_rejected(self):
		mdr = self.mapping(DEP, "Debit", "P&L")  # pending
		mcr = self.approve(self.mapping(ACC, "Debit", "Internal"))  # wrong direction for credit side
		b = self.batch("TEST-5", mdr=mdr, mcr=mcr).insert(ignore_permissions=True)
		self.assertEqual(b.verification_status, "Dry Run Failed")
		self.assertIn("not Approved", b.error_message)
		self.assertIn("mapping direction is Debit", b.error_message)

	def test_status_cannot_be_changed_to_posted(self):
		mdr, mcr = self.good()
		b = self.batch("TEST-6", mdr=mdr, mcr=mcr).insert(ignore_permissions=True)
		b.posting_status, b.authorization_status, b.t24_batch_reference = "Posted", "Authorized", "DC1"
		b.save(ignore_permissions=True)
		self.assertEqual((b.posting_status, b.authorization_status, b.t24_batch_reference),
			("Not Posted - Dry Run Only", "Not Authorized", None))
