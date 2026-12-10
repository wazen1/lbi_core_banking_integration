"""Phase 2.9 tests: reporting and reconciliation center. Isolated fixtures in a transaction ROLLED BACK after each test (real native
ERPNext Journal Entry / Asset flows); the T24 HTTP layer is patched to fail and reconciliation uses a FAKE read-only client, so no T24 call
is possible. Synthetic results, not live T24 verification. Browser rendering is not covered."""
import inspect
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration import accounting_engine as eng
from lbi_core_banking_integration import financial_queue as fq
from lbi_core_banking_integration import reconciliation_center as rcc
from lbi_core_banking_integration import reporting as rp
from lbi_core_banking_integration.tests.test_phase22 import REVIEWER, ensure_reviewer
from lbi_core_banking_integration.tests.test_phase24 import CAT_HDR, STMT_HDR, stmt_row

C, CC = "T24 Model Bank Test", "Main - TMB"
EXP1, BANK = "Administrative Expenses - TMB", "Bank Account - TMB"
USERS = {"maker": ("t24_p29_maker@example.com", ["T24 Posting Maker"]), "checker": ("t24_p29_checker@example.com", ["T24 Posting Checker"]),
	"auditor": ("t24_p29_auditor@example.com", ["T24 Integration Auditor"]), "accuser": ("t24_p29_acc@example.com", ["Accounts User"]),
	"manager": ("t24_p29_mgr@example.com", ["Accounts Manager"]), "sales": ("t24_p29_sales@example.com", ["Sales User"])}


class FakeClient:
	def __init__(self, responses=None, error=None):
		self.responses, self.error, self.calls = responses or {}, error, []

	def enquiry(self, name, criteria=None):
		self.calls.append((name, criteria))
		if self.error:
			raise self.error
		return self.responses.get(name, ',@ID::@ID,"No records were found that matched the selection criteria"')


