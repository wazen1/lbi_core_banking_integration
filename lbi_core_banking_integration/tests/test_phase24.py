"""Phase 2.4 tests. Fixtures are SYNTHETIC (shaped like the real %STMT.ENTRY / %CATEG.ENTRY
responses observed live). They exercise our own parsing/comparison logic and are NOT live T24 results."""
import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration import financial
from lbi_core_banking_integration.t24 import reconcile as rc
from lbi_core_banking_integration.tests.test_phase22 import cleanup as cleanup22

STMT_HDR = ',@ID::@ID/ACCOUNT.NUMBER::Account/AMOUNT.LCY::Amount Lccy/EXCHANGE.RATE::Rate/CURRENCY::CCY/AMOUNT.FCY::Amount Fccy/VALUE.DATE::Value date/TRANS.REFERENCE::Reference/TRANSACTION.CODE::Transaction Code/BALANCE.TYPE::Balance Type/SOFT.ACCTNG.DTLS::SOFT.ACCTNG.DTLS'
CAT_HDR = ',@ID::Id/PL.CATEGORY::Category/PRODUCT.CATEGORY::Product/ACCOUNT.OFFICER::Dept/AMOUNT.LCY::Amount Lccy/CURRENCY::CCY/AMOUNT.FCY::Amount Fccy/TRANS.REFERENCE::Reference/TRANSACTION.CODE::Transaction Code/BALANCE.TYPE::Balance Type/SOFT.ACCTNG.DTLS::Soft Accounting details'
NONE = ',@ID::@ID/ACCOUNT.NUMBER::Account,"No records were found that matched the selection criteria"'


def stmt_row(eid, acct, amt, ccy, ref, code, date="11 APR 2022"):
	return '"{}"\t"{}"\t"{}"\t"1.0"\t"{}"\t"{}"\t"{}"\t"{}"\t"{}"\t""\t""'.format(eid, acct, amt, ccy, amt, date, ref, code)


def stmt(*rows):
	return STMT_HDR + "," + ",".join(rows)


class Fake:
	def __init__(self, responses):
		self.responses, self.calls = responses, []

	def enquiry(self, name, criteria=None):
		self.calls.append((name, criteria))
		return self.responses.get(name, NONE)


E = lambda **k: dict({"entry_id": "1.1", "amount_fcy": -100.0, "amount_lcy": -100.0, "currency": "USD", "reference": "R1",
	"transaction_code": "116", "value_date": "2022-04-11", "kind": "statement"}, **k)
X = {"transaction_code": "116", "direction": "Debit", "amount": 100, "currency": "USD"}


