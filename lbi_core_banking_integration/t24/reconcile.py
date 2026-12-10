"""Read-only financial verification and reconciliation helpers.

Only fixed, verified enquiries are used and only with the verified selection
criteria below. Nothing here writes to T24 or to ERPNext financial records.
A successful enquiry is NOT proof of posting; a result is "Fully Matched" only
when every compared attribute agrees and the sign convention is verified.
"""
import re
from datetime import datetime

import frappe
from frappe import _

from . import parsers

MAX_ROWS = 50  # rows kept/returned from one enquiry; larger results are refused (never silently truncated)
ACCOUNT_RE = re.compile(r"^[A-Z0-9]{3,30}$")
CATEGORY_RE = re.compile(r"^\d{4,6}$")
ENTRY_ID_RE = re.compile(r"^\d{6,20}\.\d{1,8}$")
BATCH_RE = re.compile(r"^[A-Z]{2}\d{8,20}$")

STATUSES = ("Not Checked", "No Matching Entries", "Partially Matched", "Fully Matched", "Amount Mismatch",
	"Currency Mismatch", "Reference Mismatch", "Possible Duplicate", "Inconclusive", "Verification Failed")

# T24 shows debits as negative amounts in the observed journal (D / -17.30). That is evidence from one
# journal row, not a verified rule for STMT/CATEG entries, so it must be confirmed (site config
# t24_sign_convention_verified = 1) before a match can be called Fully Matched.
DEBIT_IS_NEGATIVE = True


def sign_convention_verified() -> bool:
	return bool(frappe.conf.get("t24_sign_convention_verified"))


def num(v):
	v = (v or "").strip().replace(",", "")
	try:
		return float(v)
	except ValueError:
		return None


def to_date(v):
	v = (v or "").strip()
	for fmt in ("%d %b %Y", "%Y%m%d", "%Y-%m-%d"):
		try:
			return datetime.strptime(v, fmt).date().isoformat()
		except ValueError:
			pass
	return None


def norm_entry(r: dict, kind: str) -> dict:
	g = lambda k: (r.get(k) or "").strip()
	e = {"entry_id": g("id"), "amount_lcy": num(g("amount_lcy")), "amount_fcy": num(g("amount_fcy")),
		"currency": g("currency"), "reference": g("trans_reference"), "transaction_code": g("transaction_code"),
		"kind": kind}
	if kind == "statement":
		e.update(account=g("account_number"), value_date=to_date(g("value_date")), exchange_rate=num(g("exchange_rate")))
	else:
		e.update(category=g("pl_category").replace("-", ""), product=g("product_category"), department=g("account_officer"))
	return e


def _run(client, enquiry, criteria):
	rows = parsers.parse_enquiry_response(client.enquiry(enquiry, criteria))
	if len(rows) > MAX_ROWS:
		frappe.throw(_("{0} returned more than {1} records; add a narrower verified filter.").format(enquiry, MAX_ROWS))
	return rows


def statement_entries(client, account: str) -> list[dict]:
	if not ACCOUNT_RE.match(account or ""):
		frappe.throw(_("Invalid T24 account number."))
	return [norm_entry(r, "statement") for r in _run(client, "%STMT.ENTRY", f"ACCOUNT.NUMBER:EQ={account}")]


def category_entries(client, category: str | None = None, entry_id: str | None = None) -> list[dict]:
	"""Verified filters: @ID (a single known entry) and PL.CATEGORY. A category is only accepted when the
	caller states it is an expected reconciliation target (``expected_scan``) – the UI preview needs an entry id."""
	if entry_id:
		if not ENTRY_ID_RE.match(entry_id):
			frappe.throw(_("Invalid entry ID."))
		crit = f"@ID:EQ={entry_id}"
	elif category:
		if not CATEGORY_RE.match(category):
			frappe.throw(_("Invalid P&L category."))
		crit = f"PL.CATEGORY:EQ={category}"
	else:
		frappe.throw(_("An entry ID or a P&L category is required."))
	out = [norm_entry(r, "category") for r in _run(client, "%CATEG.ENTRY", crit)]
	_mark_pl(client, {e["category"] for e in out if e.get("category")})
	return out


def _mark_pl(client, codes):
	"""Evidence-based classification: a category for which %CATEG.ENTRY returned entries is a P&L category."""
	conn = getattr(getattr(client, "s", None), "name", None)
	if not conn:
		return
	for code in codes:
		name = frappe.db.get_value("T24 Category", {"connection": conn, "category_code": code})
		if name:
			frappe.db.set_value("T24 Category", name, {"classification": "Profit and Loss",
				"classification_source": "T24 %CATEG.ENTRY returned entries for this category"}, update_modified=False)


