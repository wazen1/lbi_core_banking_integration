"""Phase 1 tests.

IMPORTANT: no live T24 was available. Anything fed through ``FakeClient`` or
the sample WSDL/response strings below is SYNTHETIC test input that exercises
our own code (parsing, idempotent upsert, mapping, policy). It is NOT evidence
that the integration works against a real T24 server.
"""
import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration.t24 import parsers, sync
from lbi_core_banking_integration.t24.client import T24Client, T24Error
from lbi_core_banking_integration.t24.utils import redact

SAMPLE_WSDL = """<definitions xmlns="http://schemas.xmlsoap.org/wsdl/" xmlns:xs="http://www.w3.org/2001/XMLSchema"
 xmlns:tns="urn:test" xmlns:soap="http://schemas.xmlsoap.org/wsdl/soap/" targetNamespace="urn:test">
<types><xs:schema targetNamespace="urn:test"><xs:element name="processOFS"><xs:complexType><xs:sequence>
<xs:element name="ofsRequest" type="xs:string"/></xs:sequence></xs:complexType></xs:element></xs:schema></types>
<message name="in"><part name="p" element="tns:processOFS"/></message>
<portType name="pt"><operation name="processOFS"><input message="tns:in"/></operation></portType>
<binding name="b" type="tns:pt"><soap:binding/><operation name="processOFS"><soap:operation soapAction="urn:x"/></operation></binding>
</definitions>"""

ENQ = '"ID::Id" "DESCRIPTION::Desc" "CURRENCY::Ccy"\n"1000" "CURRENT ACCOUNTS" "USD"\n"1001" "SAVINGS" "EUR"'


class FakeClient:
	def __init__(self, text):
		self.text = text

	def fetch_rows(self, source):
		return parsers.parse_enquiry_response(self.text)


def make_settings(**kw):
	name = kw.pop("name", "TEST-T24")
	if frappe.db.exists("T24 Connection Settings", name):
		frappe.delete_doc("T24 Connection Settings", name, force=1)
	d = frappe.get_doc({
		"doctype": "T24 Connection Settings", "connection_name": name, "environment": "Test",
		"hostname": "t24.invalid", "port": 8080, "protocol": "HTTP", "approved_isolated_test_environment": 1,
		"integration_method": "SOAP/OFS", "soap_service_path": "/svc", "username": "u", "password": "p", "company_id": "GB0010001",
		"timeout": 2,
		"sync_sources": [{"entity": e, "enquiry_name": "X", "enabled": 1, "max_records": 50, "selection_criteria": "@ID:EQ=1"}
			for e in ("Category", "Account", "Customer")], **kw})
	return d.insert(ignore_permissions=True)


def cleanup():
	"""sync commits its own transaction, so test data must be removed explicitly."""
	for dt in ("T24 Category", "T24 Account", "T24 Customer", "T24 Sync Log"):
		frappe.db.delete(dt, {"connection": ["like", "TEST-%"]})
	frappe.db.delete("T24 Account Mapping", {"t24_account": ["like", "TEST-%"]})
	for n in frappe.get_all("T24 Connection Settings", filters={"connection_name": ["like", "TEST-%"]}, pluck="name"):
		frappe.delete_doc("T24 Connection Settings", n, force=1)
	frappe.db.commit()