class TestPhase24(IntegrationTestCase):
	def test_statement_parsing_and_commas(self):
		c = Fake({"%STMT.ENTRY": stmt(stmt_row("198.01", "EURUSD1", "-39,153.60", "EUR", "SL1", "131"))})
		e = rc.statement_entries(c, "EURUSD1")[0]
		self.assertEqual((e["entry_id"], e["amount_lcy"], e["currency"], e["reference"], e["transaction_code"], e["value_date"]),
			("198.01", -39153.6, "EUR", "SL1", "131", "2022-04-11"))
		self.assertEqual(c.calls, [("%STMT.ENTRY", "ACCOUNT.NUMBER:EQ=EURUSD1")])

	def test_category_parsing_and_empty(self):
		row = '"198450167473518.040001"\t"51-000"\t"20020"\t"1"\t"56.87"\t"GBP"\t"43.63"\t"FX2208016992"\t"300"\t""\t""'
		e = rc.category_entries(Fake({"%CATEG.ENTRY": CAT_HDR + "," + row}), entry_id="198450167473518.040001")[0]
		self.assertEqual((e["category"], e["currency"], e["reference"], e["transaction_code"]), ("51000", "GBP", "FX2208016992", "300"))
		self.assertEqual(rc.category_entries(Fake({}), category="64605"), [])
		self.assertEqual(rc.statement_entries(Fake({}), "USD1620500010001"), [])

	def test_filter_enforcement(self):
		for bad in ("", "USD1;DROP", "a b", "X" * 40):
			with self.assertRaises(frappe.ValidationError):
				rc.statement_entries(Fake({}), bad)
		for kw in ({}, {"category": "51000 OR 1=1"}, {"entry_id": "abc"}):
			with self.assertRaises(frappe.ValidationError):
				rc.category_entries(Fake({}), **kw)
		with self.assertRaises(frappe.ValidationError):
			rc.batch_state(Fake({}), "bad id")
		many = stmt(*[stmt_row(f"{i}.1", "A1B", "1", "USD", "R", "116") for i in range(rc.MAX_ROWS + 1)])
		with self.assertRaises(frappe.ValidationError):
			rc.statement_entries(Fake({"%STMT.ENTRY": many}), "A1B")

	def test_compare_scenarios(self):
		ok = lambda entries, ref="R1", sv=True, exp=X: rc.compare_line(exp, entries, ref, sv)["status"]
		self.assertEqual(ok([E()]), "Fully Matched")
		self.assertEqual(ok([]), "No Matching Entries")
		self.assertEqual(ok([E(currency="EUR")]), "Currency Mismatch")
		self.assertEqual(ok([E(amount_fcy=-99.0)]), "Amount Mismatch")
		self.assertEqual(ok([E(amount_fcy=100.0)]), "Amount Mismatch")  # wrong sign for a debit
		self.assertEqual(ok([E(reference="OTHER")]), "Reference Mismatch")
		self.assertEqual(ok([E(transaction_code="130")]), "Reference Mismatch")
		self.assertEqual(ok([E(), E(entry_id="2.1")]), "Possible Duplicate")
		self.assertEqual(ok([E(amount_fcy=100.0)], exp=dict(X, direction="Credit")), "Fully Matched")

	def test_amount_alone_is_not_enough_and_missing_reference(self):
		self.assertEqual(rc.compare_line(X, [E()], None, True)["status"], "Inconclusive")
		# unverified sign convention can never yield Fully Matched
		self.assertEqual(rc.compare_line(X, [E()], "R1", False)["status"], "Inconclusive")
		self.assertEqual(rc.compare_line(dict(X, date="2022-04-12"), [E()], "R1", True)["status"], "Inconclusive")
		self.assertEqual(rc.compare_line(dict(X, date="2022-04-11"), [E()], "R1", True)["status"], "Fully Matched")

	def test_overall_status(self):
		o = rc.overall_status
		self.assertEqual(o(["Fully Matched", "Fully Matched"]), "Fully Matched")
		self.assertEqual(o(["Fully Matched", "No Matching Entries"]), "Partially Matched")
		self.assertEqual(o(["No Matching Entries", "No Matching Entries"]), "No Matching Entries")
		self.assertEqual(o(["Fully Matched", "Possible Duplicate"]), "Possible Duplicate")
		self.assertEqual(o(["Fully Matched", "Verification Failed"]), "Verification Failed")
		self.assertEqual(o([]), "Not Checked")

	def test_batch_states_are_independent(self):
		ctl = lambda i, n, u, d: ',@ID::@ID/ITEMS.NOT.AUTH::I/ITEMS.USED::U/LCY.AMOUNT.DEBIT::L,"%s"\t"%s"\t"%s"\t"%s"' % (i, n, u, d)
		bat = ',@ID::@ID/DEPARTMENT::Department/BATCH::Batch/ITEMS.USED::Items.Used/POSITION.TYPE::Position Type/LCY.AMOUNT.DEBIT::Lcy.Amount.Debit/LCY.AMOUNT.CREDIT::Lcy.Amount.Credit/BALANCED::Balanced/RECORD.STATUS::Record.Status,' \
			+ ",".join('"%s"\t"0001"\t"00%d"\t"%s"\t""\t"%s"\t"0.00"\t"%s"\t"%s"' % r for r in [
				("DC221090001002", 2, "1", "17.30", "NO", "IAUT"), ("DC221090001003", 3, "0", "0.00", "YES", "INAU")])
		c = Fake({"%DC.BATCH.CONTROL": ctl("DC221090001003", "", "", ""), "DATA.CAPTURE.BATCH": bat})
		empty = rc.batch_state(c, "DC221090001003")
		self.assertEqual((empty["balanced"], empty["record_status"]), ("YES", "INAU"))
		self.assertTrue(any("empty" in n for n in empty["notes"]))
		self.assertIn("Not verified", empty["posting"])
		unbal = rc.batch_state(Fake({"%DC.BATCH.CONTROL": ctl("DC221090001002", "", "3", "17.30"), "DATA.CAPTURE.BATCH": bat}), "DC221090001002")
		self.assertEqual((unbal["balanced"], unbal["record_status"]), ("NO", "IAUT"))
		self.assertTrue(any("unbalanced" in n for n in unbal["notes"]))
		self.assertIn(("%DC.BATCH.CONTROL", "@ID:EQ=DC221090001003"), c.calls)

	def test_run_check_never_marks_batch_posted(self):
		cleanup22()
		DEP, ACC = "Depreciation - A", "Accumulated Depreciation - A"
		if not (frappe.db.exists("Account", DEP) and frappe.db.get_value("T24 Category", {}, "name")):
			self.skipTest("fixtures unavailable")
		from lbi_core_banking_integration.tests.test_phase22 import TestPhase22
		t = TestPhase22("test_balanced_dry_run")
		t.setUp()
		try:
			frappe.db.set_value("T24 Account", t.t24, "t24_record_id", "TESTACC1")
			mdr, mcr = t.good()
			b = t.batch("TEST-REC1", mdr=mdr, mcr=mcr).insert(ignore_permissions=True)
			target = frappe.db.get_value("T24 Category", mdr.t24_category, "t24_record_id")
			fake = Fake({"%CATEG.ENTRY": CAT_HDR.replace("PL.CATEGORY::Category", "PL.CATEGORY::Category") + "," +
				'"E1.1"\t"%s"\t"20020"\t"1"\t"-100.00"\t"%s"\t"-100.00"\t"REF1"\t"116"\t""\t""' % (target, t.ccy)})
			r = frappe.get_doc({"doctype": "T24 Financial Reconciliation", "posting_batch": b.name, "expected_reference": "REF1"}).insert(ignore_permissions=True)
			frappe.conf.t24_sign_convention_verified = 0
			r.run_check(client=fake)
			debit = r.lines[0]
			self.assertEqual(debit.status, "Inconclusive")  # sign convention unverified -> never Fully Matched
			self.assertEqual(r.lines[1].status, "No Matching Entries")  # statement enquiry returns nothing
			self.assertEqual(r.status, "Inconclusive")
			b.reload()
			self.assertEqual((b.posting_status, b.authorization_status, b.verification_status), ("Not Posted - Dry Run Only", "Not Authorized", "Dry Run Passed"))
			frappe.conf.t24_sign_convention_verified = 1
			r.run_check(client=fake)
			self.assertEqual(r.lines[0].status, "Fully Matched")
			self.assertEqual(r.status, "Partially Matched")
			b.reload()
			self.assertEqual(b.posting_status, "Not Posted - Dry Run Only")  # still not posted
		finally:
			frappe.conf.pop("t24_sign_convention_verified", None)
			frappe.db.delete("T24 Financial Reconciliation", {"expected_reference": "REF1"})
			t.tearDown()
			frappe.db.delete("T24 Financial Reconciliation", {"expected_reference": "REF1"})

	def test_role_access(self):
		email = "t24rec_noaccess@example.com"
		if not frappe.db.exists("User", email):
			frappe.get_doc({"doctype": "User", "email": email, "first_name": "NoAccess", "send_welcome_email": 0,
				"roles": [{"role": "Sales User"}]}).insert(ignore_permissions=True)
		frappe.set_user(email)
		try:
			for fn, args in ((financial.preview_statement_entries, ("X", "USD1")), (financial.preview_category_entries, ("X", "1.1")),
					(financial.check_batch, ("X", "DC221090001001"))):
				with self.assertRaises(frappe.PermissionError):
					fn(*args)
			self.assertFalse(frappe.has_permission("T24 Financial Reconciliation", "read"))
		finally:
			frappe.set_user("Administrator")
			frappe.delete_doc("User", email, force=1, ignore_permissions=True)
