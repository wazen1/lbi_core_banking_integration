"""Banking data extraction from T24 (READ-ONLY, bounded, sequential).

Only enquiry paths and criteria verified against the live Model Bank are used. Every call is single-attempt, throttled, size-guarded and
recorded in T24 Data Source; every stored record carries lineage (connection, T24 company, enquiry, criteria, run, timestamp).
Nothing here writes to T24, posts, or creates ERPNext accounting records. Missing financial values are never replaced by zero.
"""
import hashlib
import re
import time

import frappe
from frappe import _
from frappe.utils import flt, now_datetime

from lbi_core_banking_integration.t24 import parsers, sync
from lbi_core_banking_integration.connectors import create_client
from lbi_core_banking_integration.t24.client import T24Error

LIMITS = {"customers": 100, "accounts": 500, "statement_accounts": 5, "statement_entries": 1000}
THROTTLE_SECONDS = 0.5
MAX_RESPONSE_CHARS = 1_000_000
MAX_CONSECUTIVE_FAILURES = 2
ID_RE = re.compile(r"[A-Za-z0-9]{1,30}")
PREFIX_RE = re.compile(r"\d{3,6}\.\.\.")


class StopExtraction(Exception):
	"""Authentication failure, unexpected structure, oversized response or repeated failures: the run stops, nothing is retried."""


class Run:
	def __init__(self, connection, sync_type, client=None, limits=None, throttle=THROTTLE_SECONDS):
		self.connection, self.limits, self.throttle = connection, dict(LIMITS, **(limits or {})), throttle
		self.settings = frappe.get_doc("T24 Connection Settings", connection)
		self.client = client or create_client(self.settings)
		self.company = self.settings.company_id
		self.log = sync.create_log(sync_type, connection)
		self.counts = {"retrieved": 0, "created": 0, "updated": 0, "failed": 0}
		self.errors, self.failures, self.calls = [], 0, 0
		self.sources = []

	# ---- guarded single call
	def call(self, enquiry, criteria=None, group="Other", limitations=None, expect=()):
		if self.calls and self.throttle:
			time.sleep(self.throttle)
		self.calls += 1
		t0 = time.time()
		rec = {"enquiry": enquiry, "criteria": criteria, "source_group": group, "success": 0, "records_returned": 0, "limitations": limitations or ""}
		try:
			text = self.client.enquiry(enquiry, criteria)
			rec["response_chars"] = len(text)
			if len(text) > MAX_RESPONSE_CHARS:
				rec.update(verification="Failed", error=f"Response larger than {MAX_RESPONSE_CHARS} characters: stopped, nothing stored.")
				raise StopExtraction(rec["error"])
			rows = parsers.parse_enquiry_response(text)
			cols = re.findall(r"([A-Za-z0-9.@%&-]+)::([^/\",]*)", text[:4000])
			names = [f"{a} ({b.strip()})" for a, b in cols]
			# column headers with a display class (e.g. ONLINE.ACTUAL.BAL:CLASS-POSNEG:...) and label/value layouts (SCV) carry no KEY::Label pair:
			# take every returned key from the parsed rows so that no returned column is missed
			seen_keys = {parsers.normalize(n.split(" ")[0]) for n in names}
			for k in (rows[0] if rows else {}):
				if isinstance(k, str) and k not in seen_keys:
					names.append(f"{k} (parsed)")
			rec.update(success=1, records_returned=len(rows), columns=", ".join(names))
			structured = "No records were found" in text or (rows and any(isinstance(k, str) for k in rows[0]))
			if not structured:
				rec.update(success=0, verification="Failed", error="Unexpected response structure")
				raise StopExtraction("Unexpected response structure from " + enquiry)
			rec["verification"] = "Verified with limits" if limitations else "Verified"
			if expect:
				have = {c.split(" ")[0] for c in rec["columns"].split(", ")}
				rec["missing_fields"] = ", ".join(e for e in expect if e not in have)
			self.failures = 0
			return rows
		except StopExtraction:
			raise
		except T24Error as e:
			msg = str(e)[:300]
			if "MISSING ENQUIRY" in msg.upper():  # the enquiry name does not exist on this T24: a discovery result, not a failure
				rec.update(error=msg, verification="Not available")
				return []
			rec.update(error=msg, verification="Failed")
			self.failures += 1
			self.errors.append(f"{enquiry}: {msg}")
			if re.search(r"authent|password|security|sign.?on|violation|user", msg, re.I) or self.failures >= MAX_CONSECUTIVE_FAILURES:
				raise StopExtraction(msg)
			return []
		finally:
			rec["duration_seconds"] = round(time.time() - t0, 2)
			self.sources.append(rec)

	def record_source(self, rec, imported=0, updated=0, skipped=0):
		rec.update(records_imported=imported, records_updated=updated, records_skipped=skipped)

	def lineage(self, enquiry, criteria, verification):
		return {"connection": self.connection, "t24_company": self.company, "source_enquiry": enquiry, "source_criteria": criteria, "sync_log": self.log.name,
			"retrieved_on": now_datetime(), "verification_status": verification}

	def persist_sources(self):
		for r in self.sources:
			frappe.get_doc(dict(r, doctype="T24 Data Source", connection=self.connection, t24_company=self.company, sync_log=self.log.name, retrieved_on=now_datetime(),
				verification=r.get("verification") or "Failed")).insert(ignore_permissions=True)

	def finish(self, fatal=None):
		if fatal:
			self.errors.append(str(fatal)[:300])
		self.persist_sources()
		sync.finish_log(self.log, dict(self.counts, fatal=bool(fatal)), self.errors)
		return self.log.name


