"""Transaction reconciliation evidence (READ-ONLY toward T24).

Only the existing verified enquiry paths and criteria are used (%STMT.ENTRY by ACCOUNT.NUMBER, %CATEG.ENTRY by PL.CATEGORY).
A successful response is historical T24 data, never proof that a local transaction was posted. "Reconciled" is reserved for verified
T24 execution with reliable final posting evidence and cannot be assigned while posting is disabled; "Potential Match" is the strongest
result this module can produce.
"""
import frappe
from frappe import _
from frappe.utils import now_datetime

from lbi_core_banking_integration import accounting_engine as engine
from lbi_core_banking_integration import financial_queue as fq
from lbi_core_banking_integration.t24 import reconcile as rc
from lbi_core_banking_integration.t24.client import get_client

STATUSES = ("Not Attempted", "Awaiting T24 Execution", "No Matching Entries", "Potential Match", "Ambiguous Match", "Amount Mismatch",
	"Currency Mismatch", "Date Mismatch", "Insufficient Evidence", "Verification Failed")
PRIORITY = ("Verification Failed", "Ambiguous Match", "Currency Mismatch", "Amount Mismatch", "Date Mismatch", "Insufficient Evidence",
	"Potential Match", "No Matching Entries")
RULES = ("1. Entries are retrieved only for the mapped target (internal account or P&L category) with the verified criteria. "
	"2. An entry matches only if reference, transaction code, currency, amount (currency amount), sign (debit negative) and value date all agree. "
	"3. Without a known T24 reference no entry can be matched (Insufficient Evidence). 4. Amount alone is never sufficient. "
	"5. The strongest possible result is Potential Match.")
LIMITATIONS = ("Historical T24 data. A successful enquiry does not prove that this local transaction was posted. Posting is disabled, so no T24 "
	"execution of this event exists. The debit/credit sign convention is unverified unless site config t24_sign_convention_verified is set. "
	"An authorized DATA.CAPTURE batch is not used as posting evidence.")


def match_line(expected: dict, entries: list, reference, sign_verified=None) -> tuple:
	"""Pure function. expected: transaction_code, direction, amount, currency, date (ISO). Returns (status, entry_ids, message)."""
	sign_verified = rc.sign_convention_verified() if sign_verified is None else sign_verified
	if not entries:
		return "No Matching Entries", [], "T24 returned no entries for the target."
	if not reference:
		return "Insufficient Evidence", [], "Entries exist for the target but no T24 transaction reference is known for this event; nothing can be matched."
	cands = [e for e in entries if e["reference"] == reference and e["transaction_code"] == str(expected["transaction_code"])]
	if not cands:
		return "No Matching Entries", [], f"No entry carries reference {reference} with transaction code {expected['transaction_code']}."
	cur = [e for e in cands if e["currency"] == expected["currency"]]
	if not cur:
		return "Currency Mismatch", [e["entry_id"] for e in cands], "The entry currency differs from the expected currency."
	want = round(float(expected["amount"]), 2)
	amt = [e for e in cur if e["amount_fcy"] is not None and round(abs(e["amount_fcy"]), 2) == want]
	if not amt:
		return "Amount Mismatch", [e["entry_id"] for e in cur], "The amount differs from the expected amount."
	neg = (expected["direction"] == "Debit") == rc.DEBIT_IS_NEGATIVE
	signed = [e for e in amt if (e["amount_fcy"] < 0) == neg]
	if not signed:
		return "Amount Mismatch", [e["entry_id"] for e in amt], "The sign does not match the expected debit/credit direction."
	if expected.get("date"):
		dated = [e for e in signed if e.get("value_date") in (None, expected["date"])]
		if not dated:
			return "Date Mismatch", [e["entry_id"] for e in signed], "The value date differs from the posting date."
		if any(e.get("value_date") is None for e in dated) and not all(e.get("value_date") for e in dated):
			return "Insufficient Evidence", [e["entry_id"] for e in dated], "The entry has no value date to compare (category entries carry none)."
		signed = dated
	if len(signed) > 1:
		return "Ambiguous Match", [e["entry_id"] for e in signed], f"{len(signed)} identical entries match."
	if not sign_verified:
		return "Insufficient Evidence", [signed[0]["entry_id"]], "Attributes match, but the debit/credit sign convention is unverified."
	return "Potential Match", [signed[0]["entry_id"]], "All compared attributes agree; this is historical data, not proof of posting."


def overall(statuses: list) -> str:
	if not statuses:
		return "Not Attempted"
	s = set(statuses)
	if len(s) == 1:
		return statuses[0]
	for st in PRIORITY:
		if st in s:
			return st
	return "Insufficient Evidence"


