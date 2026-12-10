"""Phase 2.5.A tests (code level; synthetic fixtures; no T24 request is made, no ERPNext account is created).
Browser/RTL rendering is NOT covered here."""
import os
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration import coa_mapping as cm
from lbi_core_banking_integration.tests.test_phase1 import make_settings
from lbi_core_banking_integration.tests.test_phase22 import REVIEWER, cleanup, ensure_reviewer, verify_and_approve

DEP, ACC, FE = "Depreciation - A", "Accumulated Depreciation - A", "Furniture and Fixtures - A"


def user_with(email, role):
	if not frappe.db.exists("User", email):
		frappe.get_doc({"doctype": "User", "email": email, "first_name": "T", "send_welcome_email": 0,
			"roles": [{"role": role}]}).insert(ignore_permissions=True)


class TestPhase25A(IntegrationTestCase):
	def setUp(self):
		cleanup()
		if not all(frappe.db.exists("Account", a) for a in (DEP, ACC, FE)):
			self.skipTest("Aljedar accounts unavailable")
		self.company = frappe.db.get_value("Account", DEP, "company")
		self.ccy = frappe.db.get_value("Account", DEP, "account_currency")
		self.cat = frappe.db.get_value("T24 Category", {}, "name")
		self.conn = make_settings().name
		self.t24 = frappe.get_doc({"doctype": "T24 Account", "t24_key": f"{self.conn}::GB0010001::TESTACC1", "connection": self.conn,
			"t24_company": "GB0010001", "t24_record_id": "TESTACC1", "account_number": "TESTACC1", "currency": self.ccy,
			"category_code": "16205"}).insert(ignore_permissions=True).name

	def tearDown(self):
		frappe.set_user("Administrator")
		cleanup()
		for u in ("t24_sales@example.com", "t24_accuser@example.com"):
			if frappe.db.exists("User", u):
				frappe.delete_doc("User", u, force=1, ignore_permissions=True)

	def mk(self, account=DEP, direction="Debit", kind="P&L", **kw):
		d = {"doctype": "T24 Account Mapping", "erpnext_company": self.company, "erpnext_account": account, "direction": direction,
			"transaction_code": "116", "notes": "TEST-25a"}
		if kind == "P&L":
			d.update(t24_target_type="P&L Category", t24_category=self.cat, currency=self.ccy, t24_company="GB0010001")
		else:
			d.update(t24_target_type="Internal Account", t24_account=self.t24)
		d.update(kw)
		return frappe.get_doc(d).insert(ignore_permissions=True)

	def test_tree_and_company_filter(self):
		tree = cm.get_account_tree(self.company)
		names = {a.name for a in tree}
		self.assertIn(DEP, names)
		self.assertTrue(all(a.parent_account in names or not a.parent_account for a in tree))  # hierarchy intact
		self.assertTrue(all(frappe.db.get_value("Account", a.name, "company") == self.company for a in tree))
		other = frappe.db.get_value("Company", {"name": ["!=", self.company]})
		if other:
			self.assertFalse({a.name for a in cm.get_account_tree(other)} & names)
		only = cm.get_account_tree(self.company, classification="Expense")
		self.assertTrue(all((not a.is_group and a.root_type == "Expense") or a.is_group for a in only))

	def test_directory_is_a_labelled_local_view(self):
		live = frappe.db.get_value("T24 Connection Settings", {"connection_name": ["not like", "TEST-%"]})
		if not live:
			self.skipTest("no live profile")
		d = cm.get_t24_directory(live, view="all", page_size=50)
		self.assertIn("not the official T24", d["note"])
		self.assertLessEqual(d["shown"], 50)
		d2 = cm.get_t24_directory(live, view="with_accounts")
		self.assertTrue(d2["groups"])
		cats = [c for g in d2["groups"] for c in g["categories"]]
		self.assertTrue(all(c["accounts"] or c["mapping_status"] != "Unmapped" for c in cats))
		self.assertTrue(all(c["classification"] in ("Internal Account category", "Unknown") or c["classification_source"] for c in cats))  # no unsupported classification

	def test_mapping_types_currency_and_asset_category(self):
		inte = self.mk(ACC, "Credit", "Internal", transaction_code="166", position_type="TR")
		self.assertEqual(inte.mapping_status, "Validated", inte.validation_message)
		pl = self.mk(DEP, "Debit", "P&L", asset_category="Furniture and Equipment")
		self.assertEqual((pl.mapping_status, pl.asset_category), ("Validated", "Furniture and Equipment"))
		bad = self.mk(FE, "Debit", "P&L", currency="XXX")
		self.assertEqual(bad.mapping_status, "Invalid")
		self.assertIn("Currency mismatch", bad.validation_message)

	def test_duplicate_and_ambiguity_prevented(self):
		self.mk(DEP, "Debit", "P&L")
		with self.assertRaises(frappe.ValidationError):
			self.mk(DEP, "Debit", "P&L")  # exact duplicate
		with self.assertRaises(frappe.ValidationError) as cm_:
			self.mk(DEP, "Debit", "P&L", asset_category="Furniture and Equipment")  # generic + specific = ambiguous
		self.assertIn("Ambiguous", str(cm_.exception))
		self.mk(DEP, "Credit", "P&L", transaction_code="166")  # other direction is fine

	def test_segregation_verify_approve_reset(self):
		m = self.mk()
		self.assertEqual((m.verification_status, m.approval_status), ("Unverified", "Pending"))
		with self.assertRaises(frappe.ValidationError):
			m.reload(); m.verification_status = "Verified"; m.save(ignore_permissions=True)  # not via the button
		m.reload()
		m.verify()
		with self.assertRaises(frappe.ValidationError):
			m.approve()  # the creator cannot approve
		ensure_reviewer()
		frappe.set_user(REVIEWER)
		try:
			frappe.get_doc("T24 Account Mapping", m.name).approve()
		finally:
			frappe.set_user("Administrator")
		m.reload()
		self.assertEqual(m.approval_status, "Approved")
		with self.assertRaises(frappe.ValidationError):
			frappe.delete_doc("T24 Account Mapping", m.name)  # approved cannot be removed
		m.transaction_code = "117"
		m.save(ignore_permissions=True)
		self.assertEqual((m.verification_status, m.approval_status), ("Unverified", "Pending"))
		# a reviewer who materially changes a mapping becomes ineligible to approve it
		frappe.set_user(REVIEWER)
		try:
			doc = frappe.get_doc("T24 Account Mapping", m.name)
			doc.transaction_code = "118"
			doc.save()
			doc.verify()
			with self.assertRaises(frappe.ValidationError):
				doc.approve()
		finally:
			frappe.set_user("Administrator")

	def test_status_calculation_and_stats(self):
		S = cm.account_status
		M = lambda **k: dict({"asset_category": None, "direction": "Debit", "mapping_status": "Validated",
			"approval_status": "Pending", "verification_status": "Unverified"}, **k)
		self.assertEqual(S([]), "Unmapped") if False else None
		self.assertEqual(cm._status([]), "Unmapped")
		self.assertEqual(cm._status([M()]), "Pending")
		self.assertEqual(cm._status([M(verification_status="Verified")]), "Verified")  # never Approved
		self.assertEqual(cm._status([M(approval_status="Approved")]), "Approved")
		self.assertEqual(cm._status([M(mapping_status="Invalid")]), "Invalid")
		self.assertEqual(cm._status([M(), M(asset_category="X")]), "Ambiguous")
		before = cm.get_stats(self.company)
		self.mk()
		after = cm.get_stats(self.company)
		self.assertEqual(after["mapped_accounts"], before["mapped_accounts"] + 1)
		self.assertEqual(after["approved_mappings"], before["approved_mappings"])  # pending is not approved
		self.assertEqual(after["pending_mappings"], before["pending_mappings"] + 1)
		self.assertEqual(after["unmapped_accounts"], before["eligible_accounts"] - after["mapped_accounts"])
		self.assertLessEqual(after["eligible_accounts"], after["total_leaf_accounts"])

	def test_suggestions_need_two_signals_and_are_not_saved(self):
		n = frappe.db.count("T24 Account Mapping")
		out = cm.suggest_mappings(self.company, DEP, connection=self.conn)
		for s in out:
			self.assertGreaterEqual(len(s["signals"]), 2)
			self.assertEqual(s["status"], "Suggested, unverified")
		self.assertEqual(frappe.db.count("T24 Account Mapping"), n)
		with self.assertRaises(frappe.ValidationError):
			cm.suggest_mappings(self.company, "Fixed Assets - A")  # group account

	def test_account_sync_uses_verified_criteria_only(self):
		from lbi_core_banking_integration import customers
		cat = frappe.get_doc({"doctype": "T24 Category", "t24_key": f"{self.conn}::GB0010001::16205", "connection": self.conn,
			"t24_company": "GB0010001", "t24_record_id": "16205", "category_code": "16205", "description": "x"}).insert(ignore_permissions=True)
		with mock.patch("lbi_core_banking_integration.customers.sync.sync_entity", return_value="LOG") as m, \
				mock.patch("lbi_core_banking_integration.customers._result", side_effect=lambda x: x):
			customers.sync_accounts_by_category(cat.name)
		args, kw = m.call_args
		self.assertEqual((args[1], kw["criteria"], kw["limit"]), ("Account", "CATEGORY:EQ=16205", 50))

	def test_roles_enforced_server_side(self):
		user_with("t24_sales@example.com", "Sales User")
		user_with("t24_accuser@example.com", "Accounts User")
		frappe.set_user("t24_sales@example.com")
		try:
			for fn, a in ((cm.get_account_tree, (self.company,)), (cm.get_stats, (self.company,)), (cm.get_t24_directory, ())):
				with self.assertRaises(frappe.PermissionError):
					fn(*a)
		finally:
			frappe.set_user("Administrator")
		m = self.mk()
		frappe.set_user("t24_accuser@example.com")
		try:
			self.assertTrue(cm.get_stats(self.company))  # may view
			with self.assertRaises(frappe.PermissionError):
				cm.save_mapping({"erpnext_company": self.company, "erpnext_account": ACC, "t24_target_type": "Internal Account",
					"t24_account": self.t24, "direction": "Credit", "transaction_code": "166", "notes": "TEST-x"})
			with self.assertRaises(frappe.PermissionError):
				cm.review_mapping(m.name, "verify")
		finally:
			frappe.set_user("Administrator")

	def test_arabic_and_rtl_code_level(self):
		base = os.path.join(frappe.get_app_path("lbi_core_banking_integration"))
		ar = open(os.path.join(base, "translations", "ar.csv"), encoding="utf-8").read()
		self.assertIn("ربط الشجرة المحاسبية", ar)
		js = open(os.path.join(base, "lbi_core_banking_integration", "page", "chart_of_accounts_mapping", "chart_of_accounts_mapping.js"), encoding="utf-8").read()
		self.assertIn("[dir=rtl]", js)
		self.assertIn("Chart of Accounts Mapping", js)
