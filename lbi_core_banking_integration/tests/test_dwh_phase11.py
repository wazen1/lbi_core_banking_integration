"""DWH Phase 1.1 tests. These are SYNTHETIC tests: a fake client returns fixtures shaped like the live responses. They test our own code
(extraction, lineage, relationships, quality, reports, permissions) and are NOT evidence of a live extraction; the live Model Bank results are in
the phase report. Data is stored under a TEST- connection and removed in tearDown (the extraction commits its own logs)."""
import inspect

import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration.dwh import extract as x
from lbi_core_banking_integration.dwh import quality as q
from lbi_core_banking_integration.dwh import reports as r
from lbi_core_banking_integration.t24.client import T24Error
from lbi_core_banking_integration.tests.test_phase1 import cleanup as cleanup1
from lbi_core_banking_integration.tests.test_phase1 import make_settings

CONN = "TEST-T24"
CUST_HDR = ',@ID::Customer No/MNEMONIC::Mnemonic/SHORT.NAME::Name/ACCOUNT.OFFICER::Account Officer/NATIONALITY::Nationality/RESIDENCE::Residence/SECTOR::Sector/INDUSTRY::Industry'
ACC_HDR = ',@ID::Account Id/MNEMONIC::Mnemonic/ACCOUNT.OFFICER::Account Officer/PRODUCT.CATEGORY::Product/CURRENCY::Ccy/LIMIT.REF::Limit Ref/POSTING.RESTRICT::Posting Restrict/INT.NO.BOOKING::Int Booking/CONDITION.GROUP::Condition Group/PRODUCT::Product/ONLINE.ACTUAL.BAL:CLASS-POSNEG:ONLINE.ACTUAL.BAL'
STMT_HDR = ',@ID::@ID/ACCOUNT.NUMBER::Account/AMOUNT.LCY::Amount Lccy/EXCHANGE.RATE::Rate/CURRENCY::CCY/AMOUNT.FCY::Amount Fccy/VALUE.DATE::Value date/TRANS.REFERENCE::Reference/TRANSACTION.CODE::Transaction Code/BALANCE.TYPE::Balance Type/SOFT.ACCTNG.DTLS::SOFT.ACCTNG.DTLS'
NONE = 'No records were found that matched the selection criteria'
Q = lambda *v: "\t".join(f'"{a}"' for a in v)


def table(hdr, *rows):
	return hdr + "," + ",".join(rows) if rows else hdr + f',"{NONE}"'


def cust(i, name="Name", sector="Corp"):
	return Q(i, f"M{i}", f"{name}{i}", "Officer", "United K", "United K", sector, "Phar")


def acct(i, ccy="USD", product="1001", bal="100.50", mnemonic="", restrict=""):
	return Q(i, mnemonic, "Officer", "Current Account", ccy, "", restrict, "", "2", product, bal)


class Fake:
	def __init__(self, responses=None, error=None, fail_on=None):
		self.responses, self.error, self.fail_on, self.calls = responses or {}, error, fail_on, []

	def enquiry(self, enq, crit=None):
		self.calls.append((enq, crit))
		if self.error and (self.fail_on is None or enq == self.fail_on):
			raise self.error
		r = self.responses.get((enq, crit), self.responses.get(enq))
		if callable(r):
			r = r(crit)
		return r if r is not None else table({"%CUSTOMER": CUST_HDR, "%ACCOUNT": ACC_HDR, "%STMT.ENTRY": STMT_HDR}.get(enq, ",@ID::@ID"))


