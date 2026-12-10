"""Customer 360 banking tabs: SYNTHETIC tests (fake client, TEST- connection removed afterwards). They are not live T24 results."""
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration.dwh import customer360 as c360
from lbi_core_banking_integration.dwh import extract as x
from lbi_core_banking_integration.t24.client import T24Error
from lbi_core_banking_integration.tests import test_dwh_phase11 as base
from lbi_core_banking_integration.tests.test_dwh_phase11 import ACC_HDR, CONN, CUST_HDR, STMT_HDR, Fake, Q, acct, cust, table
from lbi_core_banking_integration.tests.test_phase1 import make_settings


class TestCustomer360Tabs(IntegrationTestCase):
	clean, run_, user, as_user = base.TestDWH.clean, base.TestDWH.run_, base.TestDWH.user, base.TestDWH.as_user

	def tearDown(self):
		frappe.set_user("Administrator")
		self.clean()

	def setUp(self):
		self.clean()
		self.s = make_settings()
		run = self.run_(client=Fake({"%CUSTOMER": table(CUST_HDR, cust("C1"), cust("C2"))}))
		x.extract_customers(run, ["1116..."], enrich=False)
		run.finish()
		run = self.run_("DWH Accounts", client=Fake({("%ACCOUNT", "CUSTOMER:EQ=C1"): table(ACC_HDR, acct("A1"), acct("A2", ccy="EUR", bal="")), ("%ACCOUNT", "CUSTOMER:EQ=C2"): table(ACC_HDR, acct("B1"))}))
		x.extract_customer_accounts(run, ["C1", "C2"])
		run.finish()
		self.c1 = frappe.db.get_value("T24 Customer", {"customer_id": "C1", "connection": CONN})
		self.a1 = frappe.db.get_value("T24 Account", {"account_number": "A1", "connection": CONN})
		self.b1 = frappe.db.get_value("T24 Account", {"account_number": "B1", "connection": CONN})

	def stmt(self, i, fcy, lcy, ccy="USD", date="10 MAR 2022", acc="A1"):
		return Q(f"{i}.01", acc, lcy, "1.0", ccy, fcy, date, "REF", "130", "", "")

	def fetch(self, rows, who=None, account=None, f="2022-03-01", t="2022-03-31", client=None):
		cl = client or Fake({"%STMT.ENTRY": table(STMT_HDR, *rows)})
		with mock.patch("lbi_core_banking_integration.dwh.extract.get_client", return_value=cl), mock.patch.object(x, "THROTTLE_SECONDS", 0):
			frappe.set_user(self.user(who, "Accounts Manager") if who else "Administrator")
			try:
				return c360.fetch_movements(self.c1, account or self.a1, f, t), cl
			finally:
				frappe.set_user("Administrator")

	def test_accounts_tab_balances_masking_and_coverage(self):
		d = c360.get_accounts_tab(self.c1)
		self.assertEqual((d["total"], d["by_currency"], d["customer_queried"]), (2, {"USD": 1, "EUR": 1}, True))
		usd = next(a for a in d["accounts"] if a["currency"] == "USD")
		eur = next(a for a in d["accounts"] if a["currency"] == "EUR")
		self.assertEqual((usd["balance"], usd["balance_verified"], eur["balance"]), ("100.50", False, None))  # missing balance stays missing
		self.assertEqual(usd["account"], "A1")
		self.assertIn("unverified", d["balance_note"])
		aud = self.user("aud", "T24 Integration Auditor")
		m = self.as_user(aud, c360.get_accounts_tab, self.c1)
		self.assertTrue(m["accounts_masked"] and all(a["ref"].startswith("#") and not a["can_fetch"] for a in m["accounts"]))
		self.assertNotIn(self.a1, str(m["accounts"]))
		other = self.as_user(self.user("mgr", "Accounts Manager"), c360.get_accounts_tab, frappe.db.get_value("T24 Customer", {"customer_id": "C2", "connection": CONN}))
		self.assertEqual(other["total"], 1)  # only the customer's own verified accounts

	def test_regular_account_sync_populates_customer360(self):
		from lbi_core_banking_integration.t24 import sync
		from lbi_core_banking_integration.tests.test_phase1 import FakeClient

		source = next(s for s in self.s.sync_sources if s.entity == "Account")
		source.enquiry_name = "%ACCOUNT"
		self.s.save(ignore_permissions=True)
		client = FakeClient(table(ACC_HDR, acct("NEW1", bal="-12.34"), acct("NEW2", bal="")))
		for _ in range(2):
			log = sync.sync_entity(CONN, "Account", client=client, criteria="CUSTOMER:EQ=C1", extra={"customer_cif": "C1"})
			self.assertEqual(frappe.db.get_value("T24 Sync Log", log, "status"), "Success")
		rows = {r["account"]: r for r in c360.get_accounts_tab(self.c1)["accounts"]}
		self.assertEqual(rows["NEW1"]["balance"], "-12.34")
		self.assertIsNone(rows["NEW2"]["balance"])
		self.assertEqual(frappe.db.count("T24 Customer Account Link", {"connection": CONN, "account_id": "NEW1"}), 1)
		self.assertNotIn("NEW1", str(c360.get_accounts_tab(frappe.db.get_value("T24 Customer", {"connection": CONN, "customer_id": "C2"}))["accounts"]))
		self.assertTrue(frappe.db.exists("T24 Data Source", {"sync_log": log, "success": 1}))

	def test_account_evidence_requires_verified_source_and_complete_import(self):
		from lbi_core_banking_integration.t24 import sync
		from lbi_core_banking_integration.tests.test_phase1 import FakeClient

		client = FakeClient(table(ACC_HDR, acct("NEW1"), acct("NEW2")))
		# An arbitrary configured enquiry must not be promoted to verified banking evidence.
		sync.sync_entity(CONN, "Account", client=client, criteria="CUSTOMER:EQ=C1", extra={"customer_cif": "C1"})
		self.assertFalse(frappe.db.exists("T24 Customer Account Link", {"connection": CONN, "account_id": "NEW1"}))
		source = next(s for s in self.s.sync_sources if s.entity == "Account")
		source.enquiry_name = "%ACCOUNT"
		self.s.save(ignore_permissions=True)
		log = sync.sync_entity(CONN, "Account", client=client, criteria="CUSTOMER:EQ=C1", extra={"customer_cif": "C1"}, limit=1)
		self.assertFalse(frappe.db.exists("T24 Data Source", {"sync_log": log, "success": 1}))
		self.assertTrue(frappe.db.exists("T24 Customer Account Link", {"connection": CONN, "account_id": "NEW1"}))
		self.assertFalse(frappe.db.exists("T24 Customer Account Link", {"connection": CONN, "account_id": "NEW2"}))

	def test_movements_tab_stored_entries_signs_and_no_totals(self):
		r, cl = self.fetch([self.stmt("E1", "-10.00", "-11.00", "EUR"), self.stmt("E2", "", "25.00"), self.stmt("E3", "", "-5.00", date="12 APR 2022")])
		self.assertEqual((r["ok"], r["returned"], r["stored_new"], r["skipped_existing"]), (True, 3, 3, 0))
		self.assertEqual(cl.calls, [("%STMT.ENTRY", "ACCOUNT.NUMBER:EQ=A1,VALUE.DATE:GE=20220301,VALUE.DATE:LE=20220331")])
		d = c360.get_movements_tab(self.c1)
		self.assertEqual(len(d["entries"]), 3)
		self.assertEqual(d["summary_by_currency"], {"EUR": {"entries": 1, "negative": 1, "positive": 0, "no_amount": 0}, "USD": {"entries": 2, "negative": 1, "positive": 1, "no_amount": 0}})
		self.assertEqual(sorted(e["sign"] for e in d["entries"]), ["Negative", "Negative", "Positive"])  # local-currency entries use the local amount's sign
		for banned in ("total", "deposit", "withdraw"):
			self.assertNotIn(banned, " ".join(d["summary_by_currency"]["USD"]).lower())
		self.assertIn("not classified as deposits or withdrawals", d["note"])
		win = c360.get_movements_tab(self.c1, from_date="2022-04-01", to_date="2022-04-30")
		self.assertEqual([e["entry"] for e in win["entries"]], ["E3.01"])
		only = c360.get_movements_tab(self.c1, account=self.b1)
		self.assertEqual(only["entries"], [])  # another account of the same customer has none
		self.assertEqual((d["stored_min_date"].isoformat(), d["stored_max_date"].isoformat()), ("2022-03-10", "2022-04-12"))

	def test_fetch_is_idempotent_bounded_and_authorised(self):
		rows = [self.stmt("E1", "", "1.00")]
		self.assertEqual(self.fetch(rows)[0]["stored_new"], 1)
		again = self.fetch(rows)[0]
		self.assertEqual((again["stored_new"], again["skipped_existing"]), (0, 1))  # source entry ids prevent duplicates
		self.assertEqual(frappe.db.count("T24 Statement Entry", {"connection": CONN}), 1)
		for bad in (("2022-05-01", "2022-04-01"), ("2020-01-01", "2022-12-31"), ("garbage", "2022-01-01")):
			with self.assertRaises(frappe.ValidationError):
				self.fetch(rows, f=bad[0], t=bad[1])
		with self.assertRaises(frappe.PermissionError):  # an account without a verified relationship to this customer
			self.fetch(rows, account=frappe.db.get_value("T24 Account", {"account_number": "B1", "connection": CONN}))
		for who, role in (("aud2", "T24 Integration Auditor"), ("mk", "T24 Posting Maker"), ("sl", "Sales User")):
			frappe.set_user(self.user(who, role))
			try:
				with self.assertRaises(frappe.PermissionError):
					c360.fetch_movements(self.c1, self.a1, "2022-03-01", "2022-03-31")
			finally:
				frappe.set_user("Administrator")

	def test_fetch_failure_is_reported_not_hidden(self):
		r, cl = self.fetch([], client=Fake(error=T24Error("Cannot connect to the T24 host")))
		self.assertFalse(r["ok"])
		self.assertIn("Cannot connect", r["message"])
		self.assertEqual((r["stored_new"], len(cl.calls)), (0, 1))  # single attempt, nothing stored, no retry
		self.assertEqual(frappe.db.count("T24 Statement Entry", {"connection": CONN}), 0)
		big = [self.stmt(f"E{i}", "", "1.00") for i in range(c360.MAX_ROWS + 1)]
		r2, _ = self.fetch(big)
		self.assertEqual(r2["stored_new"], 0)
		self.assertIn("truncated by policy", r2["message"])

	def test_quality_tab_windows_and_unavailable_fields(self):
		self.fetch([self.stmt("E1", "", "1.00")])
		q = c360.get_quality_tab(self.c1)
		self.assertEqual([(w["window"], w["returned"], w["imported"], w["ok"]) for w in q["movement_windows"]], [("20220301 - 20220331", 1, 1, True)])
		self.assertTrue(q["account_query"] and q["account_query"].records_returned == 2)
		fields = {f["field"]: f for f in q["customer_fields"]}
		self.assertTrue(fields["Mnemonic"]["has_value"])
		self.assertEqual(fields["Customer Risk Classification"]["status"], "Restricted")
		na = {(n["entity"], n["field"]) for n in q["not_available"]}
		self.assertTrue({("Statement Entry", "Booking Date"), ("Account", "Account Status")} <= na)
		self.assertTrue(any("unverified" in w for w in q["warnings"]))

	def test_company_isolation_and_permissions(self):
		aud = self.user("iso", "T24 Integration Auditor")
		frappe.get_doc({"doctype": "User Permission", "user": aud, "allow": "Company", "for_value": "Aljedar"}).insert(ignore_permissions=True)
		for fn in (c360.get_accounts_tab, c360.get_movements_tab, c360.get_quality_tab):
			with self.assertRaises(frappe.PermissionError):
				self.as_user(aud, fn, self.c1)
		for who, role in (("s1", "Sales User"), ("s2", "Accounts User")):
			with self.assertRaises(frappe.PermissionError):
				self.as_user(self.user(who, role), c360.get_accounts_tab, self.c1)

	def test_only_read_only_enquiries_are_used(self):
		_, cl = self.fetch([self.stmt("E1", "", "1.00")])
		self.assertTrue(all(call[0] == "%STMT.ENTRY" for call in cl.calls))
		import inspect
		src = inspect.getsource(c360)
		for forbidden in ("ofs_soap", "INPUT", "AUTHORISE", "requests.", "Journal Entry"):
			self.assertNotIn(forbidden, src)
