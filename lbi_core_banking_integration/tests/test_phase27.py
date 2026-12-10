"""Phase 2.7 tests: central accounting engine + general Journal Entry integration.
Everything runs on isolated fixtures inside a transaction that is ROLLED BACK after each test, using the real native
ERPNext Journal Entry / GL / Asset flow. The T24 HTTP layer is patched to fail, so no T24 call is possible.
Synthetic results, not live T24 verification. Browser rendering is not covered."""
import inspect
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration import accounting_engine as eng
from lbi_core_banking_integration import asset_integration as ai
from lbi_core_banking_integration.tests.test_phase22 import REVIEWER, ensure_reviewer

C, CC = "T24 Model Bank Test", "Main - TMB"
EXP1, EXP2 = "Administrative Expenses - TMB", "Office Maintenance Expenses - TMB"
BANK, EQ = "Bank Account - TMB", "Capital Stock - TMB"


class TestPhase27(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.available = all(frappe.db.exists("Account", a) for a in (EXP1, EXP2, BANK, EQ)) and bool(frappe.db.exists("Company", C)) \
			and bool(frappe.db.exists("T24 Category", {"category_code": "64500"})) and bool(frappe.db.exists("T24 Account", {"t24_record_id": "USD162050001"}))

	def setUp(self):
		if not self.available:
			self.skipTest("T24 Model Bank Test fixtures are not available")
		frappe.set_user("Administrator")
		frappe.db.savepoint("p27")
		self.http = mock.patch("lbi_core_banking_integration.t24.client.T24Client._request", side_effect=AssertionError("T24 must not be called"))
		self.http.start()
		self.cat = frappe.db.get_value("T24 Category", {"category_code": "64500"})
		self.t24a = frappe.db.get_value("T24 Account", {"t24_record_id": "USD162050001"})
		self.t24b = frappe.db.get_value("T24 Account", {"t24_record_id": "USD1620500010001"})

	def tearDown(self):
		self.http.stop()
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="p27")

	# ---------- fixtures ----------
	def mk_map(self, account, direction, tx, internal=None, **kw):
		d = {"doctype": "T24 Account Mapping", "erpnext_company": C, "erpnext_account": account, "direction": direction,
			"transaction_code": tx, "notes": "p27"}
		if internal:
			d.update(t24_target_type="Internal Account", t24_account=internal, position_type="TR")
		else:
			d.update(t24_target_type="P&L Category", t24_category=self.cat, currency="USD", t24_company="GB0010001")
		d.update(kw)
		return frappe.get_doc(d).insert()

	def approve(self, *maps):
		frappe.db.set_value("T24 Category", self.cat, "classification", "Profit and Loss")
		ensure_reviewer()
		for m in maps:
			frappe.get_doc("T24 Account Mapping", m.name).verify()
			frappe.set_user(REVIEWER)
			try:
				frappe.get_doc("T24 Account Mapping", m.name).approve()
			finally:
				frappe.set_user("Administrator")

	def je(self, rows, submit=True, date="2026-02-15", **kw):
		accounts = [dict({"account": a, "cost_center": CC if a.startswith(("Administrative", "Office")) else None,
			("debit_in_account_currency" if d else "credit_in_account_currency"): amt}, **extra) for a, d, amt, extra in rows]
		doc = frappe.get_doc(dict({"doctype": "Journal Entry", "voucher_type": "Journal Entry", "company": C, "posting_date": date, "accounts": accounts}, **kw)).insert()
		if submit:
			doc.submit()
		return doc

	def simple(self, **kw):
		return self.je([(EXP1, True, 100, {}), (BANK, False, 100, {})], **kw)

	def ev(self, je):
		return frappe.get_doc("T24 Accounting Event", {"source_doctype": "Journal Entry", "source_name": je.name})

	def maps2(self):
		return self.mk_map(EXP1, "Debit", "116"), self.mk_map(BANK, "Credit", "166", internal=self.t24a)

	# ---------- tests ----------
	def test_submission_is_captured_as_one_accounting_event(self):
		je = self.simple()
		e = self.ev(je)
		self.assertEqual((e.event_key, e.company, e.t24_company, e.source_event_type, e.source_doc_status),
			(f"{C}|Journal Entry|{je.name}", C, "GB0010001", "Journal Entry", "Submitted"))
		self.assertEqual((e.total_debit, e.total_credit, e.difference, e.company_currency, e.cost_center), (100.0, 100.0, 0.0, "USD", CC))
		self.assertEqual(len(e.fingerprint), 64)
		self.assertIn(je.accounts[0].name, e.snapshot)
		self.assertEqual((e.integration_status, e.mapping_status, e.posting_state), ("Missing Mapping", "Missing", "Posting Disabled"))
		self.assertIn("Financial posting is disabled", e.posting_blockers)
		self.assertEqual(frappe.db.count("T24 Accounting Event", {"source_name": je.name}), 1)

	def test_draft_is_not_an_event_but_has_a_labelled_preview(self):
		self.maps2()
		d = self.simple(submit=False)
		self.assertFalse(frappe.db.exists("T24 Accounting Event", {"source_name": d.name}))
		with self.assertRaises(ValueError):
			eng.process_source("Journal Entry", d.name)
		n_b = frappe.db.count("T24 Posting Batch")
		p = eng.prepare_preview(d.name)
		self.assertTrue(p["draft"] and "PREVIEW ONLY" in p["label"])
		self.assertEqual((p["total_debit"], p["total_credit"]), (100.0, 100.0))
		self.assertEqual({l["transaction_code"] for l in p["lines"]}, {"116", "166"})
		self.assertEqual((frappe.db.count("T24 Posting Batch"), frappe.db.exists("T24 Accounting Event", {"source_name": d.name})), (n_b, None))

	def test_mapping_resolution_missing_pending_approved(self):
		self.assertEqual(self.ev(self.simple()).integration_status, "Missing Mapping")
		mdr, mcr = self.maps2()
		je = self.simple()
		e = self.ev(je)
		self.assertEqual((e.integration_status, e.mapping_status), ("Pending Mapping Approval", "Pending"))
		self.assertIn("PREVIEW ONLY", e.error_details)
		self.assertIn("classification is Unknown", e.error_details)
		b = frappe.get_doc("T24 Posting Batch", e.posting_batch)
		self.assertEqual((b.verification_status, b.balanced_status), ("Dry Run Failed", "Balanced"))
		self.assertEqual((b.debit_entries[0].source_row, b.credit_entries[0].source_row), (je.accounts[0].name, je.accounts[1].name))
		self.approve(mdr, mcr)
		eng.process_source("Journal Entry", je.name)
		e.reload()
		self.assertEqual((e.integration_status, e.mapping_status, e.validation_status), ("Dry Run Completed", "Complete", "Passed"))
		self.assertEqual(frappe.db.get_value("T24 Posting Batch", e.posting_batch, "verification_status"), "Dry Run Passed")

	def test_ambiguous_and_currency_validation(self):
		mdr, mcr = self.maps2()
		je = self.simple()
		frappe.db.set_value("T24 Account Mapping", mdr.name, "currency", "EUR")
		eng.process_source("Journal Entry", je.name)
		e = self.ev(je)
		self.assertEqual(e.integration_status, "Validation Failed")
		self.assertIn("currency EUR differs", e.error_details)
		frappe.db.set_value("T24 Account Mapping", mdr.name, "currency", "USD")
		dup = frappe.copy_doc(frappe.get_doc("T24 Account Mapping", mdr.name))
		dup.name = "T24MAP-AMBIG27"
		dup.db_insert()
		eng.process_source("Journal Entry", je.name)
		e.reload()
		self.assertEqual((e.integration_status, e.mapping_status), ("Validation Failed", "Ambiguous"))
		self.assertIn("ambiguous mapping", e.error_details)

	def test_multi_line_entry_keeps_every_row_and_flags_atomicity(self):
		maps = [self.mk_map(EXP1, "Debit", "116"), self.mk_map(EXP2, "Debit", "116"),
			self.mk_map(BANK, "Credit", "166", internal=self.t24a), self.mk_map(EQ, "Credit", "166", internal=self.t24b)]
		self.approve(*maps)
		je = self.je([(EXP1, True, 60, {}), (EXP2, True, 40, {}), (BANK, False, 70, {}), (EQ, False, 30, {})])
		e = self.ev(je)
		self.assertEqual(e.integration_status, "Dry Run Completed", e.error_details)
		b = frappe.get_doc("T24 Posting Batch", e.posting_batch)
		self.assertEqual((len(b.debit_entries), len(b.credit_entries), b.total_debit, b.total_credit), (2, 2, 100.0, 100.0))
		self.assertEqual({r.source_row for r in b.debit_entries + b.credit_entries}, {a.name for a in je.accounts})
		self.assertIn("atomic posting of 4 lines", e.posting_blockers)
		self.assertEqual(frappe.db.count("T24 Posting Batch", {"journal_entry": je.name}), 1)  # never split

	def test_unbalanced_source_is_rejected_by_the_engine(self):
		src = {"company": C, "source_event_type": "Journal Entry", "posting_date": "2026-02-15", "currency": "USD", "debit": 100.0,
			"credit": 90.0, "lines": [], "account_currencies": ["USD"], "multi_currency": False}
		self.assertTrue(any("not balanced" in m for m in eng.evaluate(src)["validation"]))

	def test_multi_currency_is_blocked_without_conversion(self):
		if not frappe.db.exists("Account", "T24 EUR Test - TMB"):
			frappe.get_doc({"doctype": "Account", "account_name": "T24 EUR Test", "company": C, "parent_account": "Bank Accounts - TMB",
				"account_type": "Bank", "account_currency": "EUR", "is_group": 0}).insert()
		je = self.je([("T24 EUR Test - TMB", True, 100, {"exchange_rate": 1.1}), (BANK, False, 110, {})], multi_currency=1)
		e = self.ev(je)
		self.assertTrue(e.multi_currency)
		self.assertEqual((e.integration_status, e.mapping_status, e.posting_batch), ("Validation Failed", "Not Evaluated", None))
		self.assertIn("Multi-currency", e.error_details)
		self.assertIn("EUR", e.account_currencies)
		self.assertEqual((e.total_debit, e.total_credit), (110.0, 110.0))  # company-currency values as ERPNext produced them
		self.assertIn('"exchange_rate": 1.1', e.snapshot)
		self.assertIn("Multi-currency posting semantics", e.posting_blockers)

	def test_company_isolation(self):
		before = frappe.db.count("T24 Accounting Event")
		doc = mock.Mock(company="Aljedar", doctype="Journal Entry", docstatus=1)
		doc.name = "X"
		eng.on_journal_entry_submit(doc)
		self.assertEqual(frappe.db.count("T24 Accounting Event"), before)
		self.assertEqual(eng.get_missed_events(company="Aljedar"), [])
		self.assertEqual(eng.get_accounting_dashboard(company="Aljedar")["eligible_journal_entries"], 0)
		self.assertEqual(eng.candidate_mappings("Aljedar", EXP1, "Debit", None), [])

	def test_fingerprint_detects_a_changed_source(self):
		self.maps2()
		je = self.simple()
		e = self.ev(je)
		fp = e.fingerprint
		frappe.db.set_value("Journal Entry Account", je.accounts[0].name, "debit_in_account_currency", 101)
		eng.process_source("Journal Entry", je.name)
		e.reload()
		self.assertEqual((e.integration_status, e.fingerprint), ("Validation Failed", fp))  # snapshot is never overwritten
		self.assertIn("changed after it was captured", e.error_details)

	def test_idempotent_reprocessing(self):
		self.maps2()
		je = self.simple()
		counts = lambda: (frappe.db.count("T24 Accounting Event"), frappe.db.count("T24 Posting Batch"))
		c = counts()
		for _ in range(3):
			eng.process_journal_entry_now(je.name)
		self.assertEqual(counts(), c)

	def test_depreciation_is_one_event_one_batch_in_either_hook_order(self):
		a = self._asset()
		jes = self._depreciate(a)
		self.assertEqual(len(jes), 1)
		je = frappe.get_doc("Journal Entry", jes[0])
		ce = frappe.get_doc("T24 Accounting Event", {"source_name": je.name})
		ae = frappe.get_doc("T24 Asset Event", {"journal_entry": je.name})
		self.assertEqual((ae.accounting_event, ae.posting_batch, ae.integration_status), (ce.name, ce.posting_batch, ce.integration_status))
		self.assertEqual(frappe.db.count("T24 Posting Batch", {"journal_entry": je.name}), 1)
		self.assertTrue(ce.posting_batch.startswith("T24PB-") and frappe.db.get_value("T24 Posting Batch", ce.posting_batch, "external_reference").startswith("ASSET-DEP-"))
		for order in ((eng.on_journal_entry_submit, ai.on_journal_entry_submit), (ai.on_journal_entry_submit, eng.on_journal_entry_submit)):
			frappe.db.delete("T24 Asset Event", {"journal_entry": je.name})
			frappe.db.delete("T24 Accounting Event", {"source_name": je.name})
			frappe.db.delete("T24 Posting Batch", {"journal_entry": je.name})
			for hook in order:
				hook(je)
			self.assertEqual((frappe.db.count("T24 Accounting Event", {"source_name": je.name}), frappe.db.count("T24 Asset Event", {"journal_entry": je.name}),
				frappe.db.count("T24 Posting Batch", {"journal_entry": je.name})), (1, 1, 1))
			self.assertEqual(frappe.db.get_value("T24 Accounting Event", {"source_name": je.name}, "total_debit"), 100.0)  # amount counted once

	def test_missed_event_detection_and_idempotent_recovery(self):
		with mock.patch.object(eng, "process_source", side_effect=RuntimeError("boom")):
			failed = self.simple()
		e = self.ev(failed)
		self.assertTrue(e.processing_error)
		self.assertEqual(e.integration_status, "Validation Failed")
		lost = self.simple(date="2026-02-16")
		frappe.db.delete("T24 Accounting Event", {"source_name": lost.name})
		missed = {m["name"]: m["reason"] for m in eng.get_missed_events(company=C, from_date="2026-01-01", to_date="2026-12-31")}
		self.assertEqual(missed[failed.name], "Integration failed")
		self.assertEqual(missed[lost.name], "No integration event")
		out = eng.recover_missed_events(company=C, from_date="2026-01-01", to_date="2026-12-31")
		self.assertEqual(set(out["processed"]), {failed.name, lost.name})
		self.assertEqual(out["failed"], [])
		self.assertFalse(self.ev(failed).processing_error)
		self.assertEqual(eng.get_missed_events(company=C, from_date="2026-01-01", to_date="2026-12-31"), [])
		self.assertEqual(eng.recover_missed_events(company=C, from_date="2026-01-01", to_date="2026-12-31")["processed"], [])  # idempotent
		self.assertEqual(frappe.db.count("T24 Accounting Event", {"source_name": ["in", [failed.name, lost.name]]}), 2)

	def test_cancellation_and_amendment(self):
		mdr, mcr = self.maps2()
		self.approve(mdr, mcr)
		je = self.simple()
		e = self.ev(je)
		self.assertEqual(e.integration_status, "Dry Run Completed")
		batch = e.posting_batch
		je.cancel()
		e.reload()
		self.assertEqual((e.integration_status, e.cancellation_status, e.source_doc_status), ("Source Cancelled", "Cancelled", "Cancelled"))
		self.assertEqual(frappe.db.get_value("T24 Posting Batch", batch, "verification_status"), "Dry Run Failed")
		bdoc = frappe.get_doc("T24 Posting Batch", batch)
		bdoc.run_dry_run()  # the invalidated batch can never pass again
		self.assertEqual(bdoc.verification_status, "Dry Run Failed")
		self.assertIn("cancelled", bdoc.error_message)
		am = frappe.copy_doc(je)
		am.amended_from, am.docstatus = je.name, 0
		am.insert()
		am.submit()
		self.assertNotEqual(am.name, je.name)
		e2 = self.ev(am)
		self.assertEqual((e2.amended_from_event, e2.cancellation_status), (e.name, "Active"))
		self.assertEqual(e2.integration_status, "Dry Run Completed")
		self.assertNotEqual(e2.posting_batch, batch)  # a distinct batch; the cancelled one stays as audit trail
		self.assertEqual(frappe.db.count("T24 Accounting Event", {"source_name": ["in", [je.name, am.name]]}), 2)

	def test_dashboard_numbers_from_records(self):
		b = eng.get_accounting_dashboard(company=C, from_date="2026-01-01", to_date="2026-12-31")
		self.maps2()
		j1, j2 = self.simple(), self.simple(date="2026-02-16")
		frappe.db.delete("T24 Accounting Event", {"source_name": j2.name})
		a = eng.get_accounting_dashboard(company=C, from_date="2026-01-01", to_date="2026-12-31")
		self.assertEqual(a["eligible_journal_entries"], b["eligible_journal_entries"] + 2)
		self.assertEqual(a["captured_events"], b["captured_events"] + 1)
		self.assertEqual(a["missing_events"], b["missing_events"] + 1)
		self.assertEqual(a["pending_mapping_entries"], b["pending_mapping_entries"] + 1)
		self.assertEqual(a["total_debit_by_currency"].get("USD", 0), b["total_debit_by_currency"].get("USD", 0) + 100)
		self.assertEqual((a["ready_for_review"], a["posting_disabled_events"]), (0, 0))
		self.assertEqual(eng.get_accounting_dashboard(company=C, from_date="2026-01-01", to_date="2026-12-31", status="Pending Mapping Approval")["captured_events"], 1)
		self.assertEqual(eng.get_accounting_dashboard(company=C, from_date="2026-01-01", to_date="2026-12-31", voucher_type="Bank Entry")["eligible_journal_entries"], 0)
		je3 = self.simple(date="2026-02-17")
		je3.cancel()
		self.assertEqual(eng.get_accounting_dashboard(company=C, from_date="2026-01-01", to_date="2026-12-31")["cancelled_events"], b["cancelled_events"] + 1)

	def test_permissions_enforced_on_the_server(self):
		for email, role in (("t24_p27_sales@example.com", "Sales User"), ("t24_p27_acc@example.com", "Accounts User")):
			if not frappe.db.exists("User", email):
				frappe.get_doc({"doctype": "User", "email": email, "first_name": "T", "send_welcome_email": 0, "roles": [{"role": role}]}).insert(ignore_permissions=True)
		je = self.simple()
		ev = self.ev(je).name
		frappe.set_user("t24_p27_sales@example.com")
		for fn, a in ((eng.get_accounting_dashboard, ()), (eng.get_missed_events, ()), (eng.get_journal_entry_t24_info, (je.name,))):
			with self.assertRaises(frappe.PermissionError):
				fn(*a)
		frappe.set_user("t24_p27_acc@example.com")
		self.assertTrue(eng.get_accounting_dashboard(company=C))
		self.assertTrue(eng.get_journal_entry_t24_info(je.name)["event"])
		for fn, a in ((eng.recover_missed_events, ()), (eng.reprocess_event, (ev,)), (eng.prepare_preview, (je.name,)), (eng.process_journal_entry_now, (je.name,))):
			with self.assertRaises(frappe.PermissionError):
				fn(*a)

	def test_posting_disabled_and_no_t24_write_capability(self):
		e = self.ev(self.simple())
		for st in ("Posted", "Reconciled"):
			e.integration_status = st
			with self.assertRaises(frappe.ValidationError):
				e.save(ignore_permissions=True)
			e.reload()
		self.assertEqual(e.posting_state, "Posting Disabled")
		for mod in (eng, ai):
			src = inspect.getsource(mod)
			for forbidden in ("T24Client", "ofs_soap", "ENQUIRY", "enquiry(", "INPUT", "AUTHORISE", "requests."):
				self.assertNotIn(forbidden, src)
		with self.assertRaises(NotImplementedError):
			eng.process_source("Purchase Invoice", "X")  # no adapter yet: other sources are out of scope

	def test_asset_readiness_distinguishes_cost_mapping(self):
		info = ai.get_category_t24_info("Furniture and Equipment", C)[0]
		self.assertEqual(info["cost_readiness"], "Missing")
		self.assertNotEqual(info["full_readiness"], "Ready")
		self.assertNotEqual(info["depreciation_readiness"], "Ready")  # live mappings are still pending
		d = ai.get_asset_dashboard(company=C)
		self.assertEqual(d["assets_fully_ready"], 0)
		self.assertEqual(d["assets_cost_mapping_ready"], 0)
		self.approve(frappe.get_doc("T24 Account Mapping", "T24MAP-01014"), frappe.get_doc("T24 Account Mapping", "T24MAP-01015"))
		info = ai.get_category_t24_info("Furniture and Equipment", C)[0]
		self.assertEqual((info["depreciation_readiness"], info["cost_readiness"]), ("Ready", "Missing"))
		self.assertNotEqual(info["full_readiness"], "Ready")  # approved depreciation mappings alone are not full readiness
		self.assertEqual(ai.get_asset_dashboard(company=C)["assets_fully_ready"], 0)

	# ---------- native asset helpers ----------
	def _asset(self):
		a = frappe.get_doc({"doctype": "Asset", "asset_name": "T24 FIXTURE 27", "item_code": "T24-TEST-FURNITURE", "asset_category": "Furniture and Equipment",
			"company": C, "location": "T24 Test Location", "purchase_date": "2026-01-01", "available_for_use_date": "2026-01-01", "net_purchase_amount": 6000,
			"gross_purchase_amount": 6000, "calculate_depreciation": 1, "finance_books": [{"depreciation_method": "Straight Line",
			"total_number_of_depreciations": 60, "frequency_of_depreciation": 1, "expected_value_after_useful_life": 0, "depreciation_start_date": "2026-01-31"}]}).insert()
		a.submit()
		return a

	def _depreciate(self, asset):
		from erpnext.assets.doctype.asset.depreciation import make_depreciation_entry
		before = set(frappe.get_all("Journal Entry", filters={"company": C}, pluck="name"))
		for ads in frappe.get_all("Asset Depreciation Schedule", filters={"asset": asset.name, "docstatus": 1}, pluck="name"):
			make_depreciation_entry(ads, "2026-01-31")
		return sorted(set(frappe.get_all("Journal Entry", filters={"company": C}, pluck="name")) - before)
