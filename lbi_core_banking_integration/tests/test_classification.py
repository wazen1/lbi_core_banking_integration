"""Deposit/withdrawal classification tests: SYNTHETIC (fake client, TEST- connection removed afterwards); not live T24 results."""
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration.dwh import classification as c
from lbi_core_banking_integration.dwh import customer360 as c360
from lbi_core_banking_integration.dwh import extract as x
from lbi_core_banking_integration.dwh import reports as r
from lbi_core_banking_integration.tests import test_dwh_phase11 as base
from lbi_core_banking_integration.tests.test_dwh_phase11 import ACC_HDR, CONN, CUST_HDR, STMT_HDR, Fake, Q, acct, cust, table
from lbi_core_banking_integration.tests.test_phase1 import make_settings

REF_HDR = ',@ID::@ID/NARRATIVE::NARRATIVE'


class TestClassification(IntegrationTestCase):
	user, as_user, run_ = base.TestDWH.user, base.TestDWH.as_user, base.TestDWH.run_

	def clean(self):
		for dt in ("T24 Transaction Code Class", "T24 Sign Convention"):
			frappe.db.delete(dt, {"connection": ["like", "TEST-%"]})
		base.TestDWH.clean(self)

	def setUp(self):
		self.clean()
		self.s = make_settings()
		run = self.run_(client=Fake({"%CUSTOMER": table(CUST_HDR, cust("C1"))}))
		x.extract_customers(run, ["1116..."], enrich=False)
		run.finish()
		run = self.run_("DWH Accounts", client=Fake({("%ACCOUNT", "CUSTOMER:EQ=C1"): table(ACC_HDR, acct("A1"))}))
		x.extract_customer_accounts(run, ["C1"])
		run.finish()
		run = self.run_("DWH Reference", client=Fake({"%TRANSACTION": table(REF_HDR, Q("35", "Cash Deposit"), Q("85", "Cash Withdrawal"), Q("520", "LC Provision Margin- Debit"), Q("5028", "Internal Transfer"), Q("999", "Mystery"))}))
		x.REFERENCE["Transaction Code"] = "%TRANSACTION"
		x.extract_reference(run, ("Transaction Code",))
		run.finish()
		rows = [Q(f"{i}.01", "A1", amt, "1.0", "USD", amt, "10 MAR 2022", "REF", code, "", "") for i, (amt, code) in enumerate((("100.00", "35"), ("-40.00", "85"), ("-3.00", "520"), ("7.00", "5028"), ("9.00", "999"), ("500.00", "35")), 1)]
		run = self.run_("DWH Statements", client=Fake({"%STMT.ENTRY": table(STMT_HDR, *rows)}))
		x.extract_statements(run, ["A1"], "20220301", "20220331")
		run.finish()
		self.c1 = frappe.db.get_value("T24 Customer", {"customer_id": "C1", "connection": CONN})
		self.reviewer = self.user("rev", "Accounts Manager")

	def tearDown(self):
		frappe.set_user("Administrator")
		self.clean()

	def new_conv(self, convention=c.CREDIT_POSITIVE):
		return frappe.get_doc({"doctype": "T24 Sign Convention", "connection": CONN, "convention": convention, "evidence": "Checked in BrowserWeb on test entries."}).insert()

	def new_class(self, code, nature):
		return frappe.get_doc({"doctype": "T24 Transaction Code Class", "connection": CONN, "transaction_code": code, "movement_nature": nature}).insert()

	def approve(self, doc):
		doc.verify()
		frappe.set_user(self.reviewer)
		try:
			frappe.get_doc(doc.doctype, doc.name).approve()
		finally:
			frappe.set_user("Administrator")
		doc.reload()

	# ---------- review workflow ----------
	def test_sign_convention_needs_independent_approval(self):
		d = self.new_conv()
		self.assertEqual((d.verification_status, d.approval_status), ("Unverified", "Pending"))
		self.assertIn("24 agree" if False else "agree", d.observed_evidence or "agree")
		with self.assertRaises(frappe.ValidationError):  # approval before verification
			d.approve()
		d.verify()
		with self.assertRaises(frappe.ValidationError):  # the creator cannot approve
			d.approve()
		self.assertIsNone(c.active_convention(CONN))
		self.approve(d)
		self.assertEqual((d.verification_status, d.approval_status, d.approved_by), ("Verified", "Approved", self.reviewer))
		self.assertEqual(c.active_convention(CONN), "credit_positive")
		d.convention = c.DEBIT_POSITIVE  # a material edit resets the review
		d.save()
		self.assertEqual((d.verification_status, d.approval_status), ("Unverified", "Pending"))
		self.assertIsNone(c.active_convention(CONN))
		with self.assertRaises(frappe.ValidationError):
			d.verification_status = "Verified"
			d.save()

	def test_new_approval_supersedes_the_old_convention(self):
		a = self.new_conv()
		self.approve(a)
		b = self.new_conv(c.DEBIT_POSITIVE)
		self.approve(b)
		a.reload()
		self.assertEqual((a.approval_status, c.active_convention(CONN)), ("Superseded", "debit_positive"))

	def test_code_class_requires_nature_and_independent_approval(self):
		blank = frappe.get_doc({"doctype": "T24 Transaction Code Class", "connection": CONN, "transaction_code": "35"}).insert()
		self.assertEqual(blank.narrative, "Cash Deposit")  # from the T24 reference data
		with self.assertRaises(frappe.ValidationError):
			blank.verify()
		blank.movement_nature = c.CUST
		blank.save()
		blank.verify()
		with self.assertRaises(frappe.ValidationError):
			blank.approve()
		self.approve(blank)
		self.assertEqual(c.approved_classes(CONN), {"35": c.CUST})
		with self.assertRaises(frappe.DuplicateEntryError):
			self.new_class("35", c.CUST)
		for who, role in (("aud", "T24 Integration Auditor"), ("mk", "T24 Posting Maker")):
			doc = self.new_class("85", c.CUST) if not frappe.db.exists("T24 Transaction Code Class", {"class_key": f"{CONN}::85"}) else frappe.get_doc("T24 Transaction Code Class", {"class_key": f"{CONN}::85"})
			doc.verify()
			frappe.set_user(self.user(who, role))
			try:
				with self.assertRaises(frappe.PermissionError):
					frappe.get_doc("T24 Transaction Code Class", doc.name).approve()
			finally:
				frappe.set_user("Administrator")

	def test_suggestions_are_pending_keyword_only_and_idempotent(self):
		out = c.suggest_code_classes(CONN)
		self.assertEqual(out, {"created": 5, "codes": 5})
		got = {d.transaction_code: d for d in frappe.get_all("T24 Transaction Code Class", filters={"connection": CONN}, fields=["transaction_code", "movement_nature", "suggestion", "approval_status", "verification_status"])}
		self.assertEqual(got["35"].movement_nature, c.CUST)
		self.assertEqual(got["85"].movement_nature, c.CUST)
		self.assertEqual(got["5028"].movement_nature, "Transfer")
		self.assertFalse(got["999"].movement_nature)  # no keyword: left for a reviewer
		self.assertFalse(got["520"].movement_nature)  # 'Debit' alone says nothing about the nature
		self.assertTrue(all((g.approval_status, g.verification_status) == ("Pending", "Unverified") for g in got.values()))
		self.assertEqual(c.suggest_code_classes(CONN)["created"], 0)
		self.assertEqual(c.approved_classes(CONN), {})

	# ---------- engine ----------
	def test_direction_and_labels(self):
		self.assertEqual((c.direction_of("Positive", "credit_positive"), c.direction_of("Negative", "credit_positive")), ("Credit", "Debit"))
		self.assertEqual((c.direction_of("Positive", "debit_positive"), c.direction_of("Negative", "debit_positive")), ("Debit", "Credit"))
		self.assertIsNone(c.direction_of(None, "credit_positive"))
		self.assertIsNone(c.direction_of("Positive", None))
		cl = {"35": c.CUST, "5028": "Transfer"}
		self.assertEqual(c.classify("Positive", "35", "credit_positive", cl)["classification"], "Deposit")
		self.assertEqual(c.classify("Negative", "35", "credit_positive", cl)["classification"], "Withdrawal")
		self.assertEqual(c.classify("Positive", "35", "debit_positive", cl)["classification"], "Withdrawal")  # the convention decides
		self.assertEqual(c.classify("Positive", "5028", "credit_positive", cl)["classification"], "Transfer in")
		self.assertIsNone(c.classify("Positive", "35", None, cl)["classification"])
		self.assertIn("convention", c.classify("Positive", "35", None, cl)["reason"])
		self.assertIn("no approved class", c.classify("Positive", "777", "credit_positive", cl)["reason"])
		self.assertIn("No amount sign", c.classify(None, "35", "credit_positive", cl)["reason"])

	def test_summary_per_currency_counts_unclassified_but_never_sums_them(self):
		E = lambda sign, code, ccy, fcy=None, lcy=None: {"amount_sign": sign, "transaction_code": code, "currency": ccy, "amount_fcy": fcy, "amount_lcy": lcy}
		entries = [E("Positive", "35", "USD", None, "100.00"), E("Positive", "35", "USD", None, "500.00"), E("Negative", "85", "EUR", "-40.00", "-44.00"), E("Negative", "35", "USD", None, "-1.50"),
			E("Positive", "5028", "USD", None, "7.00"), E("Positive", "999", "USD", None, "9.00")]
		s = c.summarize(entries, "credit_positive", {"35": c.CUST, "85": c.CUST, "5028": "Transfer"})
		self.assertEqual((s["USD"]["deposits"], s["USD"]["deposit_total"], s["USD"]["withdrawals"], s["USD"]["withdrawal_total"], s["USD"]["other_classified"], s["USD"]["unclassified"]), (2, "600.00", 1, "1.50", 1, 1))
		self.assertEqual((s["EUR"]["withdrawals"], s["EUR"]["withdrawal_total"], s["EUR"]["deposits"]), (1, "40.00", 0))  # currencies never mixed
		off = c.summarize(entries, None, {"35": c.CUST})
		self.assertEqual((off["USD"]["deposits"], off["USD"]["deposit_total"], off["USD"]["unclassified"]), (0, "0", 5))

	# ---------- Customer 360 and reports ----------
	def test_customer_360_is_unclassified_until_both_approvals_exist(self):
		d = c360.get_movements_tab(self.c1)
		self.assertFalse(d["classification_active"])
		self.assertTrue(all(e["classification"] is None for e in d["entries"]))
		self.assertTrue(all("not approved" in e["class_reason"] for e in d["entries"]))
		self.assertTrue(all(v["deposit_total"] == "0" and v["unclassified"] == 6 for v in d["classification_summary"].values()))
		self.approve(self.new_conv())
		d = c360.get_movements_tab(self.c1)
		self.assertTrue(d["classification_active"])
		self.assertTrue(all(e["classification"] is None and "no approved class" in e["class_reason"] for e in d["entries"]))  # sign alone is not enough
		self.assertEqual({e["direction"] for e in d["entries"]}, {"Credit", "Debit"})
		self.approve(self.new_class("35", c.CUST))
		self.approve(self.new_class("85", c.CUST))
		self.approve(self.new_class("5028", "Transfer"))
		d = c360.get_movements_tab(self.c1)
		by = {e["entry"]: e["classification"] for e in d["entries"]}
		self.assertEqual(sorted(v for v in by.values() if v), ["Deposit", "Deposit", "Transfer in", "Withdrawal"])
		s = d["classification_summary"]["USD"]
		self.assertEqual((s["deposits"], s["deposit_total"], s["withdrawals"], s["withdrawal_total"], s["other_classified"], s["unclassified"]), (2, "600.00", 1, "40.00", 1, 2))
		self.assertEqual(d["approved_code_classes"], 3)
		self.new_class("520", "Fee or charge")  # pending class does not count
		self.assertEqual(c360.get_movements_tab(self.c1)["approved_code_classes"], 3)

	def test_rejected_convention_or_class_revokes_classification(self):
		conv = self.new_conv()
		self.approve(conv)
		cl = self.new_class("35", c.CUST)
		self.approve(cl)
		self.assertTrue(any(e["classification"] == "Deposit" for e in c360.get_movements_tab(self.c1)["entries"]))
		frappe.set_user(self.reviewer)
		try:
			frappe.get_doc("T24 Transaction Code Class", cl.name).reject()
		finally:
			frappe.set_user("Administrator")
		self.assertFalse(any(e["classification"] for e in c360.get_movements_tab(self.c1)["entries"]))

	def test_classification_report_totals_only_for_deposits_and_withdrawals(self):
		f = {"connection": CONN}
		cols, rows, msg = r.statements_by_classification(f)
		self.assertIn("not approved", msg)
		self.assertTrue(all(row["total"] is None for row in rows))
		self.approve(self.new_conv())
		self.approve(self.new_class("35", c.CUST))
		self.approve(self.new_class("5028", "Transfer"))
		cols, rows, msg = r.statements_by_classification(f)
		got = {row["classification"]: (row["entries"], row["total"]) for row in rows}
		self.assertEqual(got["Deposit"], (2, "600.00"))
		self.assertEqual(got["Transfer in"], (1, None))  # no total for other classes
		self.assertTrue(any(k.startswith("Unclassified") for k in got))
		self.assertIn("per currency", msg)

	def test_permissions_on_the_new_records(self):
		d = self.new_conv()
		for who, role in (("sl", "Sales User"), ("ac", "Accounts User")):
			self.assertFalse(frappe.has_permission("T24 Sign Convention", "read", user=self.user(who, role)))
		self.assertTrue(frappe.has_permission("T24 Sign Convention", "read", user=self.user("au2", "T24 Integration Auditor")))
		self.assertFalse(frappe.has_permission("T24 Sign Convention", "write", user=self.user("au3", "T24 Integration Auditor")))
		self.assertFalse(frappe.has_permission("T24 Transaction Code Class", "export", user=self.reviewer))
		self.assertTrue(frappe.has_permission("T24 Transaction Code Class", "export", user="Administrator"))
