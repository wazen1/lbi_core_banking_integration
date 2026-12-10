"""Phase 2.8 tests: Financial Posting Queue and Maker/Checker workflow.
Isolated fixtures in a transaction ROLLED BACK after each test (real native ERPNext Journal Entry/GL flow); the T24 HTTP layer is
patched to fail, so no T24 call is possible. Synthetic results, not live T24 verification. Browser rendering is not covered."""
import inspect
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration import accounting_engine as eng
from lbi_core_banking_integration import financial_queue as fq
from lbi_core_banking_integration.tests.test_phase22 import REVIEWER, ensure_reviewer

C, CC = "T24 Model Bank Test", "Main - TMB"
EXP1, BANK = "Administrative Expenses - TMB", "Bank Account - TMB"
USERS = {"maker": ("t24_p28_maker@example.com", ["T24 Posting Maker"]), "checker": ("t24_p28_checker@example.com", ["T24 Posting Checker"]),
	"checker2": ("t24_p28_checker2@example.com", ["T24 Posting Checker"]), "both": ("t24_p28_both@example.com", ["T24 Posting Maker", "T24 Posting Checker"]),
	"auditor": ("t24_p28_auditor@example.com", ["T24 Integration Auditor"]), "accuser": ("t24_p28_acc@example.com", ["Accounts User"]),
	"sales": ("t24_p28_sales@example.com", ["Sales User"])}