# ---------------------------------------------------------------- helpers
def _num(v):
	"""Canonical numeric TEXT (thousands separators removed) or None. Stored as text because a Float column turns a missing value into 0."""
	from decimal import Decimal, InvalidOperation
	v = (v or "").strip().replace(",", "")
	if v == "":
		return None
	try:
		return str(Decimal(v))
	except InvalidOperation:
		return None


def _sign(v):
	from decimal import Decimal
	return None if v is None else ("Negative" if Decimal(v) < 0 else "Positive" if Decimal(v) > 0 else "Zero")


def _date(v):
	from datetime import datetime
	for fmt in ("%d %b %Y", "%Y%m%d"):
		try:
			return datetime.strptime((v or "").strip(), fmt).date().isoformat()
		except ValueError:
			pass
	return None


PAN_RE = re.compile(r"\d{13,19}")


def mask_pan(text):
	"""Card numbers (13-19 digits) are masked to first six and last four digits; applied to every value that may carry one."""
	if text is None:
		return None
	return PAN_RE.sub(lambda m: m.group(0)[:6] + "*" * (len(m.group(0)) - 10) + m.group(0)[-4:], str(text))


def _first(row, *keys):
	for k in keys:
		v = row.get(k)
		if v not in (None, ""):
			return str(v).strip()
	return None


def _upsert_doc(doctype, key_field, key, vals, no_overwrite=()):
	"""Create or update; existing non-empty values in `no_overwrite` are kept. Returns (name, 'created'|'updated'|'unchanged')."""
	name = frappe.db.get_value(doctype, {key_field: key})
	if not name:
		frappe.get_doc(dict(vals, doctype=doctype, **{key_field: key})).insert(ignore_permissions=True)
		return frappe.db.get_value(doctype, {key_field: key}), "created"
	doc = frappe.get_doc(doctype, name)
	changed = {}
	for k, v in vals.items():
		if v in (None, ""):
			continue
		cur = doc.get(k)
		if k in no_overwrite and cur not in (None, ""):
			continue
		if (cur or "") != v:
			changed[k] = v
	if changed:
		doc.flags.in_t24_sync = True
		doc.update(changed)
		doc.save(ignore_permissions=True)
		return name, "updated"
	return name, "unchanged"


# ---------------------------------------------------------------- customers (bounded discovery by ID prefix + enrichment)
CUSTOMER_FROM_BASE = {"mnemonic": ("mnemonic",), "short_name": ("short_name", "name"), "account_officer": ("account_officer",), "nationality": ("nationality",),
	"residence": ("residence",), "sector": ("sector",), "industry": ("industry",)}
