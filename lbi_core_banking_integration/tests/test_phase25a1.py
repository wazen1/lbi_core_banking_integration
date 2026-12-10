"""Phase 2.5.A.1 tests. Terminology, directory filters, classification and suggestion tests use synthetic
categories on a TEST- connection (not live T24 data) unless stated; one evaluation test reads the live synchronised data."""
import frappe
from frappe.tests import IntegrationTestCase

from lbi_core_banking_integration import coa_mapping as cm
from lbi_core_banking_integration.t24 import reconcile, sync
from lbi_core_banking_integration.t24 import terminology as T
from lbi_core_banking_integration.tests.test_phase1 import ENQ, FakeClient, make_settings
from lbi_core_banking_integration.tests.test_phase22 import cleanup

DEP, ACC, FIX = "Depreciation - A", "Accumulated Depreciation - A", "Furniture and Fixtures - A"


class TestPhase25A1(IntegrationTestCase):
	def setUp(self):
		cleanup()
		T.ensure_default_terms()
		frappe.cache.delete_value("t24_accounting_terms")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.delete("T24 Accounting Term", {"term": ["like", "Zzq%"]})
		frappe.cache.delete_value("t24_accounting_terms")
		cleanup()

	# ---- terminology ----
	def test_abbreviations_compounds_and_punctuation(self):
		ts = T.token_set
		self.assertEqual(ts("ProvDepr Fur/Eq"), {"depreciation", "provision", "furniture", "equipment"})
		self.assertEqual(ts("Depr Furn/Equip"), {"depreciation", "furniture", "equipment"})
		self.assertEqual(ts("Interest Inc"), {"interest", "income"})
		self.assertEqual(ts("Exp-Depr."), {"expense", "depreciation"})
		self.assertEqual(ts("ProvDeprMA") - {"ma"}, {"depreciation", "provision"})
		self.assertEqual(ts("ProvDepr ITHwre"), {"depreciation", "provision", "it", "hardware"})
		self.assertEqual(ts("FA"), {"fixed", "asset"})
		self.assertEqual(ts("Accumulated Depreciation"), {"depreciation", "provision"})  # phrase synonym

	def test_arabic_terminology(self):
		self.assertEqual(T.token_set("مجمع إهلاك الأثاث والمعدات"), {"depreciation", "provision", "furniture", "equipment"})
		self.assertEqual(T.token_set("مصروف الإهلاك"), {"expense", "depreciation"})
		self.assertEqual(T.token_set("أصول ثابتة"), {"fixed", "asset"})

	def test_dictionary_is_configurable(self):
		self.assertEqual(T.token_set("Zzq"), {"zzq"})
		frappe.get_doc({"doctype": "T24 Accounting Term", "term": "Zzq", "expansion": "furniture", "language": "English"}).insert(ignore_permissions=True)
		self.assertEqual(T.token_set("Zzq"), {"furniture"})
		frappe.db.set_value("T24 Accounting Term", "Zzq", "enabled", 0)
		frappe.cache.delete_value("t24_accounting_terms")
		self.assertEqual(T.token_set("Zzq"), {"zzq"})

	def test_defaults_do_not_overwrite_admin_changes(self):
		frappe.db.set_value("T24 Accounting Term", "Depr", "expansion", "amortisation")
		T.ensure_default_terms()
		self.assertEqual(frappe.db.get_value("T24 Accounting Term", "Depr", "expansion"), "amortisation")
		frappe.db.set_value("T24 Accounting Term", "Depr", "expansion", "depreciation")
		frappe.cache.delete_value("t24_accounting_terms")

	# ---- directory filters ----
	def test_directory_views_and_pagination(self):
		live = frappe.db.get_value("T24 Connection Settings", {"connection_name": ["not like", "TEST-%"]})
		if not live:
			self.skipTest("no live profile")
		n = {v: cm.get_t24_directory(live, view=v, page_size=10)["total_matching"] for v in cm.VIEWS}
		total = cm.get_t24_directory(live, view="all", page_size=10)["total_categories"]
		self.assertEqual(n["all"], total)
		self.assertEqual(n["with_accounts"] + n["no_accounts"], total)
		self.assertEqual(n["with_mappings"] + n["unmapped"], total)
		p1 = cm.get_t24_directory(live, view="all", page=1, page_size=100)
		p2 = cm.get_t24_directory(live, view="all", page=2, page_size=100)
		self.assertEqual(p1["shown"], 100)
		self.assertGreater(p1["pages"], 1)
		codes = lambda d: {c["category_code"] for g in d["groups"] for c in g["categories"]}
		self.assertFalse(codes(p1) & codes(p2))
		self.assertTrue(codes(cm.get_t24_directory(live, view="all", search="Furn/Equip")))
		self.assertEqual(cm.get_t24_directory(live, view="all", search="zzzz-no-such")["total_matching"], 0)

	def test_accounts_state_distinguishes_not_checked_from_confirmed_none(self):
		S = cm.accounts_state
		self.assertEqual(S({}, 2), "synchronized")
		self.assertEqual(S({}, 0), "not_checked")
		self.assertEqual(S({"accounts_checked_on": "2026-12-01", "accounts_found": 0}, 0), "confirmed_none")
		self.assertEqual(S({"accounts_checked_on": "2026-12-01", "accounts_found": 3}, 0), "not_synchronized")

	def test_account_sync_records_the_check(self):
		s = make_settings()
		cat = frappe.get_doc({"doctype": "T24 Category", "t24_key": f"{s.name}::GB0010001::99001", "connection": s.name,
			"t24_company": "GB0010001", "t24_record_id": "99001", "category_code": "99001", "description": "x"}).insert(ignore_permissions=True)
		sync.sync_entity(s.name, "Account", client=FakeClient(""), criteria="CATEGORY:EQ=99001")
		cat.reload()
		self.assertEqual((cat.accounts_found, bool(cat.accounts_checked_on)), (0, True))
		sync.sync_entity(s.name, "Account", client=FakeClient(ENQ), criteria="CATEGORY:EQ=99001")
		cat.reload()
		self.assertEqual(cat.accounts_found, 2)

	# ---- classification ----
	def test_classification_is_evidence_based_not_range_based(self):
		k = cm.classify
		self.assertEqual(k({"classification": "Unknown"}, False)[0], "Unknown")  # even for a '64xxx'-looking code
		self.assertEqual(k({"classification": "Unknown", "category_code": "64605"}, False)[0], "Unknown")
		self.assertEqual(k({"classification": "Unknown"}, True)[0], "Internal Account category")
		self.assertEqual(k({"classification": "Profit and Loss", "classification_source": "evidence"}, False), ("Profit and Loss", "evidence"))

	def test_category_entries_mark_pl_only_with_evidence(self):
		s = make_settings()
		cat = frappe.get_doc({"doctype": "T24 Category", "t24_key": f"{s.name}::GB0010001::98001", "connection": s.name,
			"t24_company": "GB0010001", "t24_record_id": "98001", "category_code": "98001", "description": "x"}).insert(ignore_permissions=True)
		hdr = ',@ID::Id/PL.CATEGORY::Category/PRODUCT.CATEGORY::Product/ACCOUNT.OFFICER::Dept/AMOUNT.LCY::A/CURRENCY::CCY/AMOUNT.FCY::F/TRANS.REFERENCE::R/TRANSACTION.CODE::T'

		class C:
			def __init__(self, text):
				self.text, self.s = text, frappe._dict(name=s.name)

			def enquiry(self, n, c=None):
				return self.text

		reconcile.category_entries(C(',@ID::Id,"No records were found that matched the selection criteria"'), category="98001")
		self.assertEqual(frappe.db.get_value("T24 Category", cat.name, "classification"), "Unknown")
		row = '"123456.01"\t"98-001"\t"1"\t"1"\t"5.00"\t"USD"\t"5.00"\t"R1"\t"300"'
		reconcile.category_entries(C(hdr + "," + row), entry_id="123456.01")
		self.assertEqual(frappe.db.get_value("T24 Category", cat.name, "classification"), "Profit and Loss")

	# ---- suggestions (synthetic categories, no relationship hardcoded) ----
	def _cats(self, s):
		out = {}
		for code, desc, acc in (("90001", "Depr Furn/Equip", None), ("90002", "Depr on Land", None), ("90003", "Depreciation", None),
				("90004", "ProvDepr Fur/Eq", "TSTACC2"), ("90005", "ProvDepr Vehs", "TSTACC3"), ("90006", "Furniture/Equip", "TSTACC4"),
				("90007", "ProvDepr Fur/Eq PL", None)):
			out[code] = frappe.get_doc({"doctype": "T24 Category", "t24_key": f"{s.name}::GB0010001::{code}", "connection": s.name,
				"t24_company": "GB0010001", "t24_record_id": code, "category_code": code, "description": desc}).insert(ignore_permissions=True)
			if acc:
				frappe.get_doc({"doctype": "T24 Account", "t24_key": f"{s.name}::GB0010001::{acc}", "connection": s.name, "t24_company": "GB0010001",
					"t24_record_id": acc, "account_number": acc, "currency": "LYD", "category_code": code}).insert(ignore_permissions=True)
		return out

	def test_suggestions_rank_matching_classes_first(self):
		if not all(frappe.db.exists("Account", a) for a in (DEP, ACC, FIX)):
			self.skipTest("accounts unavailable")
		s = make_settings()
		self._cats(s)
		company = frappe.db.get_value("Account", DEP, "company")
		dep = cm.suggest_mappings(company, DEP, "Furniture and Equipment", s.name)
		self.assertEqual(dep[0]["category_code"], "90001")  # name + nature + asset category
		self.assertNotIn("90004", {x["category_code"] for x in dep})  # provision wording is the wrong nature for an expense
		self.assertTrue(all(len(x["signals"]) >= 2 and x["status"] == "Suggested, unverified" for x in dep))
		self.assertTrue(all(x["classification"] == "Unknown" and x["classification_note"] for x in dep))  # unverified P&L
		acc = cm.suggest_mappings(company, ACC, "Furniture and Equipment", s.name)
		self.assertEqual(acc[0]["category_code"], "90004")
		self.assertEqual(acc[0]["account_reference"], "TSTACC2")
		self.assertNotIn("90006", {x["category_code"] for x in acc})  # asset category, not provision
		fix = cm.suggest_mappings(company, FIX, "Furniture and Equipment", s.name)
		self.assertEqual({x["category_code"] for x in fix}, {"90006"})
		self.assertEqual(fix[0]["classification"], "Internal Account category")

	def test_suggestions_do_not_create_mappings_and_ignore_currency(self):
		if not frappe.db.exists("Account", DEP):
			self.skipTest("accounts unavailable")
		s = make_settings()
		self._cats(s)
		n = frappe.db.count("T24 Account Mapping")
		company = frappe.db.get_value("Account", DEP, "company")
		cm.suggest_mappings(company, DEP, None, s.name)
		self.assertEqual(frappe.db.count("T24 Account Mapping"), n)
		# without asset category the language still matches (2 signals) but a bare "Furniture and Fixtures" name has one signal only
		self.assertEqual(cm.suggest_mappings(frappe.db.get_value("Account", FIX, "company"), FIX, None, s.name), [])

	def test_live_evaluation_of_the_three_target_families(self):
		live = frappe.db.get_value("T24 Connection Settings", {"connection_name": ["not like", "TEST-%"]})
		C = "T24 Model Bank Test"
		if not (live and frappe.db.exists("Account", "Depreciation - TMB")):
			self.skipTest("live test company unavailable")
		top = lambda acc: cm.suggest_mappings(C, acc, "Furniture and Equipment", live)
		self.assertEqual(top("Depreciation - TMB")[0]["category_code"], "64605")
		a = top("Accumulated Depreciation - TMB")
		self.assertEqual(a[0]["category_code"], "16205")
		self.assertIn("USD1620500010001", {x["account_reference"] for x in a if x["category_code"] == "16205"})
		f = top("Furniture and Equipment - TMB")
		self.assertTrue(f and all(x["category_code"] == "11205" for x in f))

	def test_account_summary_fields(self):
		if not frappe.db.exists("T24 Account Mapping", "T24MAP-01015"):
			self.skipTest("live mappings unavailable")
		d = cm.get_account_summary("Accumulated Depreciation - TMB")
		m = d["mappings"][0]
		for k in ("t24_account_ref", "category_code", "t24_description", "t24_currency", "t24_target_type", "verification_status", "approval_status", "last_synchronization"):
			self.assertIn(k, m)
		self.assertEqual((m["t24_account_ref"], m["category_code"], m["t24_currency"]), ("USD1620500010001", "16205", "USD"))
		self.assertEqual((m["verification_status"], m["approval_status"]), ("Unverified", "Pending"))