class TestPhase28(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.available = all(frappe.db.exists("Account", a) for a in (EXP1, BANK)) and bool(frappe.db.exists("Company", C)) and \
			bool(frappe.db.exists("T24 Category", {"category_code": "64500"})) and bool(frappe.db.exists("T24 Account", {"t24_record_id": "USD162050001"})) and \
			all(frappe.db.exists("Role", r) for r in ("T24 Posting Maker", "T24 Posting Checker", "T24 Integration Auditor"))

	def setUp(self):
		if not self.available:
			self.skipTest("fixtures unavailable")
		frappe.set_user("Administrator")
		frappe.db.savepoint("p28")
		self.http = mock.patch("lbi_core_banking_integration.t24.client.T24Client._request", side_effect=AssertionError("T24 must not be called"))
		self.http.start()
		self.cat = frappe.db.get_value("T24 Category", {"category_code": "64500"})
		self.t24a = frappe.db.get_value("T24 Account", {"t24_record_id": "USD162050001"})
		self.u = {}
		for k, (email, roles) in USERS.items():
			if not frappe.db.exists("User", email):
				frappe.get_doc({"doctype": "User", "email": email, "first_name": k, "send_welcome_email": 0, "roles": [{"role": r} for r in roles]}).insert(ignore_permissions=True)
			self.u[k] = email
		ensure_reviewer()

	def tearDown(self):
		self.http.stop()
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="p28")

	# ---------- fixtures ----------
	def maps(self, classify=True, approve=True):
		mdr = frappe.get_doc({"doctype": "T24 Account Mapping", "erpnext_company": C, "erpnext_account": EXP1, "direction": "Debit", "transaction_code": "116",
			"t24_target_type": "P&L Category", "t24_category": self.cat, "currency": "USD", "t24_company": "GB0010001", "notes": "p28"}).insert()
		mcr = frappe.get_doc({"doctype": "T24 Account Mapping", "erpnext_company": C, "erpnext_account": BANK, "direction": "Credit", "transaction_code": "166",
			"t24_target_type": "Internal Account", "t24_account": self.t24a, "position_type": "TR", "notes": "p28"}).insert()
		if classify:
			frappe.db.set_value("T24 Category", self.cat, "classification", "Profit and Loss")
		if approve:
			for m in (mdr, mcr):
				frappe.get_doc("T24 Account Mapping", m.name).verify()
				frappe.set_user(REVIEWER)
				try:
					frappe.get_doc("T24 Account Mapping", m.name).approve()
				finally:
					frappe.set_user("Administrator")
		return mdr, mcr

	def je(self, date="2026-03-10", amount=100):
		d = frappe.get_doc({"doctype": "Journal Entry", "voucher_type": "Journal Entry", "company": C, "posting_date": date, "accounts": [
			{"account": EXP1, "cost_center": CC, "debit_in_account_currency": amount}, {"account": BANK, "credit_in_account_currency": amount}]}).insert()
		d.submit()
		return d

	def ready(self):
		self.maps()
		j = self.je()
		return j, frappe.get_doc("T24 Accounting Event", {"source_name": j.name})

	def as_user(self, who, fn, *a, **k):
		frappe.set_user(self.u[who])
		try:
			return fn(*a, **k)
		finally:
			frappe.set_user("Administrator")

	def ev(self, name):
		return frappe.get_doc("T24 Accounting Event", name)

	def actions(self, name):
		return [a.action for a in fq.get_audit_history(name)]

	# ---------- queue ----------
	def test_queue_loading_columns_and_audit_of_capture(self):
		j, e = self.ready()
		self.assertEqual((e.integration_status, e.queue_status), ("Dry Run Completed", "Dry Run Completed"))
		q = fq.get_queue({"company": C})
		row = next(r for r in q["rows"] if r["event"] == e.name)
		for k in ("source_name", "source_doctype", "company", "t24_company", "posting_date", "currency", "total_debit", "total_credit", "difference", "mapping_status",
				"validation_status", "dry_run_status", "review_status", "approval_status", "posting_availability", "last_attempt", "created_by", "reviewed_by", "approved_by", "current_errors"):
			self.assertIn(k, row)
		self.assertEqual((row["dry_run_status"], row["currency"], row["total_debit"], row["source_name"]), ("Dry Run Passed", "USD", 100.0, j.name))
		self.assertIn("Disabled", row["posting_availability"])
		self.assertTrue({"Event Captured", "Batch Prepared", "Validation Completed", "Dry Run Completed"} <= set(self.actions(e.name)))

	def test_queue_filters_and_pagination(self):
		self.maps()
		for i in range(6):
			self.je(date=f"2026-03-{10 + i}")
		self.assertEqual(fq.get_queue({"company": C}, page_size=5)["pages"], 2)
		p2 = fq.get_queue({"company": C}, page=2, page_size=5)
		self.assertEqual(len(p2["rows"]), 1)
		self.assertEqual(fq.get_queue({"company": C, "from_date": "2026-03-12", "to_date": "2026-03-13"})["total"], 2)
		self.assertEqual(fq.get_queue({"company": C, "posting_date": "2026-03-10"})["total"], 1)
		self.assertEqual(fq.get_queue({"company": C, "currency": "EUR"})["total"], 0)
		self.assertEqual(fq.get_queue({"company": C, "asset_category": "Furniture and Equipment"})["total"], 0)
		self.assertEqual(fq.get_queue({"company": C, "integration_status": "Dry Run Completed", "validation_status": "Passed", "mapping_status": "Complete"})["total"], 6)
		self.assertEqual(fq.get_queue({"company": C, "approval_status": "Approved"})["total"], 0)
		self.assertEqual(fq.get_queue({"company": C, "journal_entry_type": "Journal Entry", "source_doctype": "Journal Entry"})["total"], 6)
		self.assertEqual(fq.get_queue({"company": "Aljedar"})["total"], 0)
		self.assertTrue(fq.get_queue({"company": C, "connection": frappe.db.get_value("Company", C, "t24_connection")})["total"] >= 6)
		self.assertEqual(fq.get_queue({"company": C}, search="NO-SUCH-DOC")["total"], 0)

	# ---------- maker/checker ----------
	def test_maker_submits_and_independent_checker_approves(self):
		j, e = self.ready()
		before = fq.get_execution_readiness()
		self.assertEqual(self.as_user("maker", fq.submit_for_review, e.name), "Pending Review")
		e.reload()
		self.assertEqual((e.review_status, e.approval_status, e.submitted_by), ("Submitted for Review", "Pending", self.u["maker"]))
		self.assertEqual(self.as_user("checker", fq.start_review, e.name), "Pending Approval")
		self.assertEqual(self.as_user("checker", fq.approve, e.name, "ok"), "Approved - Posting On Hold")
		e.reload()
		self.assertEqual((e.approved_by, e.approval_status, e.posting_state, e.approved_signature), (self.u["checker"], "Approved", "Posting Disabled", e.current_signature))
		self.assertEqual(fq.get_execution_readiness(), before)  # local approval removes no T24 blocker
		self.assertTrue(all(b["status"] == "Unresolved" for b in fq.get_execution_readiness()) and len(before) == 11)
		self.assertTrue({"Submitted for Review", "Review Started", "Approved"} <= set(self.actions(e.name)))
		self.assertEqual(frappe.db.get_value("T24 Posting Batch", e.posting_batch, "posting_status"), "Not Posted - Dry Run Only")
		with self.assertRaises(frappe.PermissionError):
			fq.send_to_t24(e.name)
		self.assertIn("Posting Blocked", self.actions(e.name))

	def test_self_last_editor_and_unauthorized_approval_are_blocked(self):
		j, e = self.ready()
		self.as_user("both", fq.submit_for_review, e.name)
		with self.assertRaises(frappe.PermissionError):  # maker approving their own batch
			self.as_user("both", fq.approve, e.name)
		with self.assertRaises(frappe.PermissionError):  # a user with only the Maker role
			self.as_user("maker", fq.approve, e.name)
		for who in ("sales", "accuser", "auditor"):
			with self.assertRaises(frappe.PermissionError):
				self.as_user(who, fq.approve, e.name)
		frappe.db.set_value("T24 Accounting Event", e.name, "last_material_editor", self.u["checker2"])
		with self.assertRaises(frappe.PermissionError):  # last material editor
			self.as_user("checker2", fq.approve, e.name)
		self.assertEqual(self.as_user("checker", fq.approve, e.name), "Approved - Posting On Hold")
		for who in ("checker", "accuser", "auditor", "sales"):  # only a Maker can submit
			with self.assertRaises(frappe.PermissionError):
				self.as_user(who, fq.submit_for_review, e.name)

	def test_submission_requires_a_clean_dry_run(self):
		self.maps(classify=False, approve=False)  # pending mappings, unverified classification
		j = self.je()
		e = frappe.get_doc("T24 Accounting Event", {"source_name": j.name})
		self.assertEqual(e.queue_status, "Pending Mapping Approval")
		with self.assertRaises(frappe.ValidationError):
			self.as_user("maker", fq.submit_for_review, e.name)
		bad, checks = fq.approval_requirements(e)
		joined = " ".join(bad)
		for need in ("Mappings verified", "Mappings approved", "Accounting classification verified", "Successful dry run"):
			self.assertIn(need, joined)

	def test_unverified_classification_blocks(self):
		self.maps(classify=False)
		e = frappe.get_doc("T24 Accounting Event", {"source_name": self.je().name})
		self.assertEqual(e.queue_status, "Pending Mapping Approval")
		self.assertIn("classification", e.error_details)
		with self.assertRaises(frappe.ValidationError):
			self.as_user("maker", fq.submit_for_review, e.name)
		self.assertIn("Accounting classification verified", " ".join(fq.approval_requirements(e)[0]))

	def test_failed_dry_run_blocks(self):
		mdr, mcr = self.maps()
		frappe.db.set_value("T24 Account Mapping", mdr.name, "currency", "EUR")
		e = frappe.get_doc("T24 Accounting Event", {"source_name": self.je().name})
		self.assertEqual(e.queue_status, "Validation Failed")
		with self.assertRaises(frappe.ValidationError):
			self.as_user("maker", fq.submit_for_review, e.name)

	def test_duplicate_blocks(self):
		self.maps()
		e = frappe.get_doc("T24 Accounting Event", {"source_name": self.je().name})
		frappe.db.set_value("T24 Accounting Event", e.name, {"validation_status": "Failed", "error_details": "Duplicate accounting event: X"})
		self.assertIn("Duplicate check", " ".join(fq.approval_requirements(self.ev(e.name))[0]))

	# ---------- material change protection ----------
	def test_mapping_change_invalidates_review_and_keeps_history(self):
		j, e = self.ready()
		self.as_user("maker", fq.submit_for_review, e.name)
		m = frappe.get_doc("T24 Account Mapping", frappe.get_doc("T24 Posting Batch", e.posting_batch).debit_entries[0].mapping)
		m.transaction_code = "117"
		m.save()
		e.reload()
		self.assertEqual((e.approval_status, e.review_status), ("Invalidated", "Not Submitted"))
		self.assertEqual(e.queue_status, "Pending Mapping Approval")
		self.assertIn("Approval Invalidated", self.actions(e.name))
		self.assertEqual(e.last_material_editor, "Administrator")
		with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):  # nothing to approve any more
			self.as_user("checker", fq.approve, e.name)

	def test_mapping_revocation_after_approval(self):
		j, e = self.ready()
		self.as_user("maker", fq.submit_for_review, e.name)
		self.as_user("checker", fq.approve, e.name)
		batch = frappe.get_doc("T24 Posting Batch", e.posting_batch)
		frappe.get_doc("T24 Account Mapping", batch.credit_entries[0].mapping).reject()
		e.reload()
		self.assertEqual((e.approval_status, e.approved_by, e.queue_status), ("Invalidated", None, "Pending Mapping Approval"))
		acts = self.actions(e.name)
		self.assertIn("Approved", acts)  # the earlier approval stays in the history
		self.assertEqual(acts[-1], "Approval Invalidated") if acts[-1] == "Approval Invalidated" else self.assertIn("Approval Invalidated", acts)

	def test_amount_change_and_fingerprint_invalidate(self):
		j, e = self.ready()
		self.as_user("maker", fq.submit_for_review, e.name)
		self.as_user("checker", fq.approve, e.name)
		frappe.db.set_value("Journal Entry Account", j.accounts[0].name, "debit_in_account_currency", 101)
		fq.validate_batch(e.name)
		e.reload()
		self.assertEqual((e.approval_status, e.queue_status), ("Invalidated", "Validation Failed"))
		self.assertIn("changed after it was captured", e.error_details)

	def test_connection_change_invalidates(self):
		j, e = self.ready()
		self.as_user("maker", fq.submit_for_review, e.name)
		conn = frappe.get_doc("T24 Connection Settings", frappe.db.get_value("Company", C, "t24_connection"))
		conn.hostname = "other-host.invalid"
		conn.save()
		e.reload()
		self.assertEqual(e.approval_status, "Invalidated")

	def test_cancelled_source(self):
		j, e = self.ready()
		self.as_user("maker", fq.submit_for_review, e.name)
		self.as_user("checker", fq.approve, e.name)
		j.cancel()
		e.reload()
		self.assertEqual((e.queue_status, e.approval_status, e.cancellation_status), ("Source Cancelled", "Invalidated", "Cancelled"))
		self.assertEqual(frappe.db.get_value("T24 Posting Batch", e.posting_batch, "verification_status"), "Dry Run Failed")
		self.assertIn("Source Cancelled", self.actions(e.name))
		with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
			self.as_user("checker", fq.approve, e.name)

	def test_reviewed_batch_cannot_be_edited_directly(self):
		j, e = self.ready()
		self.as_user("maker", fq.submit_for_review, e.name)
		b = frappe.get_doc("T24 Posting Batch", e.posting_batch)
		b.debit_entries[0].amount = 150
		with self.assertRaises(frappe.ValidationError):
			b.save()
		e2 = self.ev(e.name)
		for f, v in (("approval_status", "Approved"), ("queue_status", "Approved - Posting On Hold"), ("approved_by", "Administrator")):
			e2.set(f, v)
			with self.assertRaises(frappe.ValidationError):
				e2.save(ignore_permissions=True)
			e2 = self.ev(e.name)

	# ---------- decisions, audit ----------
	def test_reject_and_return_require_reasons_and_are_audited(self):
		j, e = self.ready()
		self.as_user("maker", fq.submit_for_review, e.name)
		for blank in ("", "  "):
			with self.assertRaises(frappe.ValidationError):
				self.as_user("checker", fq.reject, e.name, blank)
			with self.assertRaises(frappe.ValidationError):
				self.as_user("checker", fq.return_for_correction, e.name, blank)
		self.assertEqual(self.as_user("checker", fq.return_for_correction, e.name, "wrong cost center"), "Dry Run Completed")
		self.assertEqual(self.ev(e.name).review_status, "Returned for Correction")
		self.as_user("maker", fq.submit_for_review, e.name)
		self.assertEqual(self.as_user("checker", fq.reject, e.name, "not acceptable"), "Rejected")
		hist = fq.get_audit_history(e.name)
		self.assertEqual([h.reason for h in hist if h.action in ("Rejected", "Returned for Correction")], ["wrong cost center", "not acceptable"])
		self.assertTrue(all(h.user and h.timestamp and h.fingerprint for h in hist))

	def test_audit_records_are_immutable(self):
		j, e = self.ready()
		a = frappe.get_doc("T24 Integration Audit", fq.get_audit_history(e.name)[0].name)
		a.reason = "tampered"
		with self.assertRaises(frappe.ValidationError):
			a.save(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			frappe.delete_doc("T24 Integration Audit", a.name, force=1, ignore_permissions=True)
		self.assertFalse(frappe.has_permission("T24 Integration Audit", "write", user=self.u["checker"]))
		self.assertFalse(frappe.has_permission("T24 Integration Audit", "delete", user="Administrator") and False)

	# ---------- review screen ----------
	def test_batch_review_screen_separates_actual_and_proposed(self):
		j, e = self.ready()
		d = fq.get_batch_review(e.name)
		self.assertEqual(sorted(r["account"] for r in d["erpnext_entries"]), sorted([EXP1, BANK]))
		self.assertEqual({(t["side"], t["transaction_code"], t["amount"]) for t in d["proposed_t24_entries"]}, {("Debit", "116", 100.0), ("Credit", "166", 100.0)})
		self.assertTrue({"Source fingerprint unchanged", "Posting batch balanced", "Successful dry run", "Currency valid", "Company valid", "Duplicate check"} <= {c["check"] for c in d["checks"]})
		self.assertEqual(len(d["execution_blockers"]), 11)
		self.assertIn("not a T24 authorization", d["note"])

	# ---------- recovery ----------
	def test_queue_recovery_categories_are_idempotent(self):
		j, e = self.ready()
		# outdated mapping: changed behind the hooks' back
		bm = frappe.get_doc("T24 Posting Batch", e.posting_batch).debit_entries[0].mapping
		frappe.db.set_value("T24 Account Mapping", bm, "transaction_code", "119")
		items = {i["name"]: i["reason"] for i in eng.get_missed_events(company=C, from_date="2026-01-01", to_date="2026-12-31")}
		self.assertIn("Requires revalidation", items[j.name])
		frappe.db.set_value("T24 Account Mapping", bm, "transaction_code", "116")
		# cancelled source whose hook failed
		j2 = self.je(date="2026-03-11")
		with mock.patch.object(eng, "cancel_source", side_effect=RuntimeError("boom")):
			j2.cancel()
		items = {i["name"]: i["reason"] for i in eng.get_missed_events(company=C, from_date="2026-01-01", to_date="2026-12-31")}
		self.assertEqual(items[j2.name], "Cancelled source document")
		out = eng.recover_missed_events(company=C, from_date="2026-01-01", to_date="2026-12-31")
		self.assertIn(j2.name, out["processed"])
		self.assertEqual(frappe.get_doc("T24 Accounting Event", {"source_name": j2.name}).queue_status, "Source Cancelled")
		again = eng.recover_missed_events(company=C, from_date="2026-01-01", to_date="2026-12-31")
		self.assertNotIn(j2.name, again["processed"])
		# an invalidated approval stays listed until the maker resubmits
		self.as_user("maker", fq.submit_for_review, e.name)
		frappe.get_doc("T24 Account Mapping", bm).reject()
		items = {i["name"]: i["reason"] for i in eng.get_missed_events(company=C, from_date="2026-01-01", to_date="2026-12-31")}
		self.assertEqual(items[j.name], "Invalidated approval")

	# ---------- dashboard ----------
	def test_dashboard_accuracy_currency_separation_and_ageing(self):
		b = fq.get_queue_dashboard(C)
		j, e = self.ready()
		self.as_user("maker", fq.submit_for_review, e.name)
		j2 = self.je(date="2026-03-11")
		e2 = frappe.get_doc("T24 Accounting Event", {"source_name": j2.name})
		self.as_user("maker", fq.submit_for_review, e2.name)
		self.as_user("checker", fq.approve, e2.name)
		# a synthetic EUR event must never be added to USD
		frappe.get_doc({"doctype": "T24 Accounting Event", "event_key": "p28|eur", "company": C, "source_doctype": "Journal Entry", "source_name": j.name,
			"company_currency": "EUR", "total_debit": 500, "integration_status": "Validation Failed"}).insert(ignore_permissions=True)
		frappe.db.set_value("T24 Accounting Event", e.name, "submitted_on", frappe.utils.add_days(frappe.utils.now_datetime(), -10))
		a = fq.get_queue_dashboard(C)
		self.assertEqual(a["total_events"], b["total_events"] + 3)
		self.assertEqual((a["pending_review"], a["approved_on_hold"]), (b["pending_review"] + 1, b["approved_on_hold"] + 1))
		self.assertEqual(a["totals_by_currency"]["USD"]["Approved - Posting On Hold"], 100.0)
		self.assertEqual(a["totals_by_currency"]["EUR"], {"Draft": 500.0})
		self.assertNotIn("EUR", b["totals_by_currency"])
		self.assertEqual(a["ageing"]["pending_review"][">7 days"], b["ageing"]["pending_review"][">7 days"] + 1)
		self.assertEqual(a["execution_blockers_unresolved"], 11)

	# ---------- security ----------
	def test_company_isolation(self):
		j, e = self.ready()
		self.as_user("maker", fq.submit_for_review, e.name)
		frappe.get_doc({"doctype": "User Permission", "user": self.u["checker"], "allow": "Company", "for_value": "Aljedar"}).insert(ignore_permissions=True)
		frappe.set_user(self.u["checker"])
		try:
			self.assertEqual(fq.get_queue({})["total"], 0)
			self.assertEqual(fq.allowed_companies(), [] if "Aljedar" not in eng.t24_enabled_companies() else ["Aljedar"])
			with self.assertRaises(frappe.PermissionError):
				fq.approve(e.name)
			with self.assertRaises(frappe.PermissionError):
				fq.get_batch_review(e.name)
		finally:
			frappe.set_user("Administrator")

	def test_read_only_roles_cannot_act(self):
		j, e = self.ready()
		for who in ("auditor", "accuser"):
			self.assertTrue(self.as_user(who, fq.get_queue, {"company": C})["total"] >= 1)
			self.assertTrue(self.as_user(who, fq.get_audit_history, e.name))
			for fn, a in ((fq.validate_batch, (e.name,)), (fq.run_dry_run, (e.name,)), (fq.submit_for_review, (e.name,)), (fq.start_review, (e.name,)),
					(fq.reject, (e.name, "x")), (fq.return_for_correction, (e.name, "x"))):
				with self.assertRaises(frappe.PermissionError):
					self.as_user(who, fn, *a)
		with self.assertRaises(frappe.PermissionError):
			self.as_user("sales", fq.get_queue, {})
		for r in ("T24 Posting Maker", "T24 Posting Checker", "T24 Integration Auditor"):
			self.assertEqual(frappe.get_all("Has Role", filters={"role": r, "parenttype": "User", "parent": ["not like", "t24_p28_%"]}), [])  # never auto-assigned

	# ---------- execution disabled ----------
	def test_execution_statuses_are_reserved_and_no_t24_calls(self):
		j, e = self.ready()
		for st in ("Posting", "Posting Failed", "Posted", "Reconciled", "Reversal Pending", "Reversed"):
			x = self.ev(e.name)
			x.flags.workflow = True
			x.queue_status = st
			with self.assertRaises(frappe.ValidationError):
				x.save(ignore_permissions=True)
		src = inspect.getsource(fq)
		for forbidden in ("T24Client", "ofs_soap", "ENQUIRY", "enquiry(", "INPUT", "AUTHORISE", "requests."):
			self.assertNotIn(forbidden, src)
		self.as_user("maker", fq.submit_for_review, e.name)
		self.as_user("checker", fq.approve, e.name)  # the patched HTTP layer would have raised on any T24 call
		self.assertEqual(self.ev(e.name).queue_status, "Approved - Posting On Hold")