CUSTOMER_FROM_SCV = {"full_name": ("full_name",), "target_group": ("target",), "client_status": ("client_status",), "customer_since": ("client_since",),
	"sector": ("sector",), "nationality": ("nationality",), "residence": ("residence",), "account_officer": ("account_officer",)}
# never read from any customer enquiry in the DWH extraction: DOB, gender, marital status, dependents, phone, e-mail, address, identity documents


def extract_customers(run: Run, prefixes: list[str], enrich=True):
	cap = run.limits["customers"]
	seen, stats = [], {"created": 0, "updated": 0, "skipped": 0}
	for p in prefixes:
		if len(seen) >= cap:
			break
		if not PREFIX_RE.fullmatch(p):
			raise StopExtraction("Invalid ID prefix " + p)
		rows = run.call("%CUSTOMER", f"@ID:LK={p}", "Customer", expect=("@ID", "MNEMONIC", "SHORT.NAME", "ACCOUNT.OFFICER", "NATIONALITY", "RESIDENCE", "SECTOR", "INDUSTRY"))
		src = run.sources[-1]
		imp = upd = skp = 0
		for r in rows:
			cid = _first(r, "id", "customer_no")
			if not cid or not ID_RE.fullmatch(cid):
				skp += 1
				continue
			if cid in seen or len(seen) >= cap:
				skp += 1
				continue
			seen.append(cid)
			vals = {"customer_id": cid, "t24_record_id": cid, "t24_company": run.company, "source_system": "T24", "source_enquiry": "%CUSTOMER", "source_sync_log": run.log.name}
			for f, keys in CUSTOMER_FROM_BASE.items():
				v = _first(r, *keys)
				if v:
					vals[f] = v
			key = sync.make_key(run.connection, run.company, cid)
			vals.update(connection=run.connection, t24_key=key, sync_status="Synchronized", last_synchronization=now_datetime())
			_, how = _upsert_doc("T24 Customer", "t24_key", key, vals, no_overwrite=tuple(f for f in CUSTOMER_FROM_BASE if f != "mnemonic"))
			run.counts["retrieved"] += 1
			run.counts["created" if how == "created" else "updated" if how == "updated" else "created"] += 0 if how == "unchanged" else 1
			imp += how == "created"
			upd += how == "updated"
			skp += how == "unchanged"
		run.record_source(src, imp, upd, skp)
	if enrich:
		for cid in seen:
			rows = run.call("CUST.BASIC.SCV.PVT", f"@ID:EQ={cid}", "Customer", limitations="Only full name, target, client status, client since, sector, nationality, residence and officer are read; date of birth, gender, marital status and dependents are deliberately ignored.")
			src = run.sources[-1]
			if not rows:
				run.record_source(src, 0, 0, 1)
				continue
			r = rows[0]
			vals = {}
			for f, keys in CUSTOMER_FROM_SCV.items():
				v = _first(r, *keys)
				if v:
					vals[f] = v
			key = sync.make_key(run.connection, run.company, cid)
			_, how = _upsert_doc("T24 Customer", "t24_key", key, dict(vals, source_enquiry="CUST.BASIC.SCV.PVT", source_sync_log=run.log.name), no_overwrite=("sector", "nationality", "residence", "account_officer"))
			run.record_source(src, 0, how == "updated", how != "updated")
			run.counts["updated"] += how == "updated"
	return seen


