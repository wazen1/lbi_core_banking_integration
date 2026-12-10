"""Phase 2.6 tests. They run the REAL native ERPNext asset + depreciation flow (Asset submit, native
make_depreciation_entry, Journal Entry hooks) on isolated fixtures inside a transaction that is ROLLED BACK after every test.
No T24 request is possible: the HTTP layer is patched to fail. Browser rendering is not covered."""
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration import asset_integration as ai
from lbi_core_banking_integration import coa_mapping  # noqa: F401
from lbi_core_banking_integration.tests.test_phase22 import REVIEWER, ensure_reviewer

C = "T24 Model Bank Test"
CAT = "Furniture and Equipment"
DEBIT_MAP, CREDIT_MAP = "T24MAP-01014", "T24MAP-01015"


class TestPhase26(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		ok = all(frappe.db.exists(*a) for a in (("Company", C), ("T24 Account Mapping", DEBIT_MAP), ("T24 Account Mapping", CREDIT_MAP),
			("Item", "T24-TEST-FURNITURE"), ("Location", "T24 Test Location"), ("Asset Category", CAT)))
		cls.available = ok

	def setUp(self):
		if not self.available:
			self.skipTest("T24 Model Bank Test fixtures are not available")
		frappe.set_user("Administrator")
		frappe.db.savepoint("p26")
		self.http = mock.patch("lbi_core_banking_integration.t24.client.T24Client._request", side_effect=AssertionError("T24 must not be called"))
		self.http.start()

	def tearDown(self):
		self.http.stop()
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="p26")

	# ---------- fixtures: native ERPNext objects ----------
	def asset(self, books=None, name="T24 FIXTURE"):
		books = books or [{"depreciation_method": "Straight Line", "total_number_of_depreciations": 60, "frequency_of_depreciation": 1,
			"expected_value_after_useful_life": 0, "depreciation_start_date": "2026-01-31"}]
		a = frappe.get_doc({"doctype": "Asset", "asset_name": name, "item_code": "T24-TEST-FURNITURE", "asset_category": CAT, "company": C,
			"location": "T24 Test Location", "purchase_date": "2026-01-01", "available_for_use_date": "2026-01-01", "net_purchase_amount": 6000,
			"gross_purchase_amount": 6000, "calculate_depreciation": 1, "finance_books": books}).insert()
		a.submit()
		return a

	def depreciate(self, asset, date="2026-01-31"):
		from erpnext.assets.doctype.asset.depreciation import make_depreciation_entry
		before = set(frappe.get_all("Journal Entry", filters={"company": C}, pluck="name"))
		for ads in frappe.get_all("Asset Depreciation Schedule", filters={"asset": asset.name, "docstatus": 1}, pluck="name"):
			make_depreciation_entry(ads, date)
		return sorted(set(frappe.get_all("Journal Entry", filters={"company": C}, pluck="name")) - before)

	def approve_both(self, classify=True):
		if classify:
			frappe.db.set_value("T24 Category", frappe.db.get_value("T24 Account Mapping", DEBIT_MAP, "t24_category"), "classification", "Profit and Loss")
		ensure_reviewer()
		for m in (DEBIT_MAP, CREDIT_MAP):
			frappe.get_doc("T24 Account Mapping", m).verify()
			frappe.set_user(REVIEWER)
			try:
				frappe.get_doc("T24 Account Mapping", m).approve()
			finally:
				frappe.set_user("Administrator")

	def event_for(self, je):
		return frappe.get_doc("T24 Asset Event", {"journal_entry": je})

	# ---------- tests ----------
	def test_native_depreciation_source_identification(self):
		jes = self.depreciate(self.asset())
		self.assertEqual(len(jes), 1)
		je = frappe.get_doc("Journal Entry", jes[0])
		self.assertEqual(je.voucher_type, "Depreciation Entry")
		src = ai.source_from_journal_entry(je)
		self.assertEqual((src["company"], src["amount"], src["currency"], src["debit"], src["credit"]), (C, 100.0, "USD", 100.0, 100.0))
		self.assertTrue(src["schedule_row"] and src["schedule_ref"])
		self.assertEqual(str(src["posting_date"]), "2026-01-31")
		self.assertEqual(src["asset"], frappe.get_all("Asset", filters={"asset_name": "T24 FIXTURE"}, pluck="name")[0])
		self.assertEqual({(l["direction"], l["account"]) for l in src["lines"]},
			{("Debit", "Depreciation - TMB"), ("Credit", "Accumulated Depreciation - TMB")})
		with self.assertRaises(ValueError):  # not a depreciation entry
			je.voucher_type = "Journal Entry"
			ai.source_from_journal_entry(je)

	def test_hook_converts_native_entry_to_preview_batch_with_pending_mappings(self):
		(je,) = self.depreciate(self.asset())
		ev = self.event_for(je)
		self.assertEqual(ev.integration_status, "Pending Mapping Approval")
		self.assertIn("PREVIEW ONLY", ev.validation_message)
		self.assertIn("classification is Unknown", ev.validation_message)
		self.assertIn("not Verified", ev.validation_message)
		b = frappe.get_doc("T24 Posting Batch", ev.posting_batch)
		self.assertEqual((b.total_debit, b.total_credit, b.difference, b.balanced_status), (100.0, 100.0, 0.0, "Balanced"))
		self.assertEqual((b.debit_entries[0].mapping, b.credit_entries[0].mapping), (DEBIT_MAP, CREDIT_MAP))
		self.assertEqual((b.debit_entries[0].transaction_code, b.credit_entries[0].transaction_code), ("116", "166"))
		self.assertEqual(b.verification_status, "Dry Run Failed")  # unapproved candidates are never "ready"
		self.assertEqual((b.posting_status, b.authorization_status, b.t24_batch_reference), ("Not Posted - Dry Run Only", "Not Authorized", None))
		for m in (DEBIT_MAP, CREDIT_MAP):  # the existing mappings were not touched
			self.assertEqual(frappe.db.get_value("T24 Account Mapping", m, ["approval_status", "verification_status"]), ("Pending", "Unverified"))

	def test_idempotent_and_duplicate_events(self):
		a = self.asset()
		(je,) = self.depreciate(a)
		n_ev, n_b = frappe.db.count("T24 Asset Event"), frappe.db.count("T24 Posting Batch")
		self.assertEqual(ai.process_journal_entry(je), self.event_for(je).name)
		ai.process_journal_entry(je)
		self.assertEqual((frappe.db.count("T24 Asset Event"), frappe.db.count("T24 Posting Batch")), (n_ev, n_b))
		ev = self.event_for(je)
		self.assertEqual(ev.idempotency_key, "|".join([C, a.name, je, "", ev.schedule_row, "2026-01-31"]))
		# a second active event for the same asset / schedule row / date is rejected
		frappe.get_doc({"doctype": "T24 Asset Event", "idempotency_key": "other-key", "company": C, "asset": a.name, "finance_book": "",
			"journal_entry": je, "schedule_row": ev.schedule_row, "posting_date": ev.posting_date, "source_state": "Submitted"}).insert(ignore_permissions=True)
		ai.process_journal_entry(je)
		ev.reload()
		self.assertEqual(ev.integration_status, "Validation Failed")
		self.assertIn("Duplicate accounting event", ev.validation_message)

	def test_approved_path_ready_for_review_but_posting_disabled(self):
		self.approve_both()
		(je,) = self.depreciate(self.asset())
		ev = self.event_for(je)
		self.assertEqual(ev.integration_status, "Dry Run Completed", ev.validation_message)
		self.assertEqual(frappe.db.get_value("T24 Posting Batch", ev.posting_batch, "verification_status"), "Dry Run Passed")
		self.assertEqual(ai.mark_ready(ev.name), "Ready for Review")
		with self.assertRaises(frappe.PermissionError):
			ai.request_posting(ev.name)
		ev.reload()
		self.assertEqual((ev.integration_status, ev.posting_state), ("Posting Disabled", "Posting Disabled"))
		for reserved in ("Posted", "Reconciled"):
			ev.integration_status = reserved
			with self.assertRaises(frappe.ValidationError):
				ev.save(ignore_permissions=True)
			ev.reload()

	def test_cannot_mark_ready_unless_dry_run_completed(self):
		(je,) = self.depreciate(self.asset())
		with self.assertRaises(frappe.ValidationError):
			ai.mark_ready(self.event_for(je).name)

	def test_missing_ambiguous_and_currency_failures(self):
		a = self.asset()
		(je,) = self.depreciate(a)
		# currency mismatch on the mapping
		frappe.db.set_value("T24 Account Mapping", DEBIT_MAP, "currency", "EUR")
		ai.process_journal_entry(je)
		ev = self.event_for(je)
		self.assertEqual(ev.integration_status, "Validation Failed")
		self.assertIn("currency EUR differs", ev.validation_message)
		frappe.db.set_value("T24 Account Mapping", DEBIT_MAP, "currency", "USD")
		# ambiguous: two category-specific mappings for the same account/direction
		m = frappe.copy_doc(frappe.get_doc("T24 Account Mapping", DEBIT_MAP))
		m.name = "T24MAP-AMBIG"
		m.db_insert()
		ai.process_journal_entry(je)
		ev.reload()
		self.assertEqual(ev.integration_status, "Validation Failed")
		self.assertIn("ambiguous mapping", ev.validation_message)
		frappe.db.delete("T24 Account Mapping", {"name": "T24MAP-AMBIG"})
		# missing mapping blocks batch preparation and wins over pending
		frappe.db.delete("T24 Account Mapping", {"name": CREDIT_MAP})
		ai.process_journal_entry(je)
		ev.reload()
		self.assertEqual(ev.integration_status, "Missing Mapping")
		self.assertIn("no T24 Account Mapping", ev.validation_message)

	def test_unbalanced_and_unconfigured_company_are_rejected(self):
		src = {"company": C, "asset": "X", "journal_entry": "J", "finance_book": "", "schedule_row": "r", "posting_date": "2026-01-31",
			"currency": "USD", "debit": 100.0, "credit": 90.0, "lines": []}
		res = ai.evaluate(src, CAT)
		self.assertTrue(any("not balanced" in m for m in res["validation"]))
		al = dict(src, company="Aljedar")
		self.assertTrue(any("not configured for T24" in m for m in ai.evaluate(al, CAT)["validation"]))

	def test_company_isolation(self):
		self.assertEqual(ai.candidate_mappings("Aljedar", "Depreciation - TMB", "Debit", CAT), [])
		self.assertEqual(ai.candidate_mappings(C, "Depreciation - A", "Debit", CAT), [])
		self.assertFalse((ai.company_t24("Aljedar") or {}).get("t24_company_id"))
		before = frappe.db.count("T24 Asset Event")
		je = mock.Mock(voucher_type="Depreciation Entry", company="Aljedar", name="X")
		ai.on_journal_entry_submit(je)  # the hook ignores companies without a T24 Company ID
		self.assertEqual(frappe.db.count("T24 Asset Event"), before)
		d = ai.get_asset_dashboard()
		self.assertTrue(d["eligible_assets"] >= 1)
		self.assertEqual(ai.get_asset_dashboard(company="Aljedar")["eligible_assets"], 0)

	def test_asset_category_mappings_and_per_category_difference(self):
		info = ai.get_category_t24_info(CAT, C)[0]
		self.assertEqual(info["depreciation_expense"]["mapping"], DEBIT_MAP)
		self.assertEqual(info["accumulated_depreciation"]["mapping"], CREDIT_MAP)
		self.assertEqual(info["cost"]["status"], "Missing Mapping")
		self.assertEqual(info["mapping_status"], "Pending")
		self.assertEqual(info["accumulated_depreciation"]["t24_account"], "USD1620500010001")
		# another asset category can carry a different mapping for the same ERPNext account
		frappe.get_doc({"doctype": "Asset Category", "asset_category_name": "T24 Test Cat B", "accounts": [{
			"company_name": C, "fixed_asset_account": "Furniture and Equipment - TMB", "accumulated_depreciation_account": "Accumulated Depreciation - TMB",
			"depreciation_expense_account": "Depreciation - TMB", "capital_work_in_progress_account": "CWIP Account - TMB"}]}).insert()
		src = frappe.get_doc("T24 Account Mapping", DEBIT_MAP)
		other = frappe.get_doc({"doctype": "T24 Account Mapping", "erpnext_company": C, "erpnext_account": "Depreciation - TMB",
			"asset_category": "T24 Test Cat B", "t24_target_type": "P&L Category", "t24_category": frappe.db.get_value("T24 Category", {"category_code": "64500"}),
			"t24_company": "GB0010001", "currency": "USD", "transaction_code": "116", "direction": "Debit", "notes": "x"}).insert()
		self.assertEqual([m.name for m in ai.candidate_mappings(C, "Depreciation - TMB", "Debit", "T24 Test Cat B")], [other.name])
		self.assertEqual([m.name for m in ai.candidate_mappings(C, "Depreciation - TMB", "Debit", CAT)], [src.name])

	def test_multiple_finance_books(self):
		for fb in ("T24 FB A", "T24 FB B"):
			if not frappe.db.exists("Finance Book", fb):
				frappe.get_doc({"doctype": "Finance Book", "finance_book_name": fb}).insert()
		base = {"depreciation_method": "Straight Line", "total_number_of_depreciations": 60, "frequency_of_depreciation": 1,
			"expected_value_after_useful_life": 0, "depreciation_start_date": "2026-01-31"}
		a = self.asset(books=[dict(base, finance_book="T24 FB A"), dict(base, finance_book="T24 FB B")], name="T24 FIXTURE FB")
		jes = self.depreciate(a)
		self.assertEqual(len(jes), 2)
		evs = [self.event_for(j) for j in jes]
		self.assertEqual({e.finance_book for e in evs}, {"T24 FB A", "T24 FB B"})
		self.assertEqual(len({e.idempotency_key for e in evs}), 2)
		self.assertEqual(len({e.posting_batch for e in evs}), 2)
		self.assertTrue(all(e.integration_status == "Pending Mapping Approval" for e in evs))
		self.assertEqual(len(ai.get_asset_dashboard(company=C, finance_book="T24 FB A")["by_status"]), 1)

	def test_cancellation_and_amendment(self):
		a = self.asset()
		(je,) = self.depreciate(a)
		ev = self.event_for(je)
		batch = ev.posting_batch
		frappe.get_doc("Journal Entry", je).cancel()
		ev.reload()
		self.assertEqual((ev.integration_status, ev.source_state), ("Source Cancelled", "Cancelled"))
		self.assertEqual(frappe.db.get_value("T24 Posting Batch", batch, "verification_status"), "Dry Run Failed")
		self.assertIn("must not be used", frappe.db.get_value("T24 Posting Batch", batch, "error_message"))
		self.assertEqual(ev.posting_state, "Posting Disabled")
		# the native flow re-books the same schedule row: a NEW event; the cancelled one is not a duplicate
		(je2,) = self.depreciate(a)
		self.assertNotEqual(je, je2)
		ev2 = self.event_for(je2)
		self.assertNotIn("Duplicate", ev2.validation_message or "")
		self.assertEqual(ev2.integration_status, "Pending Mapping Approval")
		self.assertEqual(frappe.db.count("T24 Asset Event", {"asset": a.name, "source_state": "Submitted"}), 1)

	def test_dashboard_numbers_come_from_records(self):
		before = ai.get_asset_dashboard(company=C)
		(je,) = self.depreciate(self.asset())
		after = ai.get_asset_dashboard(company=C)
		self.assertEqual(after["eligible_assets"], before["eligible_assets"] + 1)
		self.assertEqual(after["depreciation_events"], before["depreciation_events"] + 1)
		self.assertEqual(after["total_depreciation_by_currency"].get("USD", 0), before["total_depreciation_by_currency"].get("USD", 0) + 100)
		self.assertEqual(after["assets_pending_mappings"], before["assets_pending_mappings"] + 1)
		self.assertEqual(after["ready_for_review"], 0)
		self.assertEqual(ai.get_asset_dashboard(company=C, status="Pending Mapping Approval")["depreciation_events"], 1)

	def test_asset_form_info_and_existing_draft_untouched(self):
		draft = frappe.get_all("Asset", filters={"asset_name": "Office Furniture Test"}, pluck="name")
		if not draft:
			self.skipTest("existing draft asset not found")
		info = ai.get_asset_t24_info(draft[0])
		self.assertTrue(info["t24_enabled"])
		self.assertEqual((info["company"], info["t24_company"], info["asset_category"]), (C, "GB0010001", CAT))
		self.assertEqual(info["depreciation_expense"]["mapping"], DEBIT_MAP)
		self.assertEqual(info["reconciliation"]["status"], "Not Checked") if not info["last_event"] else None
		self.assertEqual(frappe.db.get_value("Asset", draft[0], "docstatus"), 0)  # still a draft
		aj = frappe.get_all("Asset", filters={"company": "Aljedar"}, pluck="name")
		if aj:
			self.assertFalse(ai.get_asset_t24_info(aj[0])["t24_enabled"])

	def test_permissions_enforced_on_the_server(self):
		for email, role in (("t24_p26_sales@example.com", "Sales User"), ("t24_p26_acc@example.com", "Accounts User")):
			if not frappe.db.exists("User", email):
				frappe.get_doc({"doctype": "User", "email": email, "first_name": "T", "send_welcome_email": 0, "roles": [{"role": role}]}).insert(ignore_permissions=True)
		(je,) = self.depreciate(self.asset())
		ev = self.event_for(je).name
		frappe.set_user("t24_p26_sales@example.com")
		for fn, args in ((ai.get_asset_dashboard, ()), (ai.get_category_t24_info, (CAT,)), (ai.process_journal_entry_api, (je,))):
			with self.assertRaises(frappe.PermissionError):
				fn(*args)
		frappe.set_user("t24_p26_acc@example.com")
		self.assertTrue(ai.get_asset_dashboard(company=C))  # may view
		for fn, args in ((ai.process_journal_entry_api, (je,)), (ai.mark_ready, (ev,)), (ai.request_posting, (ev,)), (ai.reprocess_event, (ev,))):
			with self.assertRaises(frappe.PermissionError):
				fn(*args)

	def test_no_t24_write_capability_in_the_integration_module(self):
		import inspect
		src = inspect.getsource(ai)
		for forbidden in ("T24Client", "ofs_soap", "ENQUIRY", "enquiry(", "INPUT", "AUTHORISE", "requests."):
			self.assertNotIn(forbidden, src)
