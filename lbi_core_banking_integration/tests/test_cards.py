"""Bank card tests: SYNTHETIC (fake client, TEST- connection removed afterwards); not live T24 results."""
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration.dwh import customer360 as c360
from lbi_core_banking_integration.dwh import extract as x
from lbi_core_banking_integration.dwh import quality as q
from lbi_core_banking_integration.dwh import reports as r
from lbi_core_banking_integration.t24.client import T24Error
from lbi_core_banking_integration.tests import test_dwh_phase11 as base
from lbi_core_banking_integration.tests.test_dwh_phase11 import ACC_HDR, CONN, CUST_HDR, STMT_HDR, Fake, Q, acct, cust, table
from lbi_core_banking_integration.tests.test_phase1 import make_settings

CARD_HDR = ',@ID::@ID/CARD.STATUS::CARD.STATUS/ACCOUNT::ACCOUNT/CURRENCY::CURRENCY'
REF_HDR = ',@ID::@ID/DESCRIPTION::DESCRIPTION'
PAN = "4346554412349999"
CARD_ID = f"VISA.{PAN}"


class TestCards(IntegrationTestCase):
	user, as_user, run_ = base.TestDWH.user, base.TestDWH.as_user, base.TestDWH.run_
	clean = base.TestDWH.clean

	def setUp(self):
		self.clean()
		frappe.db.delete("T24 Card", {"connection": ["like", "TEST-%"]})
		self.s = make_settings()
		run = self.run_(client=Fake({"%CUSTOMER": table(CUST_HDR, cust("C1"))}))
		x.extract_customers(run, ["1116..."], enrich=False)
		run.finish()
		run = self.run_("DWH Accounts", client=Fake({("%ACCOUNT", "CUSTOMER:EQ=C1"): table(ACC_HDR, acct("A1"), acct("A2", ccy="EUR"))}))
		x.extract_customer_accounts(run, ["C1"])
		run.finish()
		run = self.run_("DWH Reference", client=Fake({"%CARD.TYPE": table(REF_HDR, Q("VISA", "Visa"), Q("MAST", "Master")), "%CARD.STATUS": table(',@ID::@ID/CRD.STS.DES::CRD.STS.DES', Q("90", "CARD.ISSUED"), Q("97", "BLOCKED"))}))
		x.extract_reference(run, ("Card Type", "Card Status"))
		run.finish()
		self.c1 = frappe.db.get_value("T24 Customer", {"customer_id": "C1", "connection": CONN})

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.delete("T24 Card", {"connection": ["like", "TEST-%"]})
		self.clean()

	def client(self, rows=None):
		return Fake({("%CARD.ISSUE", "ACCOUNT:EQ=A1"): table(CARD_HDR, *(rows if rows is not None else [Q(CARD_ID, "90", "A1", "USD")])), ("%CARD.ISSUE", "ACCOUNT:EQ=A2"): table(CARD_HDR)})

	def extract(self, cl=None):
		run = self.run_("DWH Cards", client=cl or self.client())
		n = x.extract_cards(run, ["A1", "A2"])
		run.finish()
		return n, run

	def fetch(self, cl, who=None):
		with mock.patch("lbi_core_banking_integration.dwh.extract.get_client", return_value=cl), mock.patch.object(x, "THROTTLE_SECONDS", 0):
			frappe.set_user(self.user(who, "T24 Integration Auditor") if who else "Administrator")
			try:
				return c360.fetch_cards(self.c1)
			finally:
				frappe.set_user("Administrator")

	def test_mask_pan(self):
		self.assertEqual(x.mask_pan(CARD_ID), "VISA.434655******9999")
		self.assertEqual(x.mask_pan(f"ref {PAN} and 5555444433332222"), "ref 434655******9999 and 555544******2222")
		self.assertEqual(x.mask_pan("FT22109F8HV3"), "FT22109F8HV3")  # ordinary references are untouched
		self.assertEqual(x.mask_pan("123456789012"), "123456789012")  # 12 digits is not a card number
		self.assertIsNone(x.mask_pan(None))

	def test_card_extraction_masks_hashes_and_links_through_the_account(self):
		n, run = self.extract()
		self.assertEqual(n, 1)
		self.assertEqual(run.client.calls, [("%CARD.ISSUE", "ACCOUNT:EQ=A1"), ("%CARD.ISSUE", "ACCOUNT:EQ=A2")])  # only the verified criterion
		c = frappe.get_doc("T24 Card", {"connection": CONN})
		self.assertEqual((c.masked_card, c.card_type, c.card_type_name, c.status_code, c.status_description, c.account_number, c.currency, c.customer_id),
			("VISA.434655******9999", "VISA", "Visa", "90", "CARD.ISSUED", "A1", "USD", "C1"))
		self.assertTrue(c.card_key.startswith("sha256:") and c.sync_log == run.log.name and c.source_enquiry == "%CARD.ISSUE" and c.retrieved_on)
		for table_name in ("tabT24 Card", "tabT24 Data Source", "tabT24 Sync Log", "tabT24 Statement Entry"):  # the full number is stored nowhere
			rows = frappe.db.sql(f"select * from `{table_name}`", as_dict=True)
			self.assertFalse(any(PAN in str(v) for row in rows for v in row.values()), table_name)
		n2, _ = self.extract()
		self.assertEqual((n2, frappe.db.count("T24 Card", {"connection": CONN})), (0, 1))  # idempotent
		self.assertEqual(frappe.db.get_value("T24 Account", {"account_number": "A2", "connection": CONN}, "ownership_status"), "Verified Customer")

	def test_status_change_updates_the_same_card(self):
		self.extract()
		self.extract(self.client([Q(CARD_ID, "97", "A1", "USD")]))
		c = frappe.get_all("T24 Card", filters={"connection": CONN}, fields=["status_code", "status_description"])
		self.assertEqual([(x_.status_code, x_.status_description) for x_ in c], [("97", "BLOCKED")])

	def test_invalid_account_and_failure_handling(self):
		with self.assertRaises(x.StopExtraction):
			x.extract_cards(self.run_("DWH Cards"), ["A1;"])
		cl = Fake(error=T24Error("Cannot connect to the T24 host"))
		res = self.fetch(cl)
		self.assertFalse(res["ok"])
		self.assertEqual(res["cards_returned"], 0)
		self.assertEqual(frappe.db.count("T24 Card", {"connection": CONN}), 0)

	def test_statement_references_are_masked_when_stored(self):
		row = Q("E1.01", "A1", "-100.00", "1.0", "USD", "", "19 APR 2022", f"VISA.{PAN}", "176", "", "")
		run = self.run_("DWH Statements", client=Fake({"%STMT.ENTRY": table(STMT_HDR, row)}))
		x.extract_statements(run, ["A1"], "20220101", "20221231")
		run.finish()
		self.assertEqual(frappe.db.get_value("T24 Statement Entry", {"entry_id": "E1.01"}, "trans_reference"), "VISA.434655******9999")

	def test_customer_360_accounts_tab_shows_cards_and_coverage(self):
		d = c360.get_accounts_tab(self.c1)
		self.assertEqual((d["cards"], d["cards_checked_accounts"], d["cards_total_accounts"]), ([], 0, 2))
		res = self.fetch(self.client())
		self.assertEqual((res["ok"], res["accounts_queried"], res["cards_returned"], res["new"]), (True, 2, 1, 1))
		d = c360.get_accounts_tab(self.c1)
		self.assertEqual(len(d["cards"]), 1)
		card = d["cards"][0]
		self.assertEqual((card["card"], card["type"], card["status"], card["account"], card["currency"]), ("VISA.434655******9999", "Visa", "CARD.ISSUED (90)", "A1", "USD"))
		self.assertEqual((d["cards_checked_accounts"], d["cards_total_accounts"]), (2, 2))
		self.assertIn("not available", d["card_note"])
		self.assertNotIn(PAN, str(d))
		aud = self.as_user(self.user("aud", "T24 Integration Auditor"), c360.get_accounts_tab, self.c1)
		self.assertFalse(aud["can_fetch_cards"])
		self.assertNotEqual(aud["cards"][0]["account"], "A1")
		self.assertTrue(aud["cards"][0]["account"].startswith("***"))

	def test_fetch_cards_is_restricted_and_read_only(self):
		for who in ("a1", "a2"):
			with self.assertRaises(frappe.PermissionError):
				self.fetch(self.client(), who=who)
		for role in ("T24 Posting Maker", "Sales User"):
			frappe.set_user(self.user("m" + role[:3], role))
			try:
				with self.assertRaises(frappe.PermissionError):
					c360.fetch_cards(self.c1)
			finally:
				frappe.set_user("Administrator")
		cl = self.client()
		self.fetch(cl)
		self.assertTrue(all(call[0] == "%CARD.ISSUE" for call in cl.calls))

	def test_completeness_and_report(self):
		self.extract()
		comp = {(c["entity"], c["field"]): c for c in q.completeness(CONN)}
		self.assertEqual(comp[("Card", "Card Status")]["status"], "Verified and available")
		self.assertEqual(comp[("Card", "Card Number (masked)")]["completeness_percent"], 100.0)
		for f in ("Expiry Date", "Card Holder Name", "Issue Date", "Card Limits"):
			self.assertEqual(comp[("Card", f)]["status"], "Not returned by the enquiry")
		rows = r.card_directory({"connection": CONN})[1]
		self.assertEqual([(x_["card"], x_["type"], x_["status"], x_["customer"]) for x_ in rows], [("VISA.434655******9999", "Visa", "CARD.ISSUED (90)", "C1")])
		masked = self.as_user(self.user("aud3", "T24 Integration Auditor"), r.card_directory, {"connection": CONN})[1]
		self.assertEqual(masked[0]["customer"], "***C1")
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.user("s3", "Sales User"), r.card_directory, {})