# ---------------------------------------------------------------- accounts, relationships, balances
def _store_account(run: Run, r: dict, criteria: str, ownership: str, customer_id=None, category_code=None):
	aid = _first(r, "id", "account_id")
	if not aid or not ID_RE.fullmatch(aid):
		return None, "skipped"
	key = sync.make_key(run.connection, run.company, aid)
	vals = {"account_number": aid, "t24_record_id": aid, "t24_company": run.company, "connection": run.connection, "t24_key": key,
		"currency": _first(r, "currency", "ccy"), "description": _first(r, "product_category"), "product_name": _first(r, "product_category"), "product": _first(r, "product"),
		"account_officer": _first(r, "account_officer"), "mnemonic": _first(r, "mnemonic"), "limit_ref": _first(r, "limit_ref"),
		"posting_restrict": _first(r, "posting_restrict"), "int_booking": _first(r, "int_no_booking", "int_booking"), "condition_group": _first(r, "condition_group"),
		"ownership_status": ownership, "source_enquiry": "%ACCOUNT", "source_sync_log": run.log.name, "last_synchronization": now_datetime()}
	if customer_id:
		vals["customer_cif"] = customer_id
		vals["customer"] = frappe.db.get_value("T24 Customer", {"t24_key": sync.make_key(run.connection, run.company, customer_id)}) or ""
	if category_code:
		vals["category_code"] = category_code
		vals["t24_category"] = frappe.db.get_value("T24 Category", {"t24_key": sync.make_key(run.connection, run.company, category_code)}) or ""
	name, how = _upsert_doc("T24 Account", "t24_key", key, vals, no_overwrite=("ownership_status",) if False else ())
	return name, how


def _balance(run: Run, account_name, aid, r, criteria):
	k = next((k for k in r if isinstance(k, str) and "online_actual_bal" in k), None)
	if not k:
		return False
	raw = (r.get(k) or "").strip()
	v = _num(raw)
	frappe.get_doc(dict({"doctype": "T24 Balance Observation", "account": account_name, "account_number": aid, "source_field": "ONLINE.ACTUAL.BAL", "value_raw": raw or None,
		"value": v, "currency": _first(r, "currency", "ccy"), "effective_date": None, "meaning_verified": 0,
		"meaning": "Value of the column named ONLINE.ACTUAL.BAL (display class POSNEG) returned by %ACCOUNT. Not verified as available, working or closing balance.",
		"sign_convention": "Unverified (the column is displayed with a POS/NEG class; negative is not confirmed as overdrawn)",
		"temporal_basis": "Unverified: no balance date returned; retrieval time only (an online balance is presumably current)"}, **run.lineage("%ACCOUNT", criteria, "Observed; meaning unverified"))).insert(ignore_permissions=True)
	return True


def _link(run: Run, customer_id, account_name, aid, criteria):
	key = f"{run.connection}::{run.company}::{customer_id}::{aid}"
	cust = frappe.db.get_value("T24 Customer", {"t24_key": sync.make_key(run.connection, run.company, customer_id)})
	vals = dict({"link_key": key, "customer": cust, "customer_id": customer_id, "account": account_name, "account_id": aid, "relationship_type": "Owner (ACCOUNT.CUSTOMER)"},
		**run.lineage("%ACCOUNT", criteria, "Verified: returned by T24 for the selection CUSTOMER EQ customer id"))
	_, how = _upsert_doc("T24 Customer Account Link", "link_key", key, {k: v for k, v in vals.items() if k not in ("retrieved_on",)})
	return how


def extract_customer_accounts(run: Run, customer_ids: list[str]):
	cap = run.limits["accounts"]
	total = frappe.db.count("T24 Account", {"connection": run.connection, "ownership_status": ["!=", "Unresolved"]})
	products = {}
	for cid in customer_ids:
		if total >= cap:
			run.errors.append(f"Account cap {cap} reached; remaining customers not queried (coverage incomplete).")
			break
		crit = f"CUSTOMER:EQ={cid}"
		rows = run.call("%ACCOUNT", crit, "Relationship", expect=("@ID", "MNEMONIC", "ACCOUNT.OFFICER", "PRODUCT.CATEGORY", "CURRENCY", "PRODUCT"),
			limitations="The response has no customer, company, branch, status, opening date or last-transaction column; the customer is known only from the source-side selection.")
		src = run.sources[-1]
		imp = upd = skp = 0
		for r in rows:
			name, how = _store_account(run, r, crit, "Verified Customer", cid)
			if not name:
				skp += 1
				continue
			products.setdefault(_first(r, "product"), (cid, name))
			_link(run, cid, name, _first(r, "id", "account_id"), crit)
			_balance(run, name, _first(r, "id", "account_id"), r, crit)
			run.counts["retrieved"] += 1
			imp += how == "created"
			upd += how == "updated"
			skp += how == "unchanged"
			total += how == "created"
		run.record_source(src, imp, upd, skp)
	return products


