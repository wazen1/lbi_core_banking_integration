"""Personal KYC profile tests (identity, address, contact): SYNTHETIC (fake client, TEST- connection removed afterwards); not live T24 results."""
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration.dwh import customer360 as c360
from lbi_core_banking_integration.dwh import extract as x
from lbi_core_banking_integration.dwh import quality as q
from lbi_core_banking_integration.t24.client import T24Error
from lbi_core_banking_integration.tests import test_dwh_phase11 as base
from lbi_core_banking_integration.tests.test_dwh_phase11 import CONN, CUST_HDR, Fake, cust, table
from lbi_core_banking_integration.tests.test_phase1 import make_settings


def scv(**pairs):
	return ",".join(f'"{k.replace("_", " ")}"\t"{v}"' for k, v in pairs.items())


IDENT = scv(**{"Client": "C1", "Full Name": "Full Name C1", "Gender": "FEMALE", "Date of Birth": "1985-02-03", "Age": "41", "Maritial Status": "MARRIED", "No of Dependents": "2", "Target": "T", "Client Status": "Active"})
ADDR = scv(**{"Customer": "C1", "Street": "1 Test Street", "Building Name": "Tower", "Building No": "7", "Town/City": "Tripoli", "Post Code": "12345", "Country": "LY", "Residence Phone No": "0912345678",
	"Mobile Number": "0922222222", "Email": "c1@example.com", "Communication Type": "Phone", "Internet Banking ?": "Y"})