def latest_status(event_names: list) -> dict:
	out = {n: "Not Attempted" for n in event_names}
	if not event_names:
		return out
	for r in frappe.get_all("T24 Reconciliation Evidence", filters={"event": ["in", event_names]}, fields=["event", "reconciliation_status", "creation"], order_by="creation asc, name asc"):
		out[r.event] = r.reconciliation_status
	return out


@frappe.whitelist()
def run_evidence_check(event: str):
	return run_check(event)


def run_check(event: str, client=None):
	"""Read-only. Retrieves historical T24 entries for the event's targets and records the evidence. Never retries, never posts."""
	ev = fq._event(event, fq.ADMIN_ROLES)
	if ev.cancellation_status == "Cancelled" or not ev.posting_batch or not frappe.db.exists("T24 Posting Batch", ev.posting_batch):
		return _store(ev, "Not Attempted", [], [], [], _("No active posting batch to reconcile."), "Proposed posting information", None)
	b = frappe.get_doc("T24 Posting Batch", ev.posting_batch)
	conf = engine.company_t24(ev.company) or {}
	lines, enquiries, ids, statuses = [], [], [], []
	try:
		client = client or get_client(b.connection)
		sv = rc.sign_convention_verified()
		for side, rows in (("Debit", b.debit_entries), ("Credit", b.credit_entries)):
			for r in rows:
				m = frappe.db.get_value("T24 Account Mapping", r.mapping, ["t24_target_type", "t24_account", "t24_category", "transaction_code", "direction", "t24_company"], as_dict=True) if r.mapping else None
				if not m:
					statuses.append("Insufficient Evidence")
					lines.append(f"{side} {r.erpnext_account}: no mapping")
					continue
				if m.t24_company and conf.get("t24_company_id") and m.t24_company != conf["t24_company_id"]:
					statuses.append("Verification Failed")
					lines.append(f"{side} {r.erpnext_account}: T24 company mismatch")
					continue
				if m.t24_target_type == "P&L Category":
					target = frappe.db.get_value("T24 Category", m.t24_category, "category_code")
					entries = rc.category_entries(client, category=target)
					enquiries.append(f"%CATEG.ENTRY PL.CATEGORY:EQ={target} -> {len(entries)} entries")
				else:
					target = frappe.db.get_value("T24 Account", m.t24_account, "t24_record_id")
					entries = rc.statement_entries(client, target)
					enquiries.append(f"%STMT.ENTRY ACCOUNT.NUMBER:EQ={target} -> {len(entries)} entries")
				st, entry_ids, msg = match_line({"transaction_code": m.transaction_code, "direction": m.direction, "amount": r.amount, "currency": b.currency,
					"date": str(ev.posting_date) if ev.posting_date else None}, entries, b.t24_batch_reference, sv)
				statuses.append(st)
				ids += entry_ids
				lines.append(f"{side} {target} {m.transaction_code}: {st} - {msg}")
		result = overall(statuses)
		if result == "No Matching Entries" and ev.queue_status == "Approved - Posting On Hold":
			result = "Awaiting T24 Execution"
	except Exception as e:  # a failed enquiry is reported, never retried
		return _store(ev, "Verification Failed", enquiries, ids, lines + [f"{type(e).__name__}: {str(e)[:200]}"], _("The read-only enquiry failed."), "Local accounting evidence", b)
	return _store(ev, result, enquiries, ids, lines, None, "Historical T24 data" if ids or any("entries" in x and "-> 0" not in x for x in enquiries) else "Proposed posting information", b)


def _store(ev, result, enquiries, ids, lines, note, klass, batch):
	conn = batch.connection if batch else frappe.db.get_value("Company", ev.company, "t24_connection")
	doc = frappe.get_doc({"doctype": "T24 Reconciliation Evidence", "event": ev.name, "posting_batch": ev.posting_batch, "company": ev.company, "connection": conn,
		"t24_company": ev.t24_company, "reconciliation_status": result, "evidence_class": klass, "retrieved_on": now_datetime(), "checked_by": frappe.session.user,
		"enquiries": "\n".join(enquiries) or None, "t24_entry_ids": ", ".join(dict.fromkeys(ids))[:1000] or None,
		"source_reference": f"{ev.source_doctype} {ev.source_name}", "matching_rules": RULES, "line_results": "\n".join(lines)[:2000] or None,
		"limitations": (note + " " if note else "") + LIMITATIONS}).insert(ignore_permissions=True)
	fq.audit(ev, "Reconciliation Evidence", ev.queue_status, ev.queue_status, result, {"evidence": doc.name})
	return {"evidence": doc.name, "reconciliation_status": result}