def verify_product_is_category(run: Run, products: dict):
	"""PRODUCT is accepted as the category code only where T24 itself confirms it: the account is returned by a CATEGORY EQ <product> selection."""
	verified = {}
	for p, (cid, name) in products.items():
		if not p or not ID_RE.fullmatch(p):
			continue
		aid = frappe.db.get_value("T24 Account", name, "account_number")
		crit = f"CATEGORY:EQ={p},CUSTOMER:EQ={cid}"
		rows = run.call("%ACCOUNT", crit, "Relationship", limitations="Verification query: category and customer selected together.")
		src = run.sources[-1]
		ok = any(_first(r, "id", "account_id") == aid for r in rows)
		run.record_source(src, 0, 0, len(rows))
		if ok:
			verified[p] = True
	for p in verified:
		for n in frappe.get_all("T24 Account", filters={"connection": run.connection, "product": p, "category_code": ["in", ["", None]], "source_sync_log": run.log.name}, pluck="name"):
			frappe.db.set_value("T24 Account", n, {"category_code": p, "t24_category": frappe.db.get_value("T24 Category", {"t24_key": sync.make_key(run.connection, run.company, p)}) or ""}, update_modified=False)
	return verified


def extract_internal_accounts(run: Run, categories: list[str]):
	"""Category queries with an EMPTY CUSTOMER selection: T24 returns only accounts without a customer (verified by contrast on the live system)."""
	for c in categories:
		if not ID_RE.fullmatch(c):
			continue
		crit = f"CATEGORY:EQ={c},CUSTOMER:EQ="
		rows = run.call("%ACCOUNT", crit, "Account", limitations="Ownership 'internal' rests on the source-side selection CUSTOMER EQ (empty).")
		src = run.sources[-1]
		imp = upd = skp = 0
		for r in rows:
			name, how = _store_account(run, r, crit, "Verified Internal (no customer)", None, c)
			if not name:
				skp += 1
				continue
			_balance(run, name, _first(r, "id", "account_id"), r, crit)
			run.counts["retrieved"] += 1
			imp += how == "created"
			upd += how == "updated"
			skp += how == "unchanged"
		run.record_source(src, imp, upd, skp)


# ---------------------------------------------------------------- statement entries (bounded by account AND value-date window)
def extract_statements(run: Run, accounts: list[str], date_from: str, date_to: str):
	max_entries, stored = run.limits["statement_entries"], 0
	for aid in accounts[:run.limits["statement_accounts"]]:
		if stored >= max_entries:
			break
		if not ID_RE.fullmatch(aid) or not re.fullmatch(r"\d{8}", date_from) or not re.fullmatch(r"\d{8}", date_to):
			raise StopExtraction("Invalid account or date window")
		crit = f"ACCOUNT.NUMBER:EQ={aid},VALUE.DATE:GE={date_from},VALUE.DATE:LE={date_to}"
		rows = run.call("%STMT.ENTRY", crit, "Statement", limitations="No booking date, processing date, customer, narrative or reversal reference column is returned. The server applies the account and value-date window; the number of records cannot be limited at source.",
			expect=("@ID", "ACCOUNT.NUMBER", "AMOUNT.LCY", "EXCHANGE.RATE", "CURRENCY", "AMOUNT.FCY", "VALUE.DATE", "TRANS.REFERENCE", "TRANSACTION.CODE"))
		src = run.sources[-1]
		if stored + len(rows) > max_entries:
			run.errors.append(f"Entry cap {max_entries} would be exceeded by {aid}; its {len(rows)} entries were not stored (truncated by policy).")
			run.record_source(src, 0, 0, len(rows))
			continue
		imp = skp = 0
		acct = frappe.db.get_value("T24 Account", {"connection": run.connection, "account_number": aid})
		for r in rows:
			eid = _first(r, "id")
			if not eid:
				skp += 1
				continue
			key = f"{run.connection}::{run.company}::{eid}"
			if frappe.db.exists("T24 Statement Entry", {"entry_key": key}):
				skp += 1
				continue
			fcy, lcy = _first(r, "amount_fcy", "amount_fccy"), _first(r, "amount_lcy", "amount_lccy")
			frappe.get_doc(dict({"doctype": "T24 Statement Entry", "entry_key": key, "entry_id": eid, "account": acct, "account_number": _first(r, "account_number", "account") or aid,
				"currency": _first(r, "currency", "ccy"), "amount_fcy_raw": fcy, "amount_fcy": _num(fcy), "amount_lcy_raw": lcy, "amount_lcy": _num(lcy), "amount_sign": _sign(_num(fcy) if _num(fcy) is not None else _num(lcy)),
				"exchange_rate": _num(_first(r, "exchange_rate", "rate")), "value_date": _date(_first(r, "value_date")), "value_date_raw": _first(r, "value_date"),
				"trans_reference": mask_pan(_first(r, "trans_reference", "reference")), "transaction_code": _first(r, "transaction_code"), "balance_type": _first(r, "balance_type"),
				"soft_accounting": mask_pan(_first(r, "soft_acctng_dtls", "soft_accounting_details"))}, **run.lineage("%STMT.ENTRY", crit, "Verified criterion; sign convention unverified"))).insert(ignore_permissions=True)
			imp += 1
			stored += 1
			run.counts["retrieved"] += 1
		run.record_source(src, imp, 0, skp)
		run.counts["created"] += imp
	return stored