class TestKycProfile(IntegrationTestCase):
	user, as_user, run_ = base.TestDWH.user, base.TestDWH.as_user, base.TestDWH.run_

	def clean(self):
		for dt in ("T24 Customer KYC Profile", "T24 KYC Authorization"):
			frappe.db.delete(dt, {"connection": ["like", "TEST-%"]})
		frappe.db.delete("T24 Customer Document", {"connection": ["like", "TEST-%"]})
		base.TestDWH.clean(self)

	def setUp(self):
		self.clean()
		self.s = make_settings()
		run = self.run_(client=Fake({"%CUSTOMER": table(CUST_HDR, cust("C1"))}))
		x.extract_customers(run, ["1116..."], enrich=False)
		run.finish()
		self.c1 = frappe.db.get_value("T24 Customer", {"customer_id": "C1", "connection": CONN})

	def tearDown(self):
		frappe.set_user("Administrator")
		self.clean()

	def authorize(self, identity=0, address=0, contact=0):
		frappe.get_doc({"doctype": "T24 KYC Authorization", "connection": CONN, "allow_identity": identity, "allow_address": address, "allow_contact": contact,
			"authorized_by": "Administrator", "note": "test authorization"}).insert()

	def client(self):
		return Fake({("CUST.BASIC.SCV.PVT", "@ID:EQ=C1"): IDENT, ("CUSTOMER.ADDRESS.SCV", "@ID:EQ=C1"): ADDR})

	def fetch(self, cl=None, who=None):
		cl = cl or self.client()
		with mock.patch("lbi_core_banking_integration.dwh.extract.get_client", return_value=cl), mock.patch.object(x, "THROTTLE_SECONDS", 0):
			if who:
				frappe.set_user(self.user(who, "T24 Integration Auditor"))
			try:
				return c360.fetch_kyc(self.c1), cl
			finally:
				frappe.set_user("Administrator")

	def items(self, who=None):
		d = self.as_user(self.user(who, "T24 Integration Auditor"), c360.get_summary_tab, self.c1) if who else c360.get_summary_tab(self.c1)
		return {i["item"]: i for i in d["kyc"]["items"]}

	def test_nothing_personal_is_fetched_without_authorization(self):
		res, cl = self.fetch()
		self.assertFalse(res["profile"]["ok"])
		self.assertIn("No personal KYC group", res["profile"]["message"])
		self.assertNotIn("CUST.BASIC.SCV.PVT", [c[0] for c in cl.calls])
		self.assertNotIn("CUSTOMER.ADDRESS.SCV", [c[0] for c in cl.calls])
		self.assertEqual(frappe.db.count("T24 Customer KYC Profile", {"connection": CONN}), 0)
		with self.assertRaises(x.StopExtraction):
			x.extract_kyc_profile(self.run_("DWH KYC"), ["C1"])

	def test_each_group_is_fetched_and_stored_only_when_authorized(self):
		self.authorize(identity=1)
		res, cl = self.fetch()
		self.assertTrue(res["profile"]["ok"])
		self.assertEqual([c[0] for c in cl.calls if c[0] != "%CUST.DOCUMENT"], ["CUST.BASIC.SCV.PVT"])
		p = frappe.get_doc("T24 Customer KYC Profile", {"customer_id": "C1", "connection": CONN})
		self.assertEqual((p.gender, p.date_of_birth, p.age, p.marital_status, p.dependents, p.groups_fetched), ("FEMALE", "1985-02-03", "41", "MARRIED", "2", "identity"))
		self.assertFalse(p.street or p.email or p.mobile)  # address and contact were not authorized
		frappe.db.set_value("T24 KYC Authorization", {"connection": CONN}, {"allow_address": 1, "allow_contact": 0})
		res, cl = self.fetch()
		p.reload()
		self.assertEqual((p.street, p.city, p.post_code, p.country, p.groups_fetched), ("1 Test Street", "Tripoli", "12345", "LY", "address, identity"))
		self.assertFalse(p.email or p.mobile or p.residence_phone)  # contact still not authorized, even though the enquiry returns it
		frappe.db.set_value("T24 KYC Authorization", {"connection": CONN}, "allow_contact", 1)
		self.fetch()
		p.reload()
		self.assertEqual((p.mobile, p.email, p.residence_phone, p.communication_type, p.internet_banking), ("0922222222", "c1@example.com", "0912345678", "Phone", "Y"))
		self.assertEqual(frappe.db.count("T24 Customer KYC Profile", {"connection": CONN}), 1)  # one record per customer

	def test_values_t24_now_returns_empty_replace_the_stored_ones(self):
		self.authorize(1, 1, 1)
		self.fetch()
		cl = Fake({("CUST.BASIC.SCV.PVT", "@ID:EQ=C1"): scv(**{"Client": "C1", "Gender": "", "Age": ""}), ("CUSTOMER.ADDRESS.SCV", "@ID:EQ=C1"): scv(**{"Customer": "C1", "Street": "", "Email": ""})})
		self.fetch(cl)
		p = frappe.get_doc("T24 Customer KYC Profile", {"customer_id": "C1", "connection": CONN})
		self.assertFalse(p.gender or p.age or p.street or p.email)

	def test_kyc_items_statuses_and_masking(self):
		it = self.items()
		for label in ("Date of birth", "Street", "Mobile"):
			self.assertEqual(it[label]["status"], "Excluded by policy")
		self.authorize(1, 1, 1)
		it = self.items()
		self.assertEqual(it["Date of birth"]["status"], "Not yet fetched")  # authorized but not fetched: never "empty"
		self.fetch()
		full = self.items()
		self.assertEqual((full["Date of birth"]["status"], full["Date of birth"]["value"], full["Email"]["value"], full["Street"]["value"]), ("Available", "1985-02-03", "c1@example.com", "1 Test Street"))
		self.assertEqual(full["Fax"]["status"], "Returned but empty")
		masked = self.items(who="aud")
		for label in ("Date of birth", "Gender", "Street", "Mobile", "Email", "Residence phone"):
			self.assertEqual(masked[label]["status"], "Restricted", label)
			self.assertIsNone(masked[label]["value"])
		blob = str(self.as_user(self.user("aud", "T24 Integration Auditor"), c360.get_summary_tab, self.c1))
		for secret in ("1985-02-03", "c1@example.com", "0922222222", "1 Test Street", "FEMALE", "Full Name C1"):
			self.assertNotIn(secret, blob)
		self.assertTrue(any(g["title"] == "Contact channels" for g in c360.get_summary_tab(self.c1)["kyc"]["groups"]))

	def test_fetch_is_restricted_read_only_and_reports_failures(self):
		self.authorize(1, 1, 1)
		with self.assertRaises(frappe.PermissionError):
			self.fetch(who="aud2")
		res, cl = self.fetch(Fake(error=T24Error("Cannot connect")))
		self.assertFalse(res["profile"]["ok"])
		self.assertEqual(frappe.db.count("T24 Customer KYC Profile", {"connection": CONN}), 0)
		_, cl = self.fetch()
		self.assertTrue(all(c[0] in ("CUST.BASIC.SCV.PVT", "CUSTOMER.ADDRESS.SCV", "%CUST.DOCUMENT") for c in cl.calls))

	def test_personal_records_are_restricted_and_never_exported(self):
		self.authorize(1, 1, 1)
		self.fetch()
		mgr, aud, mk = self.user("m", "Accounts Manager"), self.user("a", "T24 Integration Auditor"), self.user("k", "T24 Posting Maker")
		self.assertTrue(frappe.has_permission("T24 Customer KYC Profile", "read", user=mgr))
		for u in (aud, mk):
			self.assertFalse(frappe.has_permission("T24 Customer KYC Profile", "read", user=u))
		self.assertFalse(frappe.has_permission("T24 Customer KYC Profile", "export", user=mgr))
		self.assertFalse(frappe.has_permission("T24 Customer KYC Profile", "write", user=mgr))
		self.assertFalse(any(p.get("export") for p in frappe.get_meta("T24 Customer KYC Profile").permissions))
		self.assertFalse(frappe.has_permission("T24 KYC Authorization", "write", user=mgr))
		self.assertTrue(frappe.has_permission("T24 KYC Authorization", "write", user="Administrator"))

	def test_completeness_rows_for_the_kyc_profile(self):
		comp = {c["field"]: c for c in q.completeness(CONN) if c["entity"] == "KYC Profile"}
		self.assertNotEqual(comp["Date of birth"]["status"], "Verified and available")  # nothing stored for this connection yet
		self.assertFalse(comp["Date of birth"]["completeness_percent"])
		self.authorize(1, 1, 1)
		self.fetch()
		comp = {c["field"]: c for c in q.completeness(CONN) if c["entity"] == "KYC Profile"}
		self.assertEqual(comp["Date of birth"]["status"], "Verified and available")
		self.assertEqual(comp["Date of birth"]["completeness_percent"], 100.0)