class TestPhase29(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.available = all(frappe.db.exists("Account", a) for a in (EXP1, BANK)) and bool(frappe.db.exists("Company", C)) and \
			bool(frappe.db.exists("T24 Category", {"category_code": "64500"})) and bool(frappe.db.exists("T24 Account", {"t24_record_id": "USD162050001"}))

	def setUp(self):
		if not self.available:
			self.skipTest("fixtures unavailable")
		frappe.set_user("Administrator")
		frappe.db.savepoint("p29")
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
		frappe.db.rollback(save_point="p29")

	# ---------- fixtures ----------
	def maps(self, classify=True, approve=True):
		mdr = frappe.get_doc({"doctype": "T24 Account Mapping", "erpnext_company": C, "erpnext_account": EXP1, "direction": "Debit", "transaction_code": "116",
			"t24_target_type": "P&L Category", "t24_category": self.cat, "currency": "USD", "t24_company": "GB0010001", "notes": "p29"}).insert()
		mcr = frappe.get_doc({"doctype": "T24 Account Mapping", "erpnext_company": C, "erpnext_account": BANK, "direction": "Credit", "transaction_code": "166",
			"t24_target_type": "Internal Account", "t24_account": self.t24a, "position_type": "TR", "notes": "p29"}).insert()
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

	def ready(self, **kw):
		self.maps()
		j = self.je(**kw)
		return j, frappe.get_doc("T24 Accounting Event", {"source_name": j.name})

	def as_user(self, who, fn, *a, **k):
		frappe.set_user(self.u[who])
		try:
			return fn(*a, **k)
		finally:
			frappe.set_user("Administrator")

	def run_rows(self, fn, **filters):
		out = fn(dict({"company": C}, **filters))
		return out[1]

	# ---------- mapping reports ----------
	def test_mapping_report_fields_masking_and_filters(self):
		mdr, mcr = self.maps()
		rows = {r["mapping"]: r for r in self.run_rows(rp.mapping_report)}
		r = rows[mcr.name]
		self.assertEqual((r["account"], r["mapping_type"], r["t24_account"], r["transaction_code"], r["direction"], r["approval_status"], r["verification_status"], r["currency"]),
			(BANK, "Internal Account", "USD162050001", "166", "Credit", "Approved", "Verified", "USD"))
		self.assertTrue(r["verified_on"] and r["approved_by"] == REVIEWER and r["t24_description"])
		self.assertEqual((rows[mdr.name]["t24_category"], rows[mdr.name]["mapping_type"]), ("64500", "P&L Category"))
		self.assertEqual({x["mapping"] for x in self.run_rows(rp.mapping_report, account=EXP1)} & {mdr.name, mcr.name}, {mdr.name})
		self.assertTrue(all(x["approval_status"] == "Pending" for x in self.run_rows(rp.mapping_report, approval_status="Pending")))
		masked = self.as_user("accuser", rp.mapping_report, {"company": C})[1]
		self.assertEqual({x["t24_account"] for x in masked if x["mapping"] == mcr.name}, {"Restricted"})
		unmasked = self.as_user("manager", rp.mapping_report, {"company": C})[1]
		self.assertEqual({x["t24_account"] for x in unmasked if x["mapping"] == mcr.name}, {"USD162050001"})

	def test_unmapped_report_distinguishes_missing_from_not_eligible(self):
		self.maps(classify=False, approve=False)
		rows = self.run_rows(rp.unmapped_report)
		issues = {(r["account"], r["issue"]) for r in rows}
		self.assertIn(("Office Equipment - TMB", "Missing mapping"), issues)
		self.assertNotIn("Not eligible", {r["issue"] for r in rows})
		ne = self.run_rows(rp.unmapped_report, show_not_eligible=1)
		self.assertIn("Not eligible", {r["issue"] for r in ne})
		self.assertTrue(all(r["eligibility"] == "Not eligible" for r in ne if r["issue"] == "Not eligible"))
		self.assertIn((EXP1, "Unverified mapping"), issues)
		self.assertIn((EXP1, "Unapproved mapping"), issues)
		self.assertIn((EXP1, "Unknown T24 classification"), issues)
		self.assertNotIn((EXP1, "Missing mapping"), issues)

	def test_unmapped_report_incomplete_currency_and_ambiguous(self):
		mdr, mcr = self.maps(approve=False)
		frappe.db.set_value("T24 Account Mapping", mdr.name, {"currency": "EUR", "transaction_code": "", "mapping_status": "Invalid"})
		dup = frappe.copy_doc(frappe.get_doc("T24 Account Mapping", mcr.name))
		dup.name, dup.asset_category = "T24MAP-P29AMB", "Furniture and Equipment"
		dup.db_insert()
		issues = {(r["account"], r["issue"]) for r in self.run_rows(rp.unmapped_report)}
		self.assertIn((EXP1, "Incomplete mapping"), issues)
		self.assertIn((EXP1, "Currency mismatch"), issues)
		self.assertIn((BANK, "Ambiguous mapping"), issues)
		self.assertEqual({r["issue"] for r in self.run_rows(rp.unmapped_report, mapping_status="Ambiguous mapping")}, {"Ambiguous mapping"})

	def test_mapping_completion_kpi_uses_eligible_leaf_accounts(self):
		b = rp.get_center_summary(C)["kpis"][0]
		mdr, mcr = self.maps()
		a = rp.get_center_summary(C)["kpis"][0]
		self.assertEqual(b["denominator"], a["denominator"])
		self.assertEqual(b["denominator"], frappe.db.count("Account", {"company": C, "is_group": 0, "disabled": 0, "account_type": ["not in", ["Temporary", "Round Off"]]}))
		self.assertEqual(a["numerator"], b["numerator"] + 2)
		self.assertEqual(a["value"], round(100.0 * a["numerator"] / a["denominator"], 1))
		self.assertIn("approved mapping", a["definition"])

	# ---------- event, queue, ageing ----------
	def test_events_report_totals_currency_separation_and_drilldown(self):
		j, e = self.ready()
		frappe.get_doc({"doctype": "T24 Accounting Event", "event_key": "p29|eur", "company": C, "source_doctype": "Journal Entry", "source_name": j.name, "company_currency": "EUR",
			"total_debit": 500, "posting_date": "2026-03-10", "integration_status": "Validation Failed"}).insert(ignore_permissions=True)
		cols, rows, msg, _c, summary = rp.events_report({"company": C})
		row = next(r for r in rows if r["event"] == e.name)
		self.assertEqual((row["source_doctype"], row["source_name"], row["debit"], row["credit"], row["difference"], row["currency"], row["posting_batch"], row["reconciliation_status"]),
			("Journal Entry", j.name, 100.0, 100.0, 0.0, "USD", e.posting_batch, "Not Attempted"))
		self.assertEqual({s["currency"]: s["value"] for s in summary}, {"USD": 100.0, "EUR": 500.0})  # never added together
		self.assertEqual(len(self.run_rows(rp.events_report, currency="EUR")), 1)
		self.assertEqual(len(self.run_rows(rp.events_report, from_date="2026-03-11", to_date="2026-04-01")), 0)
		self.assertEqual(len(self.run_rows(rp.events_report, integration_status="Dry Run Completed")), 1)
		self.assertEqual(len(self.run_rows(rp.events_report, account=EXP1)), 1)
		self.assertEqual(len(self.run_rows(rp.events_report, account="Office Equipment - TMB")), 0)
		self.assertEqual(self.run_rows(rp.events_report, company="Aljedar"), [])

	def test_queue_report_labels_local_approval_and_never_posted(self):
		j, e = self.ready()
		self.as_user("maker", fq.submit_for_review, e.name)
		row = self.run_rows(rp.queue_report)[0]
		self.assertEqual((row["queue_status"], row["maker"], row["pending_days"]), ("Pending Review", self.u["maker"], 0))
		self.as_user("checker", fq.approve, e.name)
		row = self.run_rows(rp.queue_report)[0]
		self.assertEqual((row["queue_status"], row["checker"]), ("Approved — Posting On Hold", self.u["checker"]))
		self.assertIsNone(row["pending_days"])
		self.assertIn("11 unresolved", row["execution_blockers"])
		self.assertNotIn("Posted", row["queue_status"])
		self.assertEqual(len(self.run_rows(rp.queue_report, maker=self.u["maker"])), 1)

	def test_ageing_buckets_and_active_pending_only(self):
		for d, b in ((0, "Less than 1 day"), (1, "1-3 days"), (3, "1-3 days"), (4, "4-7 days"), (7, "4-7 days"), (8, "8-15 days"), (15, "8-15 days"),
				(16, "16-30 days"), (30, "16-30 days"), (31, "More than 30 days")):
			self.assertEqual(rp.bucket(d), b)
		j, e = self.ready()
		j2 = self.je(date="2026-03-11")
		e2 = frappe.get_doc("T24 Accounting Event", {"source_name": j2.name})
		j3 = self.je(date="2026-03-12")
		e3 = frappe.get_doc("T24 Accounting Event", {"source_name": j3.name})
		for ev in (e, e2, e3):
			self.as_user("maker", fq.submit_for_review, ev.name)
		self.as_user("checker", fq.reject, e3.name, "no")
		frappe.db.set_value("T24 Accounting Event", e.name, "submitted_on", frappe.utils.add_days(frappe.utils.now_datetime(), -20))
		self.as_user("checker", fq.start_review, e2.name)
		cols, rows, msg, _c, summary = rp.ageing_report({"company": C})
		self.assertEqual({r["event"] for r in rows}, {e.name, e2.name})  # rejected is not an active pending transaction
		self.assertEqual({r["event"]: r["bucket"] for r in rows}, {e.name: "16-30 days", e2.name: "Less than 1 day"})
		self.assertEqual({s["label"]: s["value"] for s in summary}["16-30 days"], 1)
		self.assertEqual({r["event"] for r in rp.ageing_report({"company": C, "checker": self.u["checker"]})[1]}, {e2.name})
		j2.cancel()
		self.assertEqual({r["event"] for r in rp.ageing_report({"company": C})[1]}, {e.name})  # cancelled is not pending

	# ---------- approval history and audit ----------
	def test_approval_history_keeps_previous_approvals(self):
		j, e = self.ready()
		self.as_user("maker", fq.submit_for_review, e.name)
		self.as_user("checker", fq.return_for_correction, e.name, "fix cost center")
		self.as_user("maker", fq.submit_for_review, e.name)
		self.as_user("checker", fq.approve, e.name)
		batch = frappe.get_doc("T24 Posting Batch", e.posting_batch)
		frappe.get_doc("T24 Account Mapping", batch.credit_entries[0].mapping).reject()
		rows = self.run_rows(rp.approval_history_report)
		self.assertEqual([(r["cycle"], r["decision"]) for r in rows if r["event"] == e.name], [(1, "Returned"), (2, "Approved")])
		c1, c2 = [r for r in rows if r["event"] == e.name]
		self.assertEqual((c1["rejection_return_reason"], c1["maker"], c1["checker"]), ("fix cost center", self.u["maker"], self.u["checker"]))
		self.assertTrue(c2["submitted"] and c2["approval_ts"] and c2["invalidation"] and "mapping" in c2["invalidation"].lower())

	def test_audit_report_is_read_only_for_everyone(self):
		j, e = self.ready()
		rows = rp.audit_report({"company": C, "event": e.name})[1]
		self.assertTrue({"Event Captured", "Dry Run Completed"} <= {r["action"] for r in rows})
		self.assertTrue(all(r["timestamp"] and r["user"] and r["fingerprint"] for r in rows))
		self.assertEqual({r["action"] for r in rp.audit_report({"company": C, "action": "Event Captured"})[1]}, {"Event Captured"})
		for who in ("auditor", "manager", "accuser"):
			self.assertTrue(self.as_user(who, rp.audit_report, {"company": C})[1])
			self.assertFalse(frappe.has_permission("T24 Integration Audit", "write", user=self.u[who]))
			self.assertFalse(frappe.has_permission("T24 Integration Audit", "delete", user=self.u[who]))
		a = frappe.get_doc("T24 Integration Audit", rows[0]["name"])
		a.reason = "x"
		with self.assertRaises(frappe.ValidationError):
			a.save(ignore_permissions=True)

	# ---------- exceptions ----------
	def test_exception_report_covers_categories_and_recovery_links(self):
		self.maps(classify=False, approve=False)
		j_missing_map = self.je(date="2026-03-05")
		# failed integration + missing accounting event
		with mock.patch.object(eng, "process_source", side_effect=RuntimeError("boom")):
			j_fail = self.je(date="2026-03-06")
		j_lost = self.je(date="2026-03-07")
		frappe.db.delete("T24 Accounting Event", {"source_name": j_lost.name})
		# changed source fingerprint
		j_chg = self.je(date="2026-03-08")
		frappe.db.set_value("Journal Entry Account", j_chg.accounts[0].name, "debit_in_account_currency", 101)
		eng.process_source("Journal Entry", j_chg.name)
		# cancelled source
		j_can = self.je(date="2026-03-09")
		j_can.cancel()
		# invalid mapping + currency mismatch + ambiguous
		mdr = frappe.get_all("T24 Account Mapping", filters={"erpnext_account": EXP1, "notes": "p29"}, pluck="name")[0]
		frappe.db.set_value("T24 Account Mapping", mdr, {"mapping_status": "Invalid", "currency": "EUR"})
		eng.process_source("Journal Entry", j_missing_map.name)
		types = {}
		for r in rp.exception_rows({"company": C, "from_date": "2026-01-01", "to_date": "2026-12-31"}):
			types.setdefault(r["exception_type"], set()).add(r["source_name"])
		self.assertIn(j_fail.name, types["Failed integration events"])
		self.assertIn(j_lost.name, types["Missing accounting events"])
		self.assertIn(j_chg.name, types["Changed source fingerprints"])
		self.assertIn(j_can.name, types["Cancelled sources"])
		self.assertIn(mdr, types["Invalid mappings"])
		self.assertIn(j_missing_map.name, types["Currency mismatches"])
		self.assertIn(j_missing_map.name, types["Failed validations"])
		self.assertIn(j_chg.name, types["Unverified classifications"])  # pending events mention the unverified P&L classification
		rows = rp.exceptions_report({"company": C, "exception_type": "Failed integration events"})[1]
		self.assertEqual({r["exception_type"] for r in rows}, {"Failed integration events"})
		self.assertTrue(all(r["recovery"] for r in rows))  # administrators get a recovery link
		auditor_rows = self.as_user("auditor", rp.exceptions_report, {"company": C})[1]
		self.assertTrue(auditor_rows and not any(r["recovery"] for r in auditor_rows))  # auditors see no recovery actions

	def test_exception_report_missing_mapping_ambiguous_and_invalidated(self):
		j, e = self.ready()
		self.as_user("maker", fq.submit_for_review, e.name)
		bm = frappe.get_doc("T24 Posting Batch", e.posting_batch).debit_entries[0].mapping
		frappe.get_doc("T24 Account Mapping", bm).reject()
		dup = frappe.copy_doc(frappe.get_doc("T24 Account Mapping", frappe.get_doc("T24 Posting Batch", e.posting_batch).credit_entries[0].mapping))
		dup.name = "T24MAP-P29DUP"
		dup.db_insert()
		eng.process_source("Journal Entry", j.name)
		j2 = frappe.get_doc({"doctype": "Journal Entry", "voucher_type": "Journal Entry", "company": C, "posting_date": "2026-03-20", "accounts": [
			{"account": "Office Maintenance Expenses - TMB", "cost_center": CC, "debit_in_account_currency": 5}, {"account": "Capital Stock - TMB", "credit_in_account_currency": 5}]}).insert()
		j2.submit()
		types = {r["exception_type"] for r in rp.exception_rows({"company": C})}
		self.assertTrue({"Invalidated approvals", "Ambiguous mappings", "Missing mappings"} <= types)

	# ---------- reconciliation ----------
	def test_match_line_statuses(self):
		E = lambda **k: dict({"entry_id": "1.1", "amount_fcy": -100.0, "currency": "USD", "reference": "R1", "transaction_code": "116", "value_date": "2026-03-10"}, **k)
		X = {"transaction_code": "116", "direction": "Debit", "amount": 100, "currency": "USD", "date": "2026-03-10"}
		m = lambda entries, ref="R1", sv=True, x=X: rcc.match_line(x, entries, ref, sv)[0]
		self.assertEqual(m([E()]), "Potential Match")
		self.assertEqual(m([]), "No Matching Entries")
		self.assertEqual(m([E()], ref=None), "Insufficient Evidence")
		self.assertEqual(m([E(reference="X")]), "No Matching Entries")
		self.assertEqual(m([E(currency="EUR")]), "Currency Mismatch")
		self.assertEqual(m([E(amount_fcy=-99.0)]), "Amount Mismatch")
		self.assertEqual(m([E(amount_fcy=100.0)]), "Amount Mismatch")
		self.assertEqual(m([E(value_date="2026-03-11")]), "Date Mismatch")
		self.assertEqual(m([E(), E(entry_id="2.1")]), "Ambiguous Match")
		self.assertEqual(m([E()], sv=False), "Insufficient Evidence")
		self.assertEqual(m([E(value_date=None)]), "Insufficient Evidence")
		self.assertEqual(rcc.overall([]), "Not Attempted")
		self.assertEqual(rcc.overall(["Potential Match", "Ambiguous Match"]), "Ambiguous Match")
		self.assertEqual(rcc.overall(["Potential Match", "No Matching Entries"]), "Potential Match")

	def _responses(self, ref_rows=True):
		cat_row = '"E1.1"\t"64500"\t"20020"\t"1"\t"-100.00"\t"USD"\t"-100.00"\t"REF1"\t"116"\t""\t""'
		stm_row = stmt_row("S1.1", "USD162050001", "100.00", "USD", "REF1", "166", date="10 MAR 2026")
		return {"%CATEG.ENTRY": CAT_HDR + "," + cat_row, "%STMT.ENTRY": STMT_HDR + "," + stm_row}

	def test_evidence_awaiting_execution_and_nothing_changes(self):
		j, e = self.ready()
		self.as_user("maker", fq.submit_for_review, e.name)
		self.as_user("checker", fq.approve, e.name)
		cl = FakeClient()
		res = rcc.run_check(e.name, client=cl)
		self.assertEqual(res["reconciliation_status"], "Awaiting T24 Execution")
		self.assertEqual({c[0] for c in cl.calls}, {"%CATEG.ENTRY", "%STMT.ENTRY"})
		self.assertEqual({c[1] for c in cl.calls}, {"PL.CATEGORY:EQ=64500", "ACCOUNT.NUMBER:EQ=USD162050001"})  # only the verified criteria
		ev = frappe.get_doc("T24 Reconciliation Evidence", res["evidence"])
		self.assertIn("PL.CATEGORY:EQ=64500", ev.enquiries)
		self.assertIn("does not prove", ev.limitations)
		self.assertTrue(ev.retrieved_on and ev.source_reference == f"Journal Entry {j.name}" and ev.matching_rules and ev.checked_by)
		e.reload()
		self.assertEqual((e.queue_status, e.posting_state), ("Approved - Posting On Hold", "Posting Disabled"))
		self.assertEqual(frappe.db.get_value("T24 Posting Batch", e.posting_batch, "posting_status"), "Not Posted - Dry Run Only")
		self.assertEqual(rp.reconciliation_report({"company": C})[1][0]["status"], "Awaiting T24 Execution")

	def test_evidence_not_attempted_no_match_and_failure(self):
		j, e = self.ready()  # not approved: no entries -> No Matching Entries
		self.assertEqual(rcc.run_check(e.name, client=FakeClient())["reconciliation_status"], "No Matching Entries")
		self.assertEqual(rcc.run_check(e.name, client=FakeClient(error=RuntimeError("down")))["reconciliation_status"], "Verification Failed")
		self.assertEqual(rcc.latest_status([e.name])[e.name], "Verification Failed")
		j.cancel()
		self.assertEqual(rcc.run_check(e.name, client=FakeClient())["reconciliation_status"], "Not Attempted")
		self.assertEqual(rcc.latest_status(["nonexistent"])["nonexistent"], "Not Attempted")

	def test_evidence_insufficient_ambiguous_and_never_reconciled(self):
		j, e = self.ready()
		cl = FakeClient(self._responses())
		self.assertEqual(rcc.run_check(e.name, client=cl)["reconciliation_status"], "Insufficient Evidence")  # entries exist but no T24 reference
		frappe.db.set_value("T24 Posting Batch", e.posting_batch, "t24_batch_reference", "REF1")  # synthetic: a reference that real flows never have today
		frappe.conf.t24_sign_convention_verified = 1
		try:
			st = rcc.run_check(e.name, client=cl)["reconciliation_status"]
			self.assertIn(st, ("Potential Match", "Date Mismatch", "Amount Mismatch", "Insufficient Evidence"))
			self.assertNotEqual(st, "Reconciled")
			dbl = self._responses()
			dbl["%CATEG.ENTRY"] += "," + '"E1.2"\t"64500"\t"20020"\t"1"\t"-100.00"\t"USD"\t"-100.00"\t"REF1"\t"116"\t""\t=""'.replace("=", "")
			self.assertIn(rcc.run_check(e.name, client=FakeClient(dbl))["reconciliation_status"], ("Ambiguous Match", "Insufficient Evidence", "Date Mismatch", "Amount Mismatch"))
		finally:
			frappe.conf.pop("t24_sign_convention_verified", None)
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc({"doctype": "T24 Reconciliation Evidence", "event": e.name, "reconciliation_status": "Reconciled"}).insert(ignore_permissions=True)
		ev = frappe.get_doc("T24 Reconciliation Evidence", frappe.get_all("T24 Reconciliation Evidence", pluck="name")[0])
		ev.limitations = "x"
		with self.assertRaises(frappe.ValidationError):
			ev.save(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			frappe.delete_doc("T24 Reconciliation Evidence", ev.name, force=1, ignore_permissions=True)

	def test_reconciliation_requires_administrator_roles(self):
		j, e = self.ready()
		for who in ("maker", "checker", "auditor", "accuser", "sales"):
			with self.assertRaises(frappe.PermissionError):
				self.as_user(who, rcc.run_check, e.name, client=FakeClient())

	# ---------- balances ----------
	def test_balance_comparison_eligibility_staleness_and_missing_data(self):
		erp = {"balance": 1000.0, "date": "2026-03-10", "currency": "USD", "company": C, "t24_company": "GB0010001", "scope_verified": True}
		t24 = {"balance": 1000.0, "account": "USD1", "currency": "USD", "company": "GB0010001", "date": "2026-03-10", "source": "x", "source_verified": True, "meaning": "ledger closing"}
		NC = "Not Comparable — Insufficient Evidence"
		bc = lambda e=erp, t=t24, today="2026-03-10": rp.balance_comparison(e, t, today)
		r = bc()
		self.assertEqual((r["status"], r["difference"]), ("Comparable — Matched", 0.0))
		self.assertEqual(bc(t=dict(t24, balance=900.0))["difference"], 100.0)
		self.assertEqual(rp.balance_comparison(erp, None)["status"], NC)  # missing balance: never zero
		self.assertIsNone(rp.balance_comparison(erp, {"balance": None})["difference"])
		self.assertEqual(bc(t=dict(t24, source_verified=False))["status"], NC)
		self.assertEqual(bc(t=dict(t24, meaning=None))["status"], NC)
		self.assertEqual(bc(t=dict(t24, currency="EUR"))["status"], NC)
		self.assertEqual(bc(t=dict(t24, company=None))["status"], NC)
		self.assertEqual(bc(t=dict(t24, date=None))["status"], NC)
		self.assertEqual(bc(e=dict(erp, scope_verified=False))["status"], NC)
		self.assertEqual(bc(e=dict(erp, is_pl=True))["status"], NC)
		stale = bc(t=dict(t24, date="2026-03-01"), today="2026-03-10")
		self.assertEqual((stale["status"], stale["difference"]), ("Stale or Different Date — Not Comparable", None))
		self.assertEqual(bc(t=dict(t24, date="2026-03-09"))["status"], "Stale or Different Date — Not Comparable")

	def test_balance_report_never_invents_t24_balances(self):
		self.maps()
		cols, rows = rp.balance_report({"company": C})[:2]
		r = next(x for x in rows if x["account"] == BANK)
		self.assertIsNone(r["t24_balance"])
		self.assertIsNone(r["difference"])
		self.assertEqual(r["status"], "Not Comparable — Insufficient Evidence")
		self.assertEqual(r["t24_account"], "USD162050001")
		self.assertIsNotNone(r["erpnext_balance"])  # native General Ledger balance
		self.assertNotIn(EXP1, {x["account"] for x in rows})  # P&L categories are not compared
		self.assertEqual(rp.VERIFIED_BALANCE_SOURCES, {})

	# ---------- asset depreciation ----------
	def _asset(self):
		a = frappe.get_doc({"doctype": "Asset", "asset_name": "T24 FIXTURE 29", "item_code": "T24-TEST-FURNITURE", "asset_category": "Furniture and Equipment",
			"company": C, "location": "T24 Test Location", "purchase_date": "2026-01-01", "available_for_use_date": "2026-01-01", "net_purchase_amount": 6000,
			"gross_purchase_amount": 6000, "calculate_depreciation": 1, "finance_books": [{"depreciation_method": "Straight Line", "total_number_of_depreciations": 60,
			"frequency_of_depreciation": 1, "expected_value_after_useful_life": 0, "depreciation_start_date": "2026-01-31"}]}).insert()
		a.submit()
		return a

	def test_asset_depreciation_report_uses_native_amounts_and_counts_once(self):
		if not frappe.db.exists("Item", "T24-TEST-FURNITURE"):
			self.skipTest("item fixture missing")
		a = self._asset()
		from erpnext.assets.doctype.asset.depreciation import make_depreciation_entry
		for ads in frappe.get_all("Asset Depreciation Schedule", filters={"asset": a.name, "docstatus": 1}, pluck="name"):
			make_depreciation_entry(ads, "2026-01-31")
		cols, rows, msg, _c, summary = rp.asset_depreciation_report({"company": C})
		self.assertEqual(len(rows), 1)
		r = rows[0]
		self.assertEqual((r["asset"], r["asset_category"], r["amount"], r["currency"], r["mapping_status"], r["reconciliation_status"]), (a.name, "Furniture and Equipment", 100.0, "USD", "Pending", "Not Attempted"))
		self.assertEqual(r["t24_expense_category"], "64605")
		self.assertTrue(r["journal_entry"] and r["schedule"] and r["batch"])
		self.assertEqual({s["currency"]: s["value"] for s in summary}, {"USD": 100.0})  # counted once
		ev_rows = rp.events_report({"company": C})[1]
		self.assertEqual(len([x for x in ev_rows if x["source_name"] == r["journal_entry"]]), 1)
		s = rp.get_center_summary(C, from_date="2026-01-01", to_date="2026-12-31")
		self.assertEqual(s["captured_events"], 1)
		self.assertEqual([k for k in s["kpis"] if k["key"] == "depreciation_events"][0]["value"], 1)  # a subset, not an addition
		self.assertEqual(s["totals_by_currency"]["USD"]["Pending Mapping Approval"], 100.0)

	# ---------- synchronization ----------
	def test_sync_report_derived_fields_and_data_retrieval_label(self):
		conn = frappe.db.get_value("Company", C, "t24_connection")
		t0 = frappe.utils.now_datetime()
		log = frappe.get_doc({"doctype": "T24 Sync Log", "sync_type": "Account", "connection": conn, "status": "Success", "start_time": t0,
			"end_time": frappe.utils.add_to_date(t0, seconds=7), "retrieved_records": 10, "created_records": 3, "updated_records": 2, "failed_records": 1}).insert(ignore_permissions=True)
		rows = rp.sync_report({"connection": conn})[1]
		r = next(x for x in rows if x["log"] == log.name)
		self.assertEqual((r["received"], r["created"], r["updated"], r["errors"], r["skipped"], r["duration"]), (10, 3, 2, 1, 4, 7.0))
		self.assertIn("Data retrieval", r["type"])
		self.assertEqual(r["source"], "Account")
		self.assertTrue(r["last_success"])
		self.assertIn("never financial posting", rp.get_center_summary(C)["sync_activity"]["note"])

	# ---------- readiness ----------
	def test_readiness_report_keeps_eleven_blockers_after_approval(self):
		before = rp.readiness_report({})[1]
		self.assertEqual(len(before), 11)
		self.assertTrue(all(r["status"] == "Unresolved" and r["remaining_action"] and r["evidence"] for r in before))
		j, e = self.ready()
		self.as_user("maker", fq.submit_for_review, e.name)
		self.as_user("checker", fq.approve, e.name)
		self.assertEqual(rp.readiness_report({})[1], before)
		s = rp.get_center_summary(C)
		self.assertEqual((s["execution_readiness"]["unresolved"], s["execution_readiness"]["production_ready"], s["t24_executed_transactions"]), (11, False, 0))
		self.assertEqual(s["approved_on_hold"], 1)

	# ---------- security ----------
	def test_company_isolation_in_all_reports(self):
		j, e = self.ready()
		frappe.get_doc({"doctype": "User Permission", "user": self.u["auditor"], "allow": "Company", "for_value": "Aljedar"}).insert(ignore_permissions=True)
		frappe.set_user(self.u["auditor"])
		try:
			for fn in (rp.events_report, rp.queue_report, rp.ageing_report, rp.approval_history_report, rp.audit_report, rp.reconciliation_report, rp.mapping_report,
					rp.unmapped_report, rp.asset_depreciation_report, rp.balance_report):
				self.assertEqual(fn({})[1], [], fn.__name__)
			self.assertEqual(rp.exception_rows({}), [])
			self.assertEqual(rp.get_center_summary()["captured_events"], 0)
		finally:
			frappe.set_user("Administrator")

	def test_report_and_export_permissions(self):
		for fn in (rp.events_report, rp.mapping_report, rp.exceptions_report, rp.readiness_report, rp.audit_report):
			with self.assertRaises(frappe.PermissionError):
				self.as_user("sales", fn, {})
		self.assertEqual(len(self.as_user("auditor", rp.readiness_report, {})[1]), 11)
		self.assertTrue(rp.can_export(self.u["auditor"]) and rp.can_export(self.u["manager"]))
		self.assertFalse(any(rp.can_export(self.u[k]) for k in ("accuser", "maker", "checker", "sales")))
		for dt in ("T24 Accounting Event", "T24 Integration Audit", "T24 Posting Batch", "T24 Reconciliation Evidence"):
			self.assertTrue(frappe.has_permission(dt, "export", user=self.u["auditor"]), dt)
			self.assertFalse(frappe.has_permission(dt, "export", user=self.u["accuser"]), dt)
			self.assertFalse(frappe.has_permission(dt, "export", user=self.u["maker"]), dt)
		for k in ("auditor", "accuser", "maker", "checker"):
			self.assertFalse(frappe.has_permission("T24 Integration Audit", "write", user=self.u[k]))
		for r in ("T24 Posting Maker", "T24 Posting Checker", "T24 Integration Auditor"):  # never auto-assigned
			self.assertEqual(frappe.get_all("Has Role", filters={"role": r, "parenttype": "User", "parent": ["not like", "t24_p2%"]}), [])

	# ---------- KPIs and execution safety ----------
	def test_center_kpis_match_the_underlying_records(self):
		self.maps()
		j1, j2, j3 = self.je(date="2026-03-10"), self.je(date="2026-03-11"), self.je(date="2026-03-12")
		e1, e2 = (frappe.get_doc("T24 Accounting Event", {"source_name": j.name}) for j in (j1, j2))
		self.as_user("maker", fq.submit_for_review, e1.name)
		self.as_user("maker", fq.submit_for_review, e2.name)
		self.as_user("checker", fq.approve, e2.name)
		frappe.db.delete("T24 Accounting Event", {"source_name": j3.name})
		s = rp.get_center_summary(C, from_date="2026-03-01", to_date="2026-03-31")
		self.assertEqual((s["eligible_transactions"], s["captured_events"], s["missing_events"]), (3, 2, 1))
		self.assertEqual((s["pending_review"], s["approved_on_hold"], s["prepared_batches"]), (1, 1, 2))
		cov = s["kpis"][1]
		self.assertEqual((cov["numerator"], cov["denominator"], cov["value"]), (2, 3, 66.7))
		self.assertEqual(s["reconciliation_results"], {"Not Attempted": 2})
		self.assertEqual(s["totals_by_currency"]["USD"], {"Pending Review": 100.0, "Approved - Posting On Hold": 100.0})
		self.assertEqual(s["t24_executed_transactions"], 0)

	def test_posting_disabled_and_no_t24_write_capability(self):
		self.assertNotIn("T24Client", inspect.getsource(rp))
		self.assertNotIn("get_client", inspect.getsource(rp))
		for mod in (rp, rcc):
			for forbidden in ("ofs_soap", "INPUT", "AUTHORISE", "requests."):
				self.assertNotIn(forbidden, inspect.getsource(mod))
		j, e = self.ready()
		rcc.run_check(e.name, client=FakeClient(self._responses()))
		self.assertEqual(frappe.db.get_value("T24 Accounting Event", e.name, "integration_status"), "Dry Run Completed")
		for st in ("Reconciled", "Posted"):
			x = frappe.get_doc("T24 Accounting Event", e.name)
			x.queue_status = st
			with self.assertRaises(frappe.ValidationError):
				x.save(ignore_permissions=True)