# ---------------------------------------------------------------- reference data
REFERENCE = {"Sector": "%SECTOR", "Industry": "%INDUSTRY", "Country": "%COUNTRY", "Currency": "%CURRENCY", "Company": "%COMPANY", "Customer Status": "%CUSTOMER.STATUS",
	"Account Officer": "%DEPT.ACCT.OFFICER", "Transaction Code": "%TRANSACTION", "Account Class": "%ACCOUNT.CLASS", "Posting Restriction": "%POSTING.RESTRICT", "Language": "%LANGUAGE", "Card Type": "%CARD.TYPE", "Card Status": "%CARD.STATUS", "Document Type": "%DOCUMENT.TYPE"}


def extract_reference(run: Run, types=None):
	for rtype, enq in REFERENCE.items():
		if types and rtype not in types:
			continue
		rows = run.call(enq, None, "Reference Data", limitations="Reference table read without selection (small table); the server cannot limit it.")
		src = run.sources[-1]
		imp = upd = skp = 0
		for r in rows:
			rid = _first(r, "id")
			if not rid:
				skp += 1
				continue
			desc = _first(r, "description", "crd_sts_des", "short_name", "name", "company_name", "narrative")
			other = {k: str(v).strip() for k, v in r.items() if isinstance(k, str) and v not in (None, "") and k not in ("id", "description", "crd_sts_des", "short_name", "name", "company_name", "narrative") and not k.startswith("_")}
			key = f"{run.connection}::{run.company}::{rtype}::{rid}"
			vals = dict({"ref_key": key, "ref_type": rtype, "ref_id": rid, "description": desc, "other_columns": str(other)[:900] if other else None}, **run.lineage(enq, None, "Verified"))
			_, how = _upsert_doc("T24 Reference Data", "ref_key", key, {k: v for k, v in vals.items() if k != "retrieved_on"})
			imp += how == "created"
			upd += how == "updated"
			skp += how == "unchanged"
			run.counts["retrieved"] += 1
		run.record_source(src, imp, upd, skp)


