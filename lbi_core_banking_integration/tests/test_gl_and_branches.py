"""Synthetic tests for GL, Financial Position, Branch extraction, and Balances & Branches reports."""
import inspect

import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration.dwh import extract as dwh_extract
from lbi_core_banking_integration.dwh import gl_extract as gx
from lbi_core_banking_integration.dwh import gl_reports as gr
from lbi_core_banking_integration.tests.test_dwh_phase11 import ACC_HDR, CONN, Fake, Q, acct, table
from lbi_core_banking_integration.tests.test_phase1 import cleanup as cleanup1
from lbi_core_banking_integration.tests.test_phase1 import make_settings

HEAD_HDR = ",@ID::@ID/LINE.NARR.SIZE::LINE.NARR.SIZE/LINE2::LINE2/SPLIT::SPLIT/PROFIT::PROFIT/COLUMN.TYPE::COLUMN.TYPE"
LINE_HDR = ",@ID::Id/K.TYPE::Type/LINE::Line/DESC1::Description/TOTAL.ACCUM::Accumulator/TOTAL.PRINT::Total Print/ASSET.APPLIC.ID::Asset Applic Id/ASSET.TYPE::Asset Type/ASSET.EXT.DUP::Asset Ext Dup/PL.APPLIC.ID::PL Applic Id"
GL_HDR = ",LINE.NO::Report Head/Line No/Description::Description/CONSOL.KEYS::Consol Key/TYPE.CCY::Type/CCY.BAL::Foreign Ccy Balance/CCY:CLASS-POSNEG:Ccy/LOCAL.BAL::Local Ccy Balance"
COMP_HDR = ",@ID::@ID/COMPANY.NAME::COMPANY.NAME/MNEMONIC::MNEMONIC/LANGUAGE.CODE::LANGUAGE.CODE/BOOK::BOOK"
BR_HDR = ",ID::ID"