class TestPhase1(IntegrationTestCase):
	def setUp(self):
		cleanup()

	def tearDown(self):
		cleanup()

	def test_parser_header_and_mapping(self):
		rows = parsers.parse_enquiry_response(ENQ)
		self.assertEqual(len(rows), 2)
		m = parsers.map_row(rows[0], ["t24_record_id", "description", "currency"], {})
		self.assertEqual(m, {"t24_record_id": "1000", "description": "CURRENT ACCOUNTS", "currency": "USD"})
		m2 = parsers.map_row(rows[1], ["t24_record_id", "description"], {"description": 2})
		self.assertEqual(m2["description"], "EUR")

	def test_parser_json_and_errors(self):
		self.assertEqual(len(parsers.parse_enquiry_response('{"body":[{"ID":"1"},{"ID":"2"}]}')), 2)
		self.assertTrue(parsers.looks_like_error("SECURITY VIOLATION"))
		self.assertFalse(parsers.looks_like_error(ENQ))

	def test_wsdl_processofs_detection(self):
		info = T24Client.parse_wsdl(SAMPLE_WSDL)
		self.assertEqual(info["processOFS"]["params"], ["ofsRequest"])
		self.assertEqual(info["processOFS"]["soap_action"], "urn:x")

	def test_redaction(self):
		out = redact("failed for pw s3cret user bob mail a@b.com acct 1234567890", ("s3cret", "bob"))
		for leak in ("s3cret", "bob", "a@b.com", "1234567890"):
			self.assertNotIn(leak, out)

	def test_http_policy(self):
		with self.assertRaises(frappe.ValidationError):
			make_settings(name="TEST-HTTP", approved_isolated_test_environment=0)
		with self.assertRaises(frappe.ValidationError):
			make_settings(name="TEST-HTTP2", environment="Production")

	def test_password_not_plaintext_and_connection_failure(self):
		s = make_settings()
		self.assertNotEqual(frappe.db.get_value("T24 Connection Settings", s.name, "password"), "p")
		from lbi_core_banking_integration.api import test_connection
		r = test_connection(s.name)  # real attempt to an unresolvable host => must fail cleanly
		self.assertFalse(r["ok"])
		self.assertNotIn("p@", r["message"])
		self.assertEqual(frappe.db.get_value("T24 Connection Settings", s.name, "connection_status"), "Failed")

	def test_sync_idempotent_and_logged(self):
		s = make_settings()
		fc = FakeClient(ENQ)
		l1 = sync.sync_entity(s.name, "Category", client=fc)
		l2 = sync.sync_entity(s.name, "Category", client=fc)
		a, b = (frappe.get_doc("T24 Sync Log", x) for x in (l1, l2))
		self.assertEqual((a.created_records, a.updated_records), (2, 0))
		self.assertEqual((b.created_records, b.updated_records, b.failed_records), (0, 0, 0))
		self.assertEqual(frappe.db.count("T24 Category", {"connection": s.name}), 2)
		fc2 = FakeClient(ENQ.replace("SAVINGS", "SAVINGS V2"))
		l3 = frappe.get_doc("T24 Sync Log", sync.sync_entity(s.name, "Category", client=fc2))
		self.assertEqual(l3.updated_records, 1)
		self.assertEqual(frappe.db.count("T24 Category", {"connection": s.name}), 2)

	def test_unconfigured_entity_fails_clearly(self):
		s = make_settings()
		log = frappe.get_doc("T24 Sync Log", sync.sync_entity(s.name, "Financial Report", client=FakeClient("")))
		self.assertEqual(log.status, "Failed")
		self.assertIn("No enabled sync source", log.error_message)

	def test_readonly_and_mapping(self):
		s = make_settings()
		sync.sync_entity(s.name, "Account", client=FakeClient(ENQ))
		acc = frappe.get_all("T24 Account", filters={"connection": s.name}, pluck="name")[0]
		frappe.flags.in_test = False
		doc = frappe.get_doc("T24 Account", acc)
		doc.description = "tamper"
		with self.assertRaises(frappe.ValidationError):
			doc.save(ignore_permissions=True)
		frappe.flags.in_test = True
		company = frappe.db.get_value("Company", {}, "name")
		used = frappe.get_all("T24 Account Mapping", pluck="erpnext_account")
		erp = frappe.db.get_value("Account", {"company": company, "is_group": 0, "name": ["not in", used or [""]]}, "name")
		if not erp:
			self.skipTest("no ERPNext leaf account available")
		m = frappe.get_doc({"doctype": "T24 Account Mapping", "erpnext_company": company, "erpnext_account": erp, "t24_account": acc}).insert(ignore_permissions=True)
		self.assertIn(m.mapping_status, ("Validated", "Invalid"))
		before = frappe.db.count("Account")
		m.validate_mapping()
		self.assertEqual(before, frappe.db.count("Account"))  # chart of accounts untouched

	def test_customer_sync_privacy_and_dedupe(self):
		s = make_settings()
		txt = '"ID::Id" "CUSTOMER_NAME::N" "EMAIL::E"\n"100100" "Test Cust" "x@y.com"'
		for _i in range(2):
			sync.sync_entity(s.name, "Customer", client=FakeClient(txt))
		rows = frappe.get_all("T24 Customer", filters={"connection": s.name}, fields=["customer_id", "customer_name", "email"])
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0].customer_name, "Test Cust")
		self.assertFalse(rows[0].email)  # contact import not authorized on this profile

	def test_parser_real_t24_layout(self):
		# Layout copied from a real R22 CATEGORY-LIST response (first 2 rows, shortened).
		txt = ',@ID::@ID/Short Name::Short Name,"  1000"\t"Demand Acct    ","  1001"\t"Current Account"'
		rows = parsers.parse_enquiry_response(txt)
		self.assertEqual([(r["id"], r["short_name"]) for r in rows], [("1000", "Demand Acct"), ("1001", "Current Account")])

	# ---- Phase 1.5 (synthetic: no T24 involved)
	def test_no_records_message_is_empty(self):
		txt = ',@ID::Account Id,"No records were found that matched the selection criteria"\n"SSELECT FBNK.ACCOUNT WITH CUSTOMER ="'
		self.assertEqual(parsers.parse_enquiry_response(txt), [])

	def test_customer_field_policy(self):
		s = make_settings()
		self.assertNotIn("email", sync.allowed_customer_fields(s))
		self.assertIn("customer_name", sync.allowed_customer_fields(s))
		s.import_contact_details = 1
		s.append("customer_sync_fields", {"field_name": "email"})
		self.assertEqual(sync.allowed_customer_fields(s), ["email"])
		s.import_contact_details = 0
		self.assertEqual(sync.allowed_customer_fields(s), [])

	def test_account_sync_links_customer_and_dedupes(self):
		s = make_settings()
		cust = FakeClient('"ID::Id" "SHORT.NAME::Name"\n"900001" "Synthetic Cust"')
		sync.sync_entity(s.name, "Customer", client=cust, criteria="@ID:EQ=900001")
		acc = FakeClient('"ID::Id" "CURRENCY::Ccy"\n"A1" "USD"\n"A2" "EUR"')
		for _i in range(2):
			sync.sync_entity(s.name, "Account", client=acc, criteria="CUSTOMER:EQ=900001", extra={"customer_cif": "900001"})
		rows = frappe.get_all("T24 Account", filters={"connection": s.name}, fields=["customer", "customer_cif"])
		self.assertEqual(len(rows), 2)
		self.assertTrue(all(r.customer and r.customer_cif == "900001" for r in rows))

	def test_masking_and_bulk_disabled(self):
		from lbi_core_banking_integration import customers as C
		self.assertEqual(C._mask("1234567890", False), "******7890")
		self.assertEqual(C._mask("1234567890", True), "1234567890")
		s = make_settings()
		with self.assertRaises(frappe.ValidationError):
			C.bulk_customer_sync(s.name)

	def test_cif_validation(self):
		from lbi_core_banking_integration import customers as C
		with self.assertRaises(frappe.ValidationError):
			C._cif("1 OR 1=1")

	# ---- Phase 1.6 (synthetic layouts modelled on real R22 responses; no T24 involved)
	def test_parser_header_layout_and_label_value_layout(self):
		det = 'HEADER="Customer Details"/HEADER="x",@ID::Customer/MNEMONIC::Mnemonic/SHORT.NAME::Name,"    900001","Customer Details","MN   "\t"Some Name  "'
		r = parsers.parse_enquiry_response(det)
		self.assertEqual((r[0]["id"], r[0]["mnemonic"], r[0]["short_name"]), ("900001", "MN", "Some Name"))
		lv = ',,"Client  "\t"900001 ","Full Name"\t"Some Full  "\t"","Gender"\t" ","Target  ","Maritial Status"\t" ","Residence"\t"US "'
		r = parsers.parse_enquiry_response(lv)[0]
		self.assertEqual((r["id"], r["full_name"], r["residence"]), ("900001", "Some Full", "US"))
		self.assertEqual(r["target"], "")  # no standalone value in this sample: left empty, never guessed
		real = ',,"Age"\t"","Target    ","Maritial Status"\t"      ","Corporate Entity  ","Residence"\t"US "'
		self.assertEqual(parsers.parse_enquiry_response(real)[0]["target"], "Corporate Entity")

	def test_unified_refresh_partial_and_no_overwrite_with_empty(self):
		from lbi_core_banking_integration import customers as C
		s = make_settings(name="TEST-REFRESH")
		for ent, q in (("Customer Details", "D"), ("Customer Basic Details", "B")):
			s.append("sync_sources", {"entity": ent, "enabled": 1, "enquiry_name": q, "selection_criteria": "@ID:EQ={cif}", "max_records": 5,
				"column_map": '{"t24_record_id":"Client","full_name":"Full Name"}' if ent == "Customer Basic Details" else None})
		for r in s.sync_sources:
			if r.entity == "Customer":
				r.column_map = '{"customer_name":"short_name"}'
		s.import_contact_details = 1
		s.append("customer_sync_fields", {"field_name": "full_name"})
		s.append("customer_sync_fields", {"field_name": "customer_name"})
		s.save()
		texts = {"X": '"ID::Id" "SHORT.NAME::N"\n"900001" "Nm"',
			"B": ',,"Client "\t"900001 ","Full Name"\t"Full Nm  "'}
		def fake_fetch(self, source):
			if source.enquiry_name == "D":
				raise T24Error("simulated supplementary failure")
			return parsers.parse_enquiry_response(texts[source.enquiry_name if source.enquiry_name in texts else "X"])
		orig = T24Client.fetch_rows
		T24Client.fetch_rows = fake_fetch
		try:
			r = C.sync_customer("900001", s.name, include_accounts=0)
		finally:
			T24Client.fetch_rows = orig
		self.assertEqual(r["status"], "Partial")
		d = frappe.get_doc("T24 Customer", frappe.db.get_value("T24 Customer", {"customer_id": "900001"}))
		self.assertEqual((d.customer_name, d.full_name), ("Nm", "Full Nm"))
		# a later empty value must not wipe the existing one
		texts["B"] = ',,"Client "\t"900001 ","Full Name"\t"   "'
		T24Client.fetch_rows = fake_fetch
		try:
			C.sync_customer("900001", s.name, include_accounts=0)
		finally:
			T24Client.fetch_rows = orig
		self.assertEqual(frappe.db.get_value("T24 Customer", d.name, "full_name"), "Full Nm")

	def test_identifier_mismatch_rejected(self):
		s = make_settings()
		fc = FakeClient('"ID::Id" "SHORT.NAME::N"\n"111" "Wrong Person"')
		log = frappe.get_doc("T24 Sync Log", sync.sync_entity(s.name, "Customer", client=fc, criteria="@ID:EQ=222", extra={"customer_cif": "222"}))
		self.assertEqual(log.failed_records, 1)
		self.assertFalse(frappe.db.exists("T24 Customer", {"customer_id": "111"}))