# ---------------------------------------------------------------- bank cards (read-only: %CARD.ISSUE selected by account)
def extract_cards(run: Run, account_numbers: list[str]):
	"""One %CARD.ISSUE query per account (`ACCOUNT:EQ=<account>`). The card id is the card number, so only a hash and a masked form are stored."""
	stored = 0
	for aid in account_numbers:
		if not ID_RE.fullmatch(aid or ""):
			raise StopExtraction("Invalid account reference")
		crit = f"ACCOUNT:EQ={aid}"
		rows = run.call("%CARD.ISSUE", crit, "Account", expect=("@ID", "CARD.STATUS", "ACCOUNT", "CURRENCY"),
			limitations="Only id, status, account and currency are returned: no expiry date, holder name, issue date or limits.")
		src = run.sources[-1]
		imp = upd = skp = 0
		for r in rows:
			cid = _first(r, "id")
			if not cid:
				skp += 1
				continue
			key = "sha256:" + hashlib.sha256(f"{run.connection}::{run.company}::{cid}".encode()).hexdigest()
			ctype = cid.split(".")[0] if "." in cid else None
			code = _first(r, "card_status")
			acct = frappe.db.get_value("T24 Account", {"connection": run.connection, "account_number": _first(r, "account") or aid})
			link = frappe.db.get_value("T24 Customer Account Link", {"connection": run.connection, "account_id": _first(r, "account") or aid}, "customer_id")
			raw_bal = _first(r, "online_actual_bal", "card_balance", "available_balance", "balance")
			card_bal = _num(raw_bal)
			vals = dict({"card_key": key, "masked_card": mask_pan(cid), "card_type": ctype,
				"card_type_name": frappe.db.get_value("T24 Reference Data", {"connection": run.connection, "ref_type": "Card Type", "ref_id": ctype}, "description") if ctype else None,
				"status_code": code, "status_description": frappe.db.get_value("T24 Reference Data", {"connection": run.connection, "ref_type": "Card Status", "ref_id": code}, "description") if code else None,
				"account": acct, "account_number": _first(r, "account") or aid, "currency": _first(r, "currency", "ccy"), "customer_id": link,
				"card_balance": card_bal, "card_balance_retrieved_on": now_datetime() if card_bal is not None else None},
				**{k: v for k, v in run.lineage("%CARD.ISSUE", crit, "Verified criterion; card details limited to the returned columns").items() if k != "retrieved_on"})
			cname, how = _upsert_doc("T24 Card", "card_key", key, vals)
			frappe.db.set_value("T24 Card", cname, "retrieved_on", now_datetime(), update_modified=False)
			run.counts["retrieved"] += 1
			imp += how == "created"
			upd += how == "updated"
			skp += how == "unchanged"
			stored += how == "created"
		run.record_source(src, imp, upd, skp)
	return stored


# ---------------------------------------------------------------- KYC document inventory (read-only: %CUST.DOCUMENT selected by customer id prefix)
def extract_documents(run: Run, customer_ids: list[str]):
	"""`%CUST.DOCUMENT` with `@ID:LK=<customer>...` (ids look like <customer>*<type>). Only the document TYPE and whether a reference exists are stored."""
	stored = 0
	for cid in customer_ids:
		if not ID_RE.fullmatch(cid or ""):
			raise StopExtraction("Invalid customer id")
		crit = f"@ID:LK={cid}..."
		rows = run.call("%CUST.DOCUMENT", crit, "Customer", expect=("@ID", "REFERENCE.NO"),
			limitations="Returns the document inventory only (type code, display-truncated, and a reference column); no identity numbers, issue/expiry dates or review status.")
		src = run.sources[-1]
		imp = upd = skp = 0
		for r in rows:
			rid = _first(r, "id") or ""
			if not rid.startswith(cid + "*"):  # LK may also match other customers whose id starts with the same digits
				skp += 1
				continue
			dtype = rid.split("*", 1)[1].strip()
			key = f"{run.connection}::{run.company}::{cid}::{dtype}"
			desc = frappe.db.get_value("T24 Reference Data", {"connection": run.connection, "ref_type": "Document Type", "ref_id": dtype}, "description")
			vals = dict({"doc_key": key, "customer_id": cid, "document_type": dtype, "type_description": desc, "has_reference": 1 if _first(r, "reference_no") else 0},
				**{k: v for k, v in run.lineage("%CUST.DOCUMENT", crit, "Verified criterion; inventory only").items() if k != "retrieved_on"})
			name, how = _upsert_doc("T24 Customer Document", "doc_key", key, vals)
			frappe.db.set_value("T24 Customer Document", name, "retrieved_on", now_datetime(), update_modified=False)
			run.counts["retrieved"] += 1
			imp += how == "created"
			upd += how == "updated"
			skp += how == "unchanged"
			stored += how == "created"
		run.record_source(src, imp, upd, skp)
	return stored