class TestGLAndBranches(IntegrationTestCase):
	def setUp(self):
		self.clean()
		self.s = make_settings()
		if not frappe.db.exists("Company", "TEST-T24-Co"):
			frappe.get_doc({
				"doctype": "Company", "company_name": "TEST-T24-Co", "abbr": "TTC",
				"default_currency": "USD", "country": "United States",
				"t24_company_id": "GB0010001", "t24_connection": CONN,
			}).insert(ignore_permissions=True)

	def tearDown(self):
		frappe.set_user("Administrator")
		self.clean()

	def clean(self):
		for dt in ("T24 GL Balance", "T24 Financial Report", "T24 Report Line", "T24 Data Source",
				"T24 Customer Account Link", "T24 Balance Observation", "T24 Reference Data"):
			frappe.db.delete(dt, {"connection": ["like", "TEST-%"]})
		cleanup1()
		if frappe.db.exists("Company", "TEST-T24-Co"):
			frappe.delete_doc("Company", "TEST-T24-Co", force=1, ignore_permissions=True)
		for u in frappe.get_all("User", filters={"name": ["like", "t24_gl_%"]}, pluck="name"):
			frappe.delete_doc("User", u, force=1, ignore_permissions=True)
		frappe.db.commit()

	def _user(self, key, role):
		email = f"t24_gl_{key}@example.com"
		if not frappe.db.exists("User", email):
			frappe.get_doc({"doctype": "User", "email": email, "first_name": key, "send_welcome_email": 0, "roles": [{"role": role}]}).insert(ignore_permissions=True)
		return email

	def test_amount_and_consol_key_parsers(self):
		self.assertEqual(gx.parse_t24_amount("86,037.69-"), "-86037.69")
		self.assertEqual(gx.parse_t24_amount(" 93,574.59 "), "93574.59")
		self.assertEqual(gx.parse_t24_amount("0.00"), "0.00")
		self.assertIsNone(gx.parse_t24_amount("   "))
		self.assertIsNone(gx.parse_t24_amount(None))

		ck1 = gx.parse_consol_key("AC.1.TR.EUR.10001............GB0010001")
		self.assertEqual(ck1, {"prefix": "AC", "currency": "EUR", "category": "10001", "company": "GB0010001"})
		ck2 = gx.parse_consol_key("PL.51500.21062.2001.61.US.1Y.......GB0010005")
		self.assertEqual(ck2, {"prefix": "PL", "currency": None, "category": "51500", "company": "GB0010005"})

	def test_parse_re_stat_line_content_multi_rows_and_totals(self):
		raw = (
			GL_HDR + ","
			+ Q("MBGL.0030.GB00", "0030 - Cash", "AC.1.TR.EUR.10001............GB0010001", "DEBIT", "100.00-", "EUR", "110.00-") + ","
			+ Q("", "", "AC.1.TR.USD.10001............GB0010001", "DEBIT", "200.00-", "USD", "200.00-") + ","
			+ Q("Total Balance", "310.00-")
		)
		rows = gx.parse_re_stat_line_content(raw, default_report="MBGL", default_company="GB0010001")
		self.assertEqual(len(rows), 3)
		tot = rows[0]
		self.assertEqual((tot["is_line_total"], tot["line_no"], tot["line_description"], tot["line_total"]), (1, "0030", "- Cash", "-310.00"))
		self.assertEqual((rows[1]["currency"], rows[1]["foreign_balance"], rows[1]["category_code"]), ("EUR", "-100.00", "10001"))
		self.assertEqual((rows[2]["currency"], rows[2]["local_balance"]), ("USD", "-200.00"))

	def test_extraction_and_reports_across_branches(self):
		gl_br0 = GL_HDR + "," + Q("GLSHORT.0100.G", "0100 NET ASSET / LIABILITIES", "AC.1.TR.USD.1001............GB0010001", "CREDIT", "500.00", "USD", "500.00") + "," + Q("Total Balance", "500.00")
		gl_br1 = GL_HDR + "," + Q("GLSHORT.0100.G", "0100 NET ASSET / LIABILITIES", "AC.1.TR.GBP.1001............GB0010005", "CREDIT", "1,000.00", "GBP", "1,300.00") + "," + Q("Total Balance", "1,300.00") + "," + Q("GLSHORT.0110.G", "1100 CURRENT YEAR TO DATE P&L", "PL.50000.1001............GB0010005", "USD", "1,300.00-", "USD", "1,300.00-") + "," + Q("Total Balance", "1,300.00-")
		cl = Fake({
			"%COMPANY": table(COMP_HDR, Q("GB0010001", "Model Bank", "BNK", "1", "1"), Q("GB0010005", "Model Bank Branch 1", "BR1", "1", "1")),
			"COMPANY.BRANCH.LIST": table(BR_HDR, Q("GB0010001"), Q("GB0010005")),
			"%RE.STAT.REPORT.HEAD": table(HEAD_HDR, Q("GLSHORT", "5", "35", "ALL", "LOCAL", "CLOSBAL")),
			("%RE.STAT.REP.LINE", "@ID:LK=GLSHORT..."): table(LINE_HDR, Q("GLSHORT.0100", "D", "0100", "", "1", "", "AC", "", "", "")),
			("RE.STAT.LINE.CONTENT", "@ID:LK=GLSHORT...GB0010001"): gl_br0,
			("RE.STAT.LINE.CONTENT", "@ID:LK=GLSHORT...GB0010005"): gl_br1,
		})
		run = dwh_extract.Run(CONN, "DWH GL & Balances", client=cl, throttle=0)
		branches, names = gx.extract_branches(run)
		self.assertEqual(branches, ["GB0010001", "GB0010005"])
		ltypes = gx.extract_financial_reports(run, report_heads=("GLSHORT",))
		stats = gx.extract_gl_balances(run, branches, names, report_heads=("GLSHORT",), line_types=ltypes)
		run.finish()
		self.assertGreater(stats["created"], 0)

		# Store one branch account for GB0010001 and one for GB0010005
		frappe.get_doc({"doctype": "T24 Account", "t24_key": f"{CONN}::GB0010001::100001", "connection": CONN, "t24_company": "GB0010001", "t24_record_id": "100001", "account_number": "100001", "currency": "USD", "ownership_status": "Verified Customer"}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "T24 Account", "t24_key": f"{CONN}::GB0010005::110949", "connection": CONN, "t24_company": "GB0010005", "t24_record_id": "110949", "account_number": "110949", "currency": "GBP", "ownership_status": "Verified Customer"}).insert(ignore_permissions=True)

		cols, rows, _msg, _chart, cards = gr.financial_position_and_gl({"connection": CONN, "report_head": "GLSHORT", "non_zero_only": 1})
		self.assertTrue(any(r["t24_company"] == "GB0010005" and r["currency"] == "GBP" for r in rows))
		self.assertTrue(len(cards) >= 2)

		_c2, srows, _m2, _ch2, _ca2 = gr.balances_and_branches({"connection": CONN, "report_head": "GLSHORT", "view_mode": "Summary by Branch & Currency"})
		self.assertTrue(any(r["t24_company"] == "GB0010005" and r["accounts_count"] == 1 and r["gl_consol_entries"] >= 1 for r in srows))

		# Auditor sees masked account numbers; Sales User is denied
		auditor = self._user("auditor", "T24 Integration Auditor")
		sales = self._user("sales", "Sales User")
		frappe.set_user(auditor)
		_c3, arows, *_ = gr.balances_and_branches({"connection": CONN, "view_mode": "Account Balances by Branch"})
		self.assertTrue(all(r["account_number"].startswith("***") for r in arows))
		frappe.set_user(sales)
		with self.assertRaises(frappe.PermissionError):
			gr.balances_and_branches({"connection": CONN})

	def test_gl_extract_is_read_only(self):
		src = inspect.getsource(gx)
		for forbidden in ("ofs_soap", "INPUT", "AUTHORISE", "requests.", "Journal Entry", "GL Entry"):
			self.assertNotIn(forbidden, src)