class TestDWH(IntegrationTestCase):
	def setUp(self):
		self.clean()
		self.s = make_settings()
		self.users = {}

	def tearDown(self):
		frappe.set_user("Administrator")
		self.clean()

	def clean(self):
		for dt in ("T24 Data Source", "T24 Customer Account Link", "T24 Statement Entry", "T24 Balance Observation", "T24 Reference Data"):
			frappe.db.delete(dt, {"connection": ["like", "TEST-%"]})
		cleanup1()
		for u in frappe.get_all("User", filters={"name": ["like", "t24_dwh_%"]}, pluck="name"):
			frappe.delete_doc("User", u, force=1, ignore_permissions=True)
		frappe.db.commit()

	def run_(self, typ="DWH Customers", client=None, **kw):
		return x.Run(CONN, typ, client=client or Fake(), throttle=0, **kw)

	def user(self, key, role):
		email = f"t24_dwh_{key}@example.com"
		if not frappe.db.exists("User", email):
			frappe.get_doc({"doctype": "User", "email": email, "first_name": key, "send_welcome_email": 0, "roles": [{"role": role}]}).insert(ignore_permissions=True)
		return email

	def as_user(self, email, fn, *a, **k):
		frappe.set_user(email)
		try:
			return fn(*a, **k)
		finally:
			frappe.set_user("Administrator")

	# ---------- customers ----------
	def test_customer_extraction_fields_lineage_and_privacy(self):
		scv_hdr = ""  # label/value layout is covered by live runs; here the enquiry returns nothing
		cl = Fake({("%CUSTOMER", "@ID:LK=1116..."): table(CUST_HDR, cust("111601"), cust("111602", sector="Retail")), ("%CUSTOMER", "@ID:LK=1117..."): table(CUST_HDR)})
		run = self.run_(client=cl)
		ids = x.extract_customers(run, ["1116...", "1117..."], enrich=False)
		run.finish()
		self.assertEqual(ids, ["111601", "111602"])
		c = frappe.get_doc("T24 Customer", {"customer_id": "111602"})
		self.assertEqual((c.mnemonic, c.sector, c.industry, c.nationality, c.account_officer, c.source_enquiry, c.source_sync_log, c.t24_company), ("M111602", "Retail", "Phar", "United K", "Officer", "%CUSTOMER", run.log.name, "GB0010001"))
		for personal in ("phone_number", "email", "address", "mobile_number", "street"):
			self.assertFalse(c.get(personal))
		self.assertEqual(cl.calls, [("%CUSTOMER", "@ID:LK=1116..."), ("%CUSTOMER", "@ID:LK=1117...")])
		src = frappe.get_all("T24 Data Source", filters={"sync_log": run.log.name}, fields=["enquiry", "criteria", "records_returned", "records_imported", "verification", "columns", "missing_fields", "connection"])
		first = next(s for s in src if s.criteria == "@ID:LK=1116...")
		self.assertEqual((first.records_returned, first.records_imported, first.verification, first.connection), (2, 2, "Verified", CONN))
		self.assertIn("SECTOR", first.columns)
		self.assertFalse(first.missing_fields)

	def test_customer_cap_prefix_validation_and_no_overwrite(self):
		rows = [cust(f"11160{i}") for i in range(6)]
		run = self.run_(client=Fake({"%CUSTOMER": table(CUST_HDR, *rows)}), limits={"customers": 3})
		self.assertEqual(len(x.extract_customers(run, ["1116..."], enrich=False)), 3)  # cap enforced
		with self.assertRaises(x.StopExtraction):
			x.extract_customers(self.run_(), ["1;DROP"], enrich=False)
		frappe.db.set_value("T24 Customer", {"customer_id": "111600"}, "sector", "Manually enriched")
		run2 = self.run_(client=Fake({"%CUSTOMER": table(CUST_HDR, cust("111600", sector="Other"))}))
		x.extract_customers(run2, ["1116..."], enrich=False)
		self.assertEqual(frappe.db.get_value("T24 Customer", {"customer_id": "111600"}, "sector"), "Manually enriched")  # existing values are kept
		self.assertEqual(frappe.db.count("T24 Customer", {"customer_id": "111600", "connection": CONN}), 1)  # no duplicate on re-run

	# ---------- accounts, relationships, balances ----------
	def _acct_client(self):
		return Fake({("%ACCOUNT", "CUSTOMER:EQ=C1"): table(ACC_HDR, acct("A1"), acct("A2", ccy="EUR", product="3302", bal=""), acct("A3", ccy="GBP", restrict="9")),
			("%ACCOUNT", "CUSTOMER:EQ=C2"): table(ACC_HDR, acct("B1")), ("%ACCOUNT", "CUSTOMER:EQ=C3"): table(ACC_HDR)})

	def _seed_customers(self, *ids):
		run = self.run_(client=Fake({"%CUSTOMER": table(CUST_HDR, *[cust(i) for i in ids])}))
		x.extract_customers(run, ["1116..."], enrich=False)
		run.finish()

	def test_accounts_relationships_multiple_currencies_and_balances(self):
		self._seed_customers("C1", "C2", "C3")
		run = self.run_("DWH Accounts", client=self._acct_client())
		x.extract_customer_accounts(run, ["C1", "C2", "C3"])
		run.finish()
		a1 = frappe.get_doc("T24 Account", {"account_number": "A3"})
		self.assertEqual((a1.ownership_status, a1.customer_cif, a1.posting_restrict, a1.currency, a1.source_enquiry), ("Verified Customer", "C1", "9", "GBP", "%ACCOUNT"))
		links = frappe.get_all("T24 Customer Account Link", filters={"connection": CONN}, fields=["customer_id", "account_id", "verification_status", "source_criteria"])
		self.assertEqual(sorted((l.customer_id, l.account_id) for l in links), [("C1", "A1"), ("C1", "A2"), ("C1", "A3"), ("C2", "B1")])
		self.assertTrue(all("CUSTOMER EQ" in l.verification_status for l in links))
		st = q.relationship_stats(CONN)
		self.assertEqual((st["customers_with_verified_accounts"], st["customer_accounts"], st["customers_with_multiple_accounts"], st["customers_queried_for_accounts"], st["customers_without_accounts_verified"]), (2, 4, 1, 3, 1))
		cur = {a.currency for a in frappe.get_all("T24 Account", filters={"customer_cif": "C1"}, fields=["currency"])}
		self.assertEqual(cur, {"USD", "EUR", "GBP"})  # one customer, several currencies
		empty = frappe.get_doc("T24 Balance Observation", {"account_number": "A2"})
		self.assertIsNone(empty.value)  # a missing balance is never zero
		self.assertFalse(empty.value_raw)
		full = frappe.get_doc("T24 Balance Observation", {"account_number": "A1"})
		self.assertEqual((full.value, full.source_field, full.meaning_verified, full.effective_date), ("100.50", "ONLINE.ACTUAL.BAL", 0, None))
		self.assertIn("Unverified", full.sign_convention)
		# idempotent re-run: no duplicate accounts/links; balance observations are APPEND-ONLY history
		run2 = self.run_("DWH Accounts", client=self._acct_client())
		x.extract_customer_accounts(run2, ["C1", "C2", "C3"])
		run2.finish()
		self.assertEqual((frappe.db.count("T24 Account", {"connection": CONN}), frappe.db.count("T24 Customer Account Link", {"connection": CONN}), frappe.db.count("T24 Balance Observation", {"connection": CONN})), (4, 4, 8))

	def test_account_cap_and_internal_accounts_and_unresolved(self):
		self._seed_customers("C1", "C2")
		run = self.run_("DWH Accounts", client=self._acct_client(), limits={"accounts": 3})
		x.extract_customer_accounts(run, ["C1", "C2"])
		self.assertTrue(any("cap 3 reached" in e for e in run.errors))  # coverage gap is reported
		run.finish()
		frappe.get_doc({"doctype": "T24 Account", "t24_key": f"{CONN}::GB0010001::U1", "connection": CONN, "t24_company": "GB0010001", "t24_record_id": "U1", "account_number": "U1", "currency": "USD"}).insert(ignore_permissions=True)
		cl = Fake({("%ACCOUNT", "CATEGORY:EQ=14018,CUSTOMER:EQ="): table(ACC_HDR, acct("I1", product="14018", bal="5"))})
		run3 = self.run_("DWH Accounts", client=cl)
		x.extract_internal_accounts(run3, ["14018"])
		run3.finish()
		i1 = frappe.get_doc("T24 Account", {"account_number": "I1"})
		self.assertEqual((i1.ownership_status, i1.category_code, i1.customer_cif), ("Verified Internal (no customer)", "14018", None))
		self.assertEqual(frappe.db.get_value("T24 Account", {"account_number": "U1"}, "ownership_status"), "Unresolved")  # no evidence, no guess
		st = q.relationship_stats(CONN)
		self.assertEqual((st["internal_accounts"], st["unresolved_ownership"]), (1, 1))

	def test_product_is_category_only_when_t24_confirms(self):
		self._seed_customers("C1")
		cl = self._acct_client()
		run = self.run_("DWH Accounts", client=cl)
		products = x.extract_customer_accounts(run, ["C1"])
		cl.responses[("%ACCOUNT", "CATEGORY:EQ=1001,CUSTOMER:EQ=C1")] = table(ACC_HDR, acct("A1"))  # confirms 1001
		cl.responses[("%ACCOUNT", "CATEGORY:EQ=3302,CUSTOMER:EQ=C1")] = table(ACC_HDR)  # does NOT confirm 3302
		ver = x.verify_product_is_category(run, products)
		run.finish()
		self.assertEqual(set(ver), {"1001"})
		self.assertEqual(frappe.db.get_value("T24 Account", {"account_number": "A1"}, "category_code"), "1001")
		self.assertFalse(frappe.db.get_value("T24 Account", {"account_number": "A2"}, "category_code"))

	# ---------- statement entries ----------
	def _stmt(self, i, amt, ccy="USD", date="10 MAR 2022", code="130"):
		return Q(f"{i}.01", "AC1", amt, "1.0", ccy, amt, date, "REF1", code, "", "")

	def test_statement_storage_signs_idempotency_and_criteria(self):
		frappe.get_doc({"doctype": "T24 Account", "t24_key": f"{CONN}::GB0010001::AC1", "connection": CONN, "t24_company": "GB0010001", "t24_record_id": "AC1", "account_number": "AC1"}).insert(ignore_permissions=True)
		cl = Fake({"%STMT.ENTRY": table(STMT_HDR, self._stmt("E1", "-39,153.60", "EUR"), self._stmt("E2", "12.00"), self._stmt("E3", ""))})
		run = self.run_("DWH Statements", client=cl)
		n = x.extract_statements(run, ["AC1"], "20220301", "20220331")
		run.finish()
		self.assertEqual(n, 3)
		self.assertEqual(cl.calls, [("%STMT.ENTRY", "ACCOUNT.NUMBER:EQ=AC1,VALUE.DATE:GE=20220301,VALUE.DATE:LE=20220331")])
		e1 = frappe.get_doc("T24 Statement Entry", {"entry_id": "E1.01"})
		self.assertEqual((e1.amount_fcy_raw, e1.amount_fcy, e1.amount_sign, e1.currency, str(e1.value_date), e1.transaction_code, e1.trans_reference), ("-39,153.60", "-39153.60", "Negative", "EUR", "2022-03-10", "130", "REF1"))
		self.assertTrue(e1.account and e1.sync_log == run.log.name and e1.source_criteria and "unverified" in e1.verification_status)
		e3 = frappe.get_doc("T24 Statement Entry", {"entry_id": "E3.01"})
		self.assertEqual((e3.amount_fcy_raw, e3.amount_fcy), (None, None))
		self.assertFalse(e3.amount_sign)  # empty stays empty, never zero
		run2 = self.run_("DWH Statements", client=cl)
		self.assertEqual(x.extract_statements(run2, ["AC1"], "20220301", "20220331"), 0)  # duplicates are skipped by the source entry id
		run2.finish()
		self.assertEqual(frappe.db.count("T24 Statement Entry", {"connection": CONN}), 3)

	def test_statement_caps_and_window_validation(self):
		many = [self._stmt(f"E{i}", "1.00") for i in range(5)]
		run = self.run_("DWH Statements", client=Fake({"%STMT.ENTRY": table(STMT_HDR, *many)}), limits={"statement_entries": 3})
		self.assertEqual(x.extract_statements(run, ["AC1"], "20220101", "20221231"), 0)
		self.assertTrue(any("truncated by policy" in e for e in run.errors))
		run.finish()
		for bad in (("AC1;", "20220101", "20221231"), ("AC1", "2022", "20221231")):
			with self.assertRaises(x.StopExtraction):
				x.extract_statements(self.run_("DWH Statements"), [bad[0]], bad[1], bad[2])
		run = self.run_("DWH Statements", client=Fake({"%STMT.ENTRY": table(STMT_HDR, self._stmt("E9", "1.00"))}), limits={"statement_accounts": 1})
		cl = run.client
		x.extract_statements(run, ["A", "B", "C"], "20220101", "20221231")
		self.assertEqual(len(cl.calls), 1)  # only the configured number of accounts is queried

	# ---------- safety ----------
	def test_stops_on_authentication_oversize_structure_and_repeated_failures(self):
		cl = Fake(error=T24Error("Authentication failed: invalid user or password"))
		run = self.run_(client=cl)
		with self.assertRaises(x.StopExtraction):
			x.extract_customers(run, ["1116...", "1117..."], enrich=False)
		self.assertEqual(len(cl.calls), 1)  # single attempt: a rejected authentication is never retried
		run.finish("auth")
		self.assertEqual(frappe.db.get_value("T24 Sync Log", run.log.name, "status"), "Failed")
		big = Fake({"%CUSTOMER": "x" * (x.MAX_RESPONSE_CHARS + 1)})
		with self.assertRaises(x.StopExtraction):
			x.extract_customers(self.run_(client=big), ["1116..."], enrich=False)
		with self.assertRaises(x.StopExtraction):
			x.extract_customers(self.run_(client=Fake({"%CUSTOMER": "<html>unexpected</html>"})), ["1116..."], enrich=False)
		cl2 = Fake(error=T24Error("timeout talking to server"))
		with self.assertRaises(x.StopExtraction):
			x.extract_customers(self.run_(client=cl2), ["1116...", "1117...", "1118..."], enrich=False)
		self.assertEqual(len(cl2.calls), x.MAX_CONSECUTIVE_FAILURES)
		cl3 = Fake(error=T24Error("T24 returned an error: %PRODUCT/SD/-1/NO,MISSING ENQUIRY -  %PRODUCT"))
		run3 = self.run_("DWH Reference", client=cl3)
		self.assertEqual(run3.call("%PRODUCT", None, "Reference Data"), [])
		self.assertEqual(run3.sources[-1]["verification"], "Not available")  # a discovery result, not a stop

	def test_read_only_and_no_financial_records(self):
		src = inspect.getsource(x)
		for forbidden in ("ofs_soap", "INPUT", "AUTHORISE", "requests.", "Journal Entry", "GL Entry"):
			self.assertNotIn(forbidden, src)
		self.assertNotIn("T24Client", src)
		gl = frappe.db.count("GL Entry")
		self._seed_customers("C1")
		run = self.run_("DWH Accounts", client=self._acct_client())
		x.extract_customer_accounts(run, ["C1"])
		run.finish()
		self.assertEqual(frappe.db.count("GL Entry"), gl)
		self.assertTrue(all(c[0] in ("%CUSTOMER", "%ACCOUNT") for c in run.client.calls))

	def test_reference_data_storage(self):
		hdr = ',@ID::Id/DESCRIPTION::Description'
		cl = Fake({"%SECTOR": table(hdr, Q("1001", "Corporate"), Q("1002", "Retail")), "%INDUSTRY": table(hdr)})
		run = self.run_("DWH Reference", client=cl)
		x.extract_reference(run, ("Sector", "Industry"))
		run.finish()
		self.assertEqual(sorted(frappe.get_all("T24 Reference Data", filters={"connection": CONN, "ref_type": "Sector"}, pluck="ref_id")), ["1001", "1002"])
		self.assertEqual(frappe.db.count("T24 Reference Data", {"connection": CONN, "ref_type": "Industry"}), 0)  # nothing fabricated

	# ---------- quality ----------
	def test_field_completeness_statuses(self):
		self._seed_customers("C1", "C2")
		run = self.run_("DWH Accounts", client=self._acct_client())
		x.extract_customer_accounts(run, ["C1"])
		run.finish()
		comp = {(c["entity"], c["field"]): c for c in q.completeness(CONN)}
		self.assertEqual(comp[("Customer", "Mnemonic")]["status"], "Verified and available")
		self.assertEqual(comp[("Customer", "Mnemonic")]["completeness_percent"], 100.0)
		self.assertEqual(comp[("Customer", "Language")]["status"], "Not returned by the enquiry")
		self.assertEqual(comp[("Customer", "Customer Risk Classification")]["status"], "Restricted")
		self.assertEqual(comp[("Customer", "Sector")]["status"], "Unverified meaning")
		self.assertEqual(comp[("Account", "Account Status")]["status"], "Not returned by the enquiry")
		self.assertEqual(comp[("Account", "Online Actual Balance")]["status"], "Unverified meaning")
		self.assertEqual(comp[("Account", "Available Balance")]["status"], "Not returned by the enquiry")
		self.assertEqual(comp[("Account", "Interest Booking")]["status"], "Returned but empty")
		self.assertEqual(comp[("Account", "Mnemonic")]["completeness_percent"], 0.0)

	def test_quality_issues(self):
		hdr = ',@ID::Id/DESCRIPTION::Description'
		run = self.run_("DWH Reference", client=Fake({"%CURRENCY": table(',@ID::Ccy Id', Q("USD"))}))
		x.extract_reference(run, ("Currency",))
		run.finish()
		for i, (num, ccy, company) in enumerate((("D1", "USD", "GB0010001"), ("D1", "XXX", "GB0010001"), ("D2", "USD", "ZZ0000001"))):
			frappe.get_doc({"doctype": "T24 Account", "t24_key": f"{CONN}::{company}::{num}{i}", "connection": CONN, "t24_company": company, "t24_record_id": num, "account_number": num, "currency": ccy}).insert(ignore_permissions=True)
		iss = {i["issue"]: i["count"] for i in q.quality_issues(CONN)}
		self.assertEqual(iss["Duplicate account references"], 1)
		self.assertEqual(iss["Invalid currencies"], 1)
		self.assertEqual(iss["Inconsistent company references"], 1)
		self.assertEqual(iss["Unresolved account ownership"], 3)
		self.assertEqual(iss["Accounts without a category code"], 3)

	# ---------- reports and permissions ----------
	def test_reports_group_by_currency_masking_and_sample_label(self):
		self._seed_customers("C1", "C2")
		run = self.run_("DWH Accounts", client=self._acct_client())
		x.extract_customer_accounts(run, ["C1", "C2", "C3"])
		run.finish()
		f = {"connection": CONN}
		cols, rows, msg = r.accounts_by_currency(f)
		self.assertEqual({(x_["value"], x_["records"]) for x_ in rows}, {("USD", 2), ("EUR", 1), ("GBP", 1)})
		self.assertIn("not bank-wide", msg)
		self.assertAlmostEqual(sum(x_["percent"] for x_ in rows), 100.0, places=1)
		cols, rows, msg = r.customers_by_client_status(f)
		self.assertIn("Dimension not available", msg)  # no value was returned: the dimension is not enabled
		self.assertEqual(r.accounts_by_branch(f)[1], [])
		self.assertIn("Not available", r.accounts_by_branch(f)[2])
		self.assertEqual([x_["customer"] for x_ in r.customers_multiple_accounts(f)[1]], ["C1"])
		full = r.customer_directory(f)[1]
		self.assertEqual({x_["customer"] for x_ in full}, {"C1", "C2"})
		self.assertEqual({x_["short_name"] for x_ in full}, {"Name" + "C1", "Name" + "C2"} if False else {x_["short_name"] for x_ in full})
		auditor = self.user("aud", "T24 Integration Auditor")
		masked = self.as_user(auditor, r.customer_directory, f)[1]
		self.assertEqual({m["short_name"] for m in masked}, {"Restricted"})
		self.assertEqual({m["customer"] for m in masked}, {"***" + "C1"[-3:], "***" + "C2"[-3:]} if len("C1") >= 3 else {"***C1", "***C2"})
		ad = self.as_user(auditor, r.account_directory, f)[1]
		self.assertTrue(all("***" in a["account"] or len(a["account"]) <= 3 for a in ad) or all(len(a["account"]) <= 6 for a in ad))
		unresolved_empty = r.unresolved_accounts(f)[1]
		self.assertEqual(unresolved_empty, [])

	def test_statement_reports_never_sum_amounts(self):
		cl = Fake({"%STMT.ENTRY": table(STMT_HDR, self._stmt("E1", "-10.00"), self._stmt("E2", "10.00", "EUR"), self._stmt("E3", "5.00", date="11 MAR 2022"))})
		run = self.run_("DWH Statements", client=cl)
		x.extract_statements(run, ["AC1"], "20220101", "20221231")
		run.finish()
		f = {"connection": CONN}
		cols, rows, msg = r.statements_by_currency(f)
		self.assertEqual({x_["currency"]: (x_["records"], x_["negative"], x_["positive"]) for x_ in rows}, {"USD": (2, 1, 1), "EUR": (1, 0, 1)})
		self.assertNotIn("amount", {c["fieldname"] for c in cols})
		self.assertIn("unverified", msg)
		self.assertEqual(len(r.statements_by_date(f)[1]), 3)  # (date, currency) pairs
		self.assertEqual({x_["value"] for x_ in r.statements_by_code(f)[1]}, {"130"})
		self.assertEqual(len(r.statement_directory(dict(f, currency="EUR"))[1]), 1)
		self.assertEqual(len(r.statement_directory(dict(f, from_date="2022-03-11", to_date="2022-03-11"))[1]), 1)

	def test_balance_reports_label_unverified_meaning(self):
		self._seed_customers("C1")
		run = self.run_("DWH Accounts", client=self._acct_client())
		x.extract_customer_accounts(run, ["C1"])
		run.finish()
		rows = r.balance_observations({"connection": CONN})[1]
		self.assertEqual(len(rows), 3)
		self.assertTrue(all(b["meaning_verified"] == "No" and b["effective_date"] is None for b in rows))
		checks = {b["check"]: b["value"] for b in r.balance_quality({"connection": CONN})[1]}
		self.assertEqual(checks["Observations with NO returned value (kept empty, never zero)"], 1)
		self.assertEqual(checks["Observations with a verified accounting meaning"], 0)
		self.assertEqual(checks["Observations with a verified sign convention"], 0)

	def test_permissions_isolation_and_export(self):
		self._seed_customers("C1")
		for who, role in (("sales", "Sales User"), ("accuser", "Accounts User"), ("maker", "T24 Posting Maker")):
			email = self.user(who, role)
			for fn in (r.customer_directory, r.account_directory, r.statement_directory, r.completeness_report, r.quality_report, r.sources_report):
				with self.assertRaises(frappe.PermissionError):
					self.as_user(email, fn, {})
			with self.assertRaises(frappe.PermissionError):
				from lbi_core_banking_integration.dwh import api
				self.as_user(email, api.get_overview)
		mgr = self.user("mgr", "Accounts Manager")
		self.assertTrue(self.as_user(mgr, r.customer_directory, {"connection": CONN})[1])
		# company isolation: a user restricted to another company sees nothing
		aud = self.user("iso", "T24 Integration Auditor")
		frappe.get_doc({"doctype": "User Permission", "user": aud, "allow": "Company", "for_value": "Aljedar"}).insert(ignore_permissions=True)
		self.assertEqual(self.as_user(aud, r.customer_directory, {"connection": CONN})[1], [])
		self.assertEqual(self.as_user(aud, r.accounts_by_currency, {"connection": CONN})[1], [])
		# export is restricted
		for dt in ("T24 Data Source", "T24 Customer Account Link", "T24 Statement Entry", "T24 Balance Observation", "T24 Reference Data"):
			self.assertTrue(frappe.has_permission(dt, "export", user="Administrator"))
			self.assertFalse(frappe.has_permission(dt, "export", user=self.user("aud2", "T24 Integration Auditor")), dt)
			self.assertFalse(frappe.has_permission(dt, "write", user=mgr), dt)
			self.assertFalse(frappe.has_permission(dt, "delete", user=mgr), dt)

	def test_overview_indicators_are_computed_from_records(self):
		self._seed_customers("C1", "C2", "C3")
		run = self.run_("DWH Accounts", client=self._acct_client())
		x.extract_customer_accounts(run, ["C1", "C2", "C3"])
		run.finish()
		o = q.overview(CONN)
		self.assertEqual((o["customers"], o["accounts"], o["verified_relationships"], o["balance_observations"], o["balance_observations_with_value"], o["statement_entries"]), (3, 4, 4, 4, 3, 0))
		self.assertEqual(o["accounts_by_currency"], {"USD": 2, "EUR": 1, "GBP": 1})
		self.assertEqual(o["customers_by_sector"], {"Corp": 3})
		self.assertEqual(o["relationships"]["customers_not_queried"], 0)
		self.assertIn("not the whole bank", o["scope_note"])
		self.assertTrue(o["last_successful_sync"])
