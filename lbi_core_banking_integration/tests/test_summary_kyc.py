"""Customer 360 summary and KYC tests: SYNTHETIC (fake client, TEST- connection removed afterwards); not live T24 results."""
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration.dwh import customer360 as c360
from lbi_core_banking_integration.dwh import extract as x
from lbi_core_banking_integration.dwh import quality as q
from lbi_core_banking_integration.tests import test_dwh_phase11 as base
from lbi_core_banking_integration.tests.test_cards import CARD_HDR, CARD_ID
from lbi_core_banking_integration.tests.test_dwh_phase11 import ACC_HDR, CONN, CUST_HDR, STMT_HDR, Fake, Q, acct, cust, table
from lbi_core_banking_integration.tests.test_phase1 import make_settings

DOC_HDR = ',@ID::@ID/REFERENCE.NO::REFERENCE.NO'
REF_HDR = ',@ID::@ID/DESCRIPTION::DESCRIPTION'


class TestSummaryKyc(IntegrationTestCase):
	user, as_user, run_ = base.TestDWH.user, base.TestDWH.as_user, base.TestDWH.run_

	def clean(self):
		frappe.db.delete("T24 Card", {"connection": ["like", "TEST-%"]})
		frappe.db.delete("T24 Customer Document", {"connection": ["like", "TEST-%"]})
		base.TestDWH.clean(self)

	def setUp(self):
		self.clean()
		self.s = make_settings()
		run = self.run_(client=Fake({"%CUSTOMER": table(CUST_HDR, cust("C1"))}))
		x.extract_customers(run, ["1116..."], enrich=False)
		run.finish()
		frappe.db.set_value("T24 Customer", {"customer_id": "C1", "connection": CONN}, {"client_status": "Active", "full_name": "Full Name C1", "customer_since": ""})
		run = self.run_("DWH Accounts", client=Fake({("%ACCOUNT", "CUSTOMER:EQ=C1"): table(ACC_HDR, acct("A1", bal="500.00"), acct("A2", ccy="EUR", bal="20.00"))}))
		x.extract_customer_accounts(run, ["C1"])
		run.finish()
		run = self.run_("DWH Reference", client=Fake({"%DOCUMENT.TYPE": table(REF_HDR, Q("INTRO", "Introductory Document"), Q("MANDATE", "Mandate"))}))
		x.extract_reference(run, ("Document Type",))
		run.finish()
		self.c1 = frappe.db.get_value("T24 Customer", {"customer_id": "C1", "connection": CONN})

	def tearDown(self):
		frappe.set_user("Administrator")
		self.clean()

	def docs_client(self, rows=None):
		return Fake({("%CUST.DOCUMENT", "@ID:LK=C1..."): table(DOC_HDR, *(rows if rows is not None else [Q("C1*INTRO", ""), Q("C1*MANDATE", "REF-SECRET-1"), Q("C12*INTRO", "")]))})

	def fetch_docs(self, cl, who=None):
		with mock.patch("lbi_core_banking_integration.dwh.extract.get_client", return_value=cl), mock.patch.object(x, "THROTTLE_SECONDS", 0):
			frappe.set_user(self.user(who, "T24 Integration Auditor") if who else "Administrator")
			try:
				return c360.fetch_documents(self.c1)
			finally:
				frappe.set_user("Administrator")

	def test_document_inventory_stores_types_only_and_ignores_other_customers(self):
		cl = self.docs_client()
		res = self.fetch_docs(cl)
		self.assertEqual((res["ok"], res["documents"], res["new"]), (True, 3, 2))  # the id of another customer (C12) is not stored
		self.assertEqual(cl.calls, [("%CUST.DOCUMENT", "@ID:LK=C1...")])
		d = {r.document_type: r for r in frappe.get_all("T24 Customer Document", filters={"connection": CONN}, fields=["document_type", "type_description", "has_reference", "customer_id", "sync_log", "source_criteria"])}
		self.assertEqual(set(d), {"INTRO", "MANDATE"})
		self.assertEqual((d["INTRO"].type_description, d["INTRO"].has_reference, d["MANDATE"].has_reference), ("Introductory Document", 0, 1))
		self.assertTrue(d["INTRO"].sync_log and d["INTRO"].source_criteria)
		rows = frappe.db.sql("select * from `tabT24 Customer Document`", as_dict=True)
		self.assertFalse(any("REF-SECRET-1" in str(v) for r in rows for v in r.values()))  # reference values are never stored
		again = self.fetch_docs(self.docs_client())
		self.assertEqual(again["new"], 0)
		self.assertEqual(frappe.db.count("T24 Customer Document", {"connection": CONN}), 2)

	def test_document_fetch_roles_and_failures(self):
		with self.assertRaises(frappe.PermissionError):
			self.fetch_docs(self.docs_client(), who="aud")
		from lbi_core_banking_integration.t24.client import T24Error
		res = self.fetch_docs(Fake(error=T24Error("Cannot connect")))
		self.assertFalse(res["ok"])
		self.assertEqual(frappe.db.count("T24 Customer Document", {"connection": CONN}), 0)
		with self.assertRaises(x.StopExtraction):
			x.extract_documents(self.run_("DWH Documents"), ["C1;"])

	def test_kyc_block_statuses_and_policy(self):
		k = c360.get_summary_tab(self.c1)["kyc"]
		st = {i["item"]: i for i in k["items"]}
		self.assertEqual(st["Customer number"]["status"], "Available")
		self.assertEqual(st["Customer since"]["status"], "Returned but empty")
		self.assertEqual(st["Branch"]["status"], "Not returned by T24")
		for item in ("Date of birth", "Gender", "Marital status", "Number of dependents", "Street", "Mobile", "Email"):
			self.assertEqual(st[item]["status"], "Excluded by policy")
			self.assertIsNone(st[item]["value"])
		self.assertEqual(st["Risk rating"]["status"], "Restricted")
		self.assertEqual(st["KYC documents on file"]["status"], "Not returned by T24")  # not queried yet: never "none on file"
		self.assertIn("authorized", k["note"].lower())
		self.assertEqual(k["authorized"], {"identity": False, "address": False, "contact": False})
		self.fetch_docs(self.docs_client(rows=[]))
		k2 = {i["item"]: i for i in c360.get_summary_tab(self.c1)["kyc"]["items"]}
		self.assertEqual(k2["KYC documents on file"]["status"], "Returned but empty")  # queried, T24 returned none
		self.fetch_docs(self.docs_client())
		k3 = c360.get_summary_tab(self.c1)["kyc"]
		self.assertEqual({d["document_type"] for d in k3["documents"]}, {"INTRO", "MANDATE"})
		self.assertEqual({i["item"]: i for i in k3["items"]}["KYC documents on file"]["value"], "2")
		self.assertTrue(k3["documents_checked"] and 0 < k3["available"] <= k3["with_source"])

	def test_kyc_masking_for_restricted_roles(self):
		full = {i["item"]: i for i in c360.get_summary_tab(self.c1)["kyc"]["items"]}
		self.assertEqual(full["Full name"]["value"], "Full Name C1")
		aud = self.as_user(self.user("aud2", "T24 Integration Auditor"), c360.get_summary_tab, self.c1)
		items = {i["item"]: i for i in aud["kyc"]["items"]}
		self.assertEqual(items["Full name"]["status"], "Restricted")
		self.assertIsNone(items["Full name"]["value"])
		self.assertEqual(items["Customer number"]["value"], "***C1")
		self.assertNotIn("Full Name C1", str(aud))
		self.assertEqual(aud["profile"]["name"], "Restricted")

	def test_summary_balances_per_account_and_charts(self):
		rows = [Q(f"{i}.01", "A1", amt, "1.0", "USD", "", date, "REF", code, "", "") for i, (amt, date, code) in enumerate((("100.00", "10 MAR 2022", "130"), ("-40.00", "11 MAR 2022", "131"), ("5.00", "12 APR 2022", "130")), 1)]
		run = self.run_("DWH Statements", client=Fake({"%STMT.ENTRY": table(STMT_HDR, *rows)}))
		x.extract_statements(run, ["A1"], "20220301", "20220430")
		run.finish()
		run = self.run_("DWH Cards", client=Fake({("%CARD.ISSUE", "ACCOUNT:EQ=A1"): table(CARD_HDR, Q(CARD_ID, "90", "A1", "USD"))}))
		x.extract_cards(run, ["A1"])
		run.finish()
		d = c360.get_summary_tab(self.c1)
		self.assertEqual({(b["currency"], b["balance"]) for b in d["balances"]}, {("USD", "500.00"), ("EUR", "20.00")})  # per account, never added together
		self.assertFalse(any("total" in k for b in d["balances"] for k in b))  # no sum is offered
		self.assertEqual(d["monthly"], {"labels": ["2022-03", "2022-04"], "values": [2, 1]})
		self.assertEqual(d["distribution"], {"Positive as returned": 2, "Negative as returned": 1})  # classification not approved
		self.assertFalse(d["classification_active"])
		self.assertEqual(len(d["recent"]), 3)
		self.assertEqual(d["cards"][0]["card"], "VISA.434655******9999")
		self.assertTrue(d["can_fetch"])
		self.assertNotIn("4346554412349999", str(d))

	def test_summary_permissions_and_isolation(self):
		for who, role in (("s1", "Sales User"), ("s2", "Accounts User"), ("s3", "T24 Posting Maker")):
			with self.assertRaises(frappe.PermissionError):
				self.as_user(self.user(who, role), c360.get_summary_tab, self.c1)
		aud = self.user("iso2", "T24 Integration Auditor")
		frappe.get_doc({"doctype": "User Permission", "user": aud, "allow": "Company", "for_value": "Aljedar"}).insert(ignore_permissions=True)
		with self.assertRaises(frappe.PermissionError):
			self.as_user(aud, c360.get_summary_tab, self.c1)

	def test_completeness_lists_kyc_rows(self):
		self.fetch_docs(self.docs_client())
		comp = {c["field"]: c for c in q.completeness(CONN) if c["entity"] == "Customer"}
		self.assertEqual(comp["KYC Documents (inventory)"]["status"], "Verified and available")
		self.assertEqual(comp["Identity Document Number / Expiry"]["status"], "Not returned by the enquiry")
		self.assertEqual(comp["KYC Review Date / Risk Rating / PEP and Sanctions Flags"]["status"], "Not returned by the enquiry")


class TestCustomerDashboardPage(IntegrationTestCase):
	def test_page_is_registered_with_restricted_roles_and_translation(self):
		page = frappe.get_doc("Page", "customer-dashboard")
		self.assertEqual(sorted(r.role for r in page.roles), ["Accounts Manager", "System Manager", "T24 Integration Auditor", "T24 Integration Manager"])
		ar = open(frappe.get_app_path("lbi_core_banking_integration", "translations", "ar.csv"), encoding="utf-8").read()
		self.assertIn("Customer Dashboard,لوحة العميل", ar)
		js = open(frappe.get_app_path("lbi_core_banking_integration", "lbi_core_banking_integration", "page", "customer_dashboard", "customer_dashboard.js"), encoding="utf-8").read()
		self.assertIn("get_summary_tab", js)  # the page reads the same permission-checked, masked API as the Summary tab
		self.assertIn("prefers-reduced-motion", js)