def batch_state(client, batch_id: str) -> dict:
	"""Batch balance, authorization and posting are kept as three separate states."""
	if not BATCH_RE.match(batch_id or ""):
		frappe.throw(_("Invalid batch reference."))
	ctl = _run(client, "%DC.BATCH.CONTROL", f"@ID:EQ={batch_id}")
	# DATA.CAPTURE.BATCH has no verified selection field; it is read without criteria (small, capped) and filtered in memory.
	b = [r for r in _run(client, "DATA.CAPTURE.BATCH", None) if (r.get("id") or "").strip() == batch_id]
	if not ctl and not b:
		return {"batch": batch_id, "found": False, "note": "Batch not found."}
	c, d = (ctl[0] if ctl else {}), (b[0] if b else {})
	g = lambda r, k: (r.get(k) or "").strip()
	st = g(d, "record_status")
	items_used = g(d, "items_used") or g(c, "items_used")
	out = {"batch": batch_id, "found": True, "items_used": items_used, "items_not_authorized": g(c, "items_not_auth"),
		"lcy_debit": g(d, "lcy_amount_debit") or g(c, "lcy_amount_debit"), "lcy_credit": g(d, "lcy_amount_credit"),
		"balanced": g(d, "balanced") or None, "record_status": st or None, "position_type": g(d, "position_type"),
		"posting": "Not verified (no enquiry confirms GL posting)"}
	out["authorization"] = {"INAU": "Not authorised (INAU)", "IAUT": "Authorised (IAUT, per record status)"}.get(st, st or "Unknown")
	notes = []
	if out["balanced"] == "YES" and (items_used or "0").strip() in ("", "0"):
		notes.append("Balanced=YES but the batch is empty: not evidence of posting.")
	if out["balanced"] == "NO" and st == "IAUT":
		notes.append("Authorised but unbalanced: not successfully reconciled.")
	if out["balanced"] is None:
		notes.append("Balance not returned: Inconclusive.")
	out["notes"] = notes
	return out


def compare_line(expected: dict, entries: list[dict], reference: str | None, sign_verified: bool | None = None) -> dict:
	"""expected: {target, kind, transaction_code, direction, amount, currency, company?, date?}.
	Returns {status, matched_entry, message}. Pure function (no I/O) so it can be tested with synthetic entries."""
	sign_verified = sign_convention_verified() if sign_verified is None else sign_verified
	if not entries:
		return {"status": "No Matching Entries", "matched_entry": None, "message": "T24 returned no entries for the target."}
	if not reference:
		return {"status": "Inconclusive", "matched_entry": None,
			"message": "Entries exist for the target but no expected T24 reference is known; matching on amount alone is not accepted."}
	same_ref = [e for e in entries if e["reference"] == reference]
	if not same_ref:
		return {"status": "Reference Mismatch", "matched_entry": None, "message": f"No entry carries reference {reference}."}
	same_code = [e for e in same_ref if e["transaction_code"] == str(expected["transaction_code"])]
	if not same_code:
		return {"status": "Reference Mismatch", "matched_entry": None, "message": "Reference found but with a different transaction code."}
	cur = [e for e in same_code if e["currency"] == expected["currency"]]
	if not cur:
		return {"status": "Currency Mismatch", "matched_entry": same_code[0]["entry_id"],
			"message": f"Entry currency {same_code[0]['currency']} differs from expected {expected['currency']}."}
	want = round(float(expected["amount"]), 2)
	amt = [e for e in cur if e["amount_fcy"] is not None and round(abs(e["amount_fcy"]), 2) == want]
	if not amt:
		return {"status": "Amount Mismatch", "matched_entry": cur[0]["entry_id"], "message": "Amount differs from the expected amount."}
	if expected.get("date"):
		dated = [e for e in amt if e.get("value_date") == expected["date"]]
		if not dated:
			return {"status": "Inconclusive", "matched_entry": amt[0]["entry_id"],
				"message": "Accounting date could not be confirmed against the entry value date."}
		amt = dated
	neg_expected = (expected["direction"] == "Debit") == DEBIT_IS_NEGATIVE
	signed = [e for e in amt if (e["amount_fcy"] < 0) == neg_expected]
	if not signed:
		return {"status": "Amount Mismatch", "matched_entry": amt[0]["entry_id"], "message": "Sign does not match the expected debit/credit direction."}
	if len(signed) > 1:
		return {"status": "Possible Duplicate", "matched_entry": signed[0]["entry_id"], "message": f"{len(signed)} identical entries found."}
	if not sign_verified:
		return {"status": "Inconclusive", "matched_entry": signed[0]["entry_id"],
			"message": "Entry matches, but the T24 sign convention for debit/credit is not verified."}
	return {"status": "Fully Matched", "matched_entry": signed[0]["entry_id"], "message": "All compared attributes agree."}


def overall_status(statuses: list[str]) -> str:
	if not statuses:
		return "Not Checked"
	s = set(statuses)
	for worst in ("Verification Failed", "Possible Duplicate"):
		if worst in s:
			return worst
	if len(s) == 1:
		return statuses[0]
	if "Fully Matched" in s:
		return "Partially Matched"
	for st in ("Inconclusive", "Currency Mismatch", "Amount Mismatch", "Reference Mismatch"):
		if st in s:
			return st
	return "No Matching Entries"