# ---------------------------------------------------------------- personal KYC profile (ONLY for groups explicitly authorized on the connection)
IDENTITY_MAP = {"date_of_birth": "date_of_birth", "age": "age", "gender": "gender", "marital_status": "maritial_status", "dependents": "no_of_dependents"}
ADDRESS_MAP = {"street": "street", "building_name": "building_name", "building_number": "building_no", "flat_number": "flat_no", "city": "town_city", "post_code": "post_code", "po_box": "pobox_no",
	"country": "country", "address_country": "address_country", "address_type": "address_type", "address_text": "address"}
CONTACT_MAP = {"residence_phone": "residence_phone_no", "office_phone": "office_phone_no", "mobile": "mobile_number", "email": "email", "fax": "fax", "preferred_channel": "preferred_channel",
	"communication_type": "communication_type", "internet_banking": "internet_banking", "mobile_banking": "mobile_banking", "secure_message": "secure_message"}


def kyc_authorization(connection):
	a = frappe.db.get_value("T24 KYC Authorization", {"connection": connection}, ["allow_identity", "allow_address", "allow_contact"], as_dict=True)
	return {"identity": bool(a and a.allow_identity), "address": bool(a and a.allow_address), "contact": bool(a and a.allow_contact)}


def extract_kyc_profile(run: Run, customer_ids: list[str]):
	"""Read-only: CUST.BASIC.SCV.PVT (identity/social) and CUSTOMER.ADDRESS.SCV (address and contact), each only if its group is authorized."""
	auth = kyc_authorization(run.connection)
	if not any(auth.values()):
		raise StopExtraction("No KYC group is authorized for this connection.")
	stored = 0
	for cid in customer_ids:
		if not ID_RE.fullmatch(cid or ""):
			raise StopExtraction("Invalid customer id")
		vals, fetched, ident_src, addr_src = {}, [], None, None
		if auth["identity"]:
			rows = run.call("CUST.BASIC.SCV.PVT", f"@ID:EQ={cid}", "Customer", limitations="Personal data: only fetched for an authorized group; restricted display.")
			run.record_source(run.sources[-1], 0, 0, len(rows))
			if rows:
				ident_src = "CUST.BASIC.SCV.PVT"
				fetched.append("identity")
				for f_, k in IDENTITY_MAP.items():
					vals[f_] = _first(rows[0], k)
		if auth["address"] or auth["contact"]:
			rows = run.call("CUSTOMER.ADDRESS.SCV", f"@ID:EQ={cid}", "Customer", limitations="Personal data: only fetched for an authorized group; restricted display.")
			run.record_source(run.sources[-1], 0, 0, len(rows))
			if rows:
				addr_src = "CUSTOMER.ADDRESS.SCV"
				for grp, mp in (("address", ADDRESS_MAP), ("contact", CONTACT_MAP)):
					if auth[grp]:
						fetched.append(grp)
						for f_, k in mp.items():
							vals[f_] = _first(rows[0], k)
		if not fetched:
			continue
		key = f"{run.connection}::{run.company}::{cid}"
		name = frappe.db.get_value("T24 Customer KYC Profile", {"kyc_key": key})
		doc = frappe.get_doc("T24 Customer KYC Profile", name) if name else frappe.new_doc("T24 Customer KYC Profile")
		doc.update({"kyc_key": key, "customer_id": cid, "connection": run.connection, "t24_company": run.company, "sync_log": run.log.name, "retrieved_on": now_datetime(),
			"identity_enquiry": ident_src or doc.identity_enquiry, "address_enquiry": addr_src or doc.address_enquiry})
		doc.groups_fetched = ", ".join(sorted(set((doc.groups_fetched or "").split(", ")) - {""} | set(fetched)))
		doc.update(vals)  # a value T24 now returns empty replaces the stored one
		doc.flags.ignore_permissions = True
		doc.save() if name else doc.insert()
		run.counts["retrieved"] += 1
		stored += not name
	return stored
