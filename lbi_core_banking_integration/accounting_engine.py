"""Central accounting integration engine (LOCAL ONLY: nothing here talks to T24 or changes ERPNext accounting).

Architecture
  source adapter (per ERPNext source document)  ->  common source dict  ->  evaluate() (mapping, currency, company, balance,
  duplicates, classification, GL cross-check)  ->  T24 Accounting Event (one per source document, idempotent)  ->
  T24 Posting Batch (the existing model; one batch per event)  ->  dry run  ->  status.

Only the "Journal Entry" adapter exists. Other sources that post GL Entries directly (Purchase Invoice, Payment Entry,
Stock Entry, Expense Claim, Asset Capitalization ...) must register an adapter on the SOURCE document, keyed by
(company, source doctype, source name). GL Entry rows are never captured as separate events, so a Journal Entry and the GL
Entries it generated are one financial event. Depreciation Journal Entries go through the same engine; the asset layer
(asset_integration) only adds asset context (T24 Asset Event) and links to the central event.
"""
import hashlib
import json

import frappe
from frappe import _
from frappe.utils import add_days, flt, getdate, nowdate, now_datetime

MANAGE_ROLES = ("System Manager", "T24 Integration Manager", "Accounts Manager")
VIEW_ROLES = MANAGE_ROLES + ("Accounts User", "T24 Posting Maker", "T24 Posting Checker", "T24 Integration Auditor")
SCAN_LIMIT = 200
VALIDATORS = {}  # voucher_type -> [callable(src) -> list[str]] (asset layer registers depreciation checks)


def _manage():
	frappe.only_for(MANAGE_ROLES)


def _view():
	frappe.only_for(VIEW_ROLES)


def company_t24(company: str):
	return frappe.db.get_value("Company", company, ["t24_company_id", "t24_connection", "default_currency"], as_dict=True)


def t24_enabled_companies():
	return frappe.get_all("Company", filters={"t24_company_id": ["is", "set"]}, pluck="name")


# ------------------------------------------------------------------ source adapters
def _dimension_fields():
	try:
		from erpnext.accounts.doctype.accounting_dimension.accounting_dimension import get_accounting_dimensions
		return list(get_accounting_dimensions())
	except Exception:
		return []


def extract_journal_entry(je) -> dict:
	"""Read the accounting values ERPNext produced. Nothing is recalculated."""
	company_ccy = frappe.db.get_value("Company", je.company, "default_currency")
	dims = _dimension_fields()
	lines, ccys = [], set()
	for r in je.accounts:
		d_ac, c_ac = flt(r.debit_in_account_currency, 2), flt(r.credit_in_account_currency, 2)
		if not d_ac and not c_ac:
			continue
		ccys.add(r.account_currency or company_ccy)
		cat = None
		if r.reference_type == "Asset" and r.reference_name:
			cat = frappe.db.get_value("Asset", r.reference_name, "asset_category")
		lines.append({"row": r.name, "idx": r.idx, "account": r.account, "direction": "Debit" if d_ac else "Credit",
			"amount": d_ac or c_ac, "base_amount": flt(r.debit, 2) or flt(r.credit, 2), "currency": r.account_currency or company_ccy,
			"exchange_rate": flt(r.exchange_rate), "cost_center": r.cost_center, "reference_type": r.reference_type,
			"reference_name": r.reference_name, "asset_category": cat, "dimensions": {k: r.get(k) for k in dims if r.get(k)}})
	debit = flt(sum(l["base_amount"] for l in lines if l["direction"] == "Debit"), 2)
	credit = flt(sum(l["base_amount"] for l in lines if l["direction"] == "Credit"), 2)
	assets = {l["reference_name"] for l in lines if l["reference_type"] == "Asset" and l["reference_name"]}
	cc = {l["cost_center"] for l in lines if l["cost_center"]}
	src = {"company": je.company, "source_doctype": "Journal Entry", "source_name": je.name, "source_event_type": je.voucher_type,
		"source_doc_status": {0: "Draft", 1: "Submitted", 2: "Cancelled"}[je.docstatus], "posting_date": je.posting_date,
		"finance_book": je.finance_book or "", "currency": company_ccy, "lines": lines, "debit": debit, "credit": credit,
		"account_currencies": sorted(ccys), "multi_currency": bool(je.multi_currency or ccys - {company_ccy}),
		"cost_center": next(iter(cc)) if len(cc) == 1 else ("Multiple" if cc else ""), "amended_from": je.amended_from,
		"assets": sorted(assets), "reversal_of": je.get("reversal_of")}
	src["fingerprint"] = fingerprint(src)
	return src


SOURCE_ADAPTERS = {"Journal Entry": extract_journal_entry}


def fingerprint(src: dict) -> str:
	rows = [[l["account"], l["direction"], l["amount"], l["base_amount"], l["currency"], l["exchange_rate"], l["cost_center"],
		l["reference_type"], l["reference_name"]] for l in src["lines"]]
	payload = json.dumps([src["company"], src["source_doctype"], src["source_name"], str(src["posting_date"]), src["finance_book"],
		src["source_event_type"], rows], sort_keys=True, default=str)
	return hashlib.sha256(payload.encode()).hexdigest()


def event_key(company, doctype, name):
	return f"{company}|{doctype}|{name}"


def gl_check(src):
	"""ERPNext's GL is the ledger of record: the Journal Entry totals must equal what it posted (merging of similar heads
	changes rows, not totals)."""
	gl = frappe.db.sql("select sum(debit), sum(credit) from `tabGL Entry` where voucher_type=%s and voucher_no=%s and is_cancelled=0",
		(src["source_doctype"], src["source_name"]))[0]
	d, c = flt(gl[0], 2), flt(gl[1], 2)
	if d != src["debit"] or c != src["credit"]:
		return [_("General Ledger totals ({0} / {1}) differ from the Journal Entry ({2} / {3}).").format(d, c, src["debit"], src["credit"])]
	return []


# ------------------------------------------------------------------ mapping resolution (existing T24 Account Mapping DocType)
MAPPING_FIELDS = ["name", "asset_category", "t24_target_type", "t24_account", "t24_category", "t24_company", "currency",
	"transaction_code", "direction", "mapping_status", "verification_status", "approval_status", "validation_message"]


def candidate_mappings(company, account, direction, asset_category):
	"""Context-specific (asset category) mapping first, otherwise the generic one; two hits are ambiguous."""
	base = {"erpnext_company": company, "erpnext_account": account, "direction": direction}
	if asset_category:
		specific = frappe.get_all("T24 Account Mapping", filters=dict(base, asset_category=asset_category), fields=MAPPING_FIELDS)
		if specific:
			return specific
	return frappe.get_all("T24 Account Mapping", filters=dict(base, asset_category=["is", "not set"]), fields=MAPPING_FIELDS)


def evaluate(src: dict, asset_category: str | None = None, extra_validation=True) -> dict:
	"""{'mappings': {line index: mapping}, 'missing': [], 'validation': [], 'pending': [], 'blockers': []}"""
	res = {"mappings": {}, "missing": [], "validation": [], "pending": [], "blockers": []}
	conf = company_t24(src["company"])
	if not conf or not conf.t24_company_id:
		res["validation"].append(_("Company {0} is not configured for T24 (no T24 Company ID).").format(src["company"]))
		return res
	if not conf.t24_connection:
		res["validation"].append(_("Company {0} has no T24 connection profile.").format(src["company"]))
	else:
		conn_company = frappe.db.get_value("T24 Connection Settings", conf.t24_connection, "company_id")
		if conn_company and conn_company != conf.t24_company_id:
			res["validation"].append(_("Company T24 ID {0} differs from the connection profile company {1}.").format(conf.t24_company_id, conn_company))
	if flt(src["debit"], 2) != flt(src["credit"], 2) or not src["debit"]:
		res["validation"].append(_("Journal Entry is not balanced (debit {0}, credit {1}).").format(src["debit"], src["credit"]))
	if not src.get("posting_date"):
		res["validation"].append(_("Posting date is missing."))
	if src.get("multi_currency"):
		res["validation"].append(_("Multi-currency entry ({0}): foreign-currency mappings and T24 posting semantics are unverified, so it is not ready for posting. No conversion is made.").format(", ".join(src.get("account_currencies") or [])))
		res["blockers"].append(_("Multi-currency posting semantics in T24 are unverified."))
	if src.get("reversal_of"):
		res["blockers"].append(_("This entry reverses {0}; T24 reversal handling is not implemented.").format(src["reversal_of"]))
	if len(src["lines"]) > 2:
		res["blockers"].append(_("Multi-line entry: atomic posting of {0} lines in one T24 transaction is unverified; the batch must never be split.").format(len(src["lines"])))
	if extra_validation:
		for fn in VALIDATORS.get(src.get("source_event_type"), []):
			res["validation"] += fn(src)
	if src.get("multi_currency"):
		return res  # mappings are not evaluated for foreign currency
	for i, l in enumerate(src["lines"]):
		tag = f"{l['direction']} {l['account']}"
		if l["currency"] and l["currency"] != src["currency"]:
			res["validation"].append(_("{0}: account currency {1} differs from the company currency {2}.").format(tag, l["currency"], src["currency"]))
		ms = candidate_mappings(src["company"], l["account"], l["direction"], l.get("asset_category") or asset_category)
		if not ms:
			res["missing"].append(_("{0}: no T24 Account Mapping.").format(tag))
			continue
		if len(ms) > 1:
			res["validation"].append(_("{0}: ambiguous mapping ({1}).").format(tag, ", ".join(m.name for m in ms)))
			continue
		m = ms[0]
		res["mappings"][i] = m
		if m.mapping_status != "Validated":
			res["validation"].append(_("{0}: mapping {1} is {2} ({3}).").format(tag, m.name, m.mapping_status, (m.validation_message or "").replace("\n", " ")))
		if m.currency and m.currency != src["currency"]:
			res["validation"].append(_("{0}: mapping currency {1} differs from {2}.").format(tag, m.currency, src["currency"]))
		if m.t24_company and m.t24_company != conf.t24_company_id:
			res["validation"].append(_("{0}: mapping T24 company {1} differs from the company's {2}.").format(tag, m.t24_company, conf.t24_company_id))
		if not (m.transaction_code or "").strip():
			res["validation"].append(_("{0}: mapping {1} has no transaction code.").format(tag, m.name))
		if m.t24_target_type == "P&L Category":
			klass = frappe.db.get_value("T24 Category", m.t24_category, "classification") if m.t24_category else None
			if klass != "Profit and Loss":
				res["pending"].append(_("{0}: T24 category classification is {1} (unverified).").format(tag, klass or "Unknown"))
		if m.verification_status != "Verified":
			res["pending"].append(_("{0}: mapping {1} is not Verified.").format(tag, m.name))
		if m.approval_status != "Approved":
			res["pending"].append(_("{0}: mapping {1} is {2}, not Approved.").format(tag, m.name, m.approval_status))
	return res


BATCH_BLOCKING = ("Duplicate", "ambiguous", "not configured", "connection profile", "not balanced", "Multi-currency", "differ from the Journal Entry")


def status_and_batch(src, res, create_batch, current_batch, key):
	reasons = res["missing"] + res["validation"] + res["pending"]
	if res["missing"]:
		return "Missing Mapping", reasons, current_batch
	complete = len(res["mappings"]) == len(src["lines"]) and len(src["lines"]) >= 2
	if res["validation"] and not complete:
		return "Validation Failed", reasons, current_batch
	batch = current_batch
	if create_batch and complete and not any(any(w in m for w in BATCH_BLOCKING) for m in res["validation"]):
		batch = prepare_batch(src, res, key)
		bdoc = frappe.get_doc("T24 Posting Batch", batch)
		for e in (bdoc.error_message or "").split("\n"):
			if e and not any(e.split(": ", 1)[-1][:25] in r for r in reasons):
				reasons.append(f"[batch] {e}")
		if res["validation"]:
			return "Validation Failed", reasons, batch
		if res["pending"]:
			reasons.insert(0, _("PREVIEW ONLY: candidate (unapproved/unverified) mappings; not ready for posting."))
			return "Pending Mapping Approval", reasons, batch
		return ("Dry Run Completed" if bdoc.verification_status == "Dry Run Passed" else "Validation Failed"), reasons, batch
	if res["validation"]:
		return "Validation Failed", reasons, batch
	return ("Pending Mapping Approval" if res["pending"] else "Draft Posting Batch"), reasons, batch


def prepare_batch(src, res, key):
	conf = company_t24(src["company"])
	prefix = "ASSET-DEP" if src["source_event_type"] == "Depreciation Entry" else "JE"
	ref = f"{prefix}-{hashlib.sha1(key.encode()).hexdigest()[:10].upper()}-{src['source_name']}"
	name = frappe.db.get_value("T24 Posting Batch", {"external_reference": ref})
	doc = frappe.get_doc("T24 Posting Batch", name) if name else frappe.new_doc("T24 Posting Batch")
	doc.update({"external_reference": ref, "connection": conf.t24_connection, "company": src["company"], "currency": src["currency"]})
	if src["source_doctype"] == "Journal Entry":
		doc.journal_entry = src["source_name"]
	doc.set("debit_entries", [])
	doc.set("credit_entries", [])
	for i, l in enumerate(src["lines"]):  # one batch entry per source row, never merged or split
		doc.append("debit_entries" if l["direction"] == "Debit" else "credit_entries", {
			"erpnext_account": l["account"], "asset_category": l.get("asset_category"), "amount": l["amount"],
			"mapping": res["mappings"][i].name, "source_row": l["row"], "source_reference": f"{src['source_doctype']} {src['source_name']}"})
	doc.flags.ignore_permissions = True
	doc.save() if name else doc.insert()
	return doc.name


# ------------------------------------------------------------------ central processing
def process_source(doctype: str, name: str, create_batch: bool = True) -> str:
	"""Idempotent: one T24 Accounting Event per (company, source doctype, source name)."""
	prev_flag = frappe.flags.get("t24_engine_running")
	frappe.flags.t24_engine_running = True
	try:
		return _process_source(doctype, name, create_batch)
	finally:
		frappe.flags.t24_engine_running = prev_flag


def _process_source(doctype: str, name: str, create_batch: bool = True) -> str:
	adapter = SOURCE_ADAPTERS.get(doctype)
	if not adapter:
		raise NotImplementedError(_("No T24 integration adapter exists yet for {0}.").format(doctype))
	doc = frappe.get_doc(doctype, name)
	if doc.docstatus == 2:
		return cancel_source(doctype, name)
	if doc.docstatus != 1:
		raise ValueError(_("Only submitted documents are processed; use the preview for drafts."))
	if not (company_t24(doc.company) or {}).get("t24_company_id"):
		raise ValueError(_("Company {0} is not configured for T24.").format(doc.company))
	src = adapter(doc)
	key = event_key(src["company"], doctype, name)
	ename = frappe.db.get_value("T24 Accounting Event", {"event_key": key})
	ev = frappe.get_doc("T24 Accounting Event", ename) if ename else frappe.new_doc("T24 Accounting Event")
	prev_status = ev.integration_status if ename else None
	now = now_datetime()
	changed = bool(ename and ev.fingerprint and ev.fingerprint != src["fingerprint"])
	res = evaluate(src)
	res["validation"] += gl_check(src)
	if changed:
		res["validation"].append(_("The source document changed after it was captured (fingerprint mismatch); create an amended document instead."))
	status, reasons, batch = status_and_batch(src, res, create_batch and not changed, ev.get("posting_batch"), key)
	ev.update({"event_key": key, "company": src["company"], "t24_company": company_t24(src["company"]).t24_company_id,
		"source_doctype": doctype, "source_name": name, "source_event_type": src["source_event_type"], "source_doc_status": "Submitted",
		"posting_date": src["posting_date"], "company_currency": src["currency"], "account_currencies": ", ".join(src["account_currencies"]),
		"multi_currency": 1 if src["multi_currency"] else 0, "finance_book": src["finance_book"], "cost_center": src["cost_center"],
		"total_debit": src["debit"], "total_credit": src["credit"], "difference": flt(src["debit"] - src["credit"], 2),
		"integration_status": status, "posting_batch": batch, "last_attempt": now, "processing_error": 0,
		"cancellation_status": "Active", "error_details": "\n".join(reasons) or None,
		"mapping_status": ("Not Evaluated" if src["multi_currency"] else "Missing" if res["missing"] else
			"Ambiguous" if any("ambiguous" in m for m in res["validation"]) else "Pending" if res["pending"] else "Complete"),
		"validation_status": "Failed" if res["validation"] else ("Incomplete" if res["missing"] or res["pending"] else "Passed"),
		"posting_blockers": "\n".join(res["blockers"] + [_("Financial posting is disabled.")])})
	if not ename:
		ev.first_processed = now
		ev.fingerprint = src["fingerprint"]
		ev.snapshot = json.dumps({"lines": [{k: l[k] for k in ("row", "account", "direction", "amount", "base_amount", "currency", "exchange_rate", "cost_center",
			"reference_type", "reference_name")} for l in src["lines"]]}, default=str)
		if src.get("amended_from"):
			ev.amended_from_event = frappe.db.get_value("T24 Accounting Event", {"event_key": event_key(src["company"], doctype, src["amended_from"])})
	ev.flags.ignore_permissions = True
	ev.flags.source_changed = changed
	ev.save() if ename else ev.insert()
	from lbi_core_banking_integration import financial_queue as queue
	queue.on_processed(ev, prev_status, not ename)
	return ev.name


def cancel_source(doctype: str, name: str) -> str | None:
	"""Source cancelled: event -> Source Cancelled, batch invalidated, readiness removed, audit trail kept. No T24 reversal."""
	names = frappe.get_all("T24 Accounting Event", filters={"source_doctype": doctype, "source_name": name}, pluck="name")
	for n in names:
		ev = frappe.get_doc("T24 Accounting Event", n)
		ev.update({"source_doc_status": "Cancelled", "cancellation_status": "Cancelled", "integration_status": "Source Cancelled",
			"last_attempt": now_datetime(), "error_details": _("Source document was cancelled. Its T24 posting batch is void; a T24 reversal is not implemented.")})
		ev.flags.ignore_permissions = True
		ev.save()
		if ev.posting_batch:
			frappe.db.set_value("T24 Posting Batch", ev.posting_batch, {"verification_status": "Dry Run Failed",
				"error_message": _("Source Journal Entry {0} was cancelled; this batch must not be used.").format(name)}, update_modified=False)
		from lbi_core_banking_integration import financial_queue as queue
		queue.on_cancelled(ev)
	return names[0] if names else None


def record_failure(doc, error: str):
	"""A failed hook leaves a visible event instead of silently losing the accounting event (recovery picks it up)."""
	key = event_key(doc.company, doc.doctype, doc.name)
	ename = frappe.db.get_value("T24 Accounting Event", {"event_key": key})
	ev = frappe.get_doc("T24 Accounting Event", ename) if ename else frappe.new_doc("T24 Accounting Event")
	ev.update({"event_key": key, "company": doc.company, "source_doctype": doc.doctype, "source_name": doc.name,
		"source_event_type": doc.get("voucher_type"), "source_doc_status": "Submitted", "posting_date": doc.get("posting_date"),
		"integration_status": "Validation Failed", "validation_status": "Failed", "processing_error": 1, "last_attempt": now_datetime(),
		"error_details": error[:500]})
	ev.flags.ignore_permissions = True
	ev.save() if ename else ev.insert()


# ------------------------------------------------------------------ doc_events
def on_journal_entry_submit(doc, method=None):
	_hook(doc, lambda: process_source("Journal Entry", doc.name))


def on_journal_entry_cancel(doc, method=None):
	_hook(doc, lambda: cancel_source("Journal Entry", doc.name))


def _hook(doc, fn):
	if not (company_t24(doc.company) or {}).get("t24_company_id"):
		return  # companies that are not configured for T24 (e.g. Aljedar) are never touched
	frappe.db.savepoint("t24_engine_hook")
	try:
		fn()
	except Exception as e:
		frappe.db.rollback(save_point="t24_engine_hook")
		frappe.log_error(title="T24 accounting integration hook failed", message=f"{type(e).__name__}: {e}")
		try:
			if doc.docstatus == 1:
				record_failure(doc, f"{type(e).__name__}: {e}")
		except Exception:
			frappe.log_error(title="T24 accounting integration failure record", message=frappe.get_traceback())


# ------------------------------------------------------------------ preview for drafts (nothing is saved)
@frappe.whitelist()
def prepare_preview(journal_entry: str):
	_manage()
	je = frappe.get_doc("Journal Entry", journal_entry)
	if not (company_t24(je.company) or {}).get("t24_company_id"):
		frappe.throw(_("Company {0} is not configured for T24.").format(je.company))
	src = extract_journal_entry(je)
	res = evaluate(src)
	mapped = []
	for i, l in enumerate(src["lines"]):
		m = res["mappings"].get(i)
		mapped.append({"row": l["row"], "account": l["account"], "direction": l["direction"], "amount": l["amount"],
			"t24_target_type": m and m.t24_target_type,
			"t24_target": m and (frappe.db.get_value("T24 Category", m.t24_category, "category_code") if m.t24_category else
				frappe.db.get_value("T24 Account", m.t24_account, "t24_record_id")),
			"transaction_code": m and m.transaction_code, "mapping": m and m.name})
	return {"label": _("PREVIEW ONLY - not a posting batch; nothing was saved or sent to T24."), "draft": je.docstatus == 0,
		"lines": mapped, "missing": res["missing"], "validation": res["validation"], "pending": res["pending"], "blockers": res["blockers"],
		"total_debit": src["debit"], "total_credit": src["credit"]}


# ------------------------------------------------------------------ whitelisted actions
@frappe.whitelist()
def process_journal_entry_now(journal_entry: str):
	"""Reprocess (idempotent). Also re-runs the local dry run of the existing batch. Never calls T24."""
	_manage()
	je = frappe.get_doc("Journal Entry", journal_entry)
	if je.voucher_type == "Depreciation Entry":
		from lbi_core_banking_integration import asset_integration as ai
		ai.process_journal_entry(journal_entry)
	return process_source("Journal Entry", journal_entry)


@frappe.whitelist()
def reprocess_event(event: str):
	_manage()
	e = frappe.db.get_value("T24 Accounting Event", event, ["source_doctype", "source_name"], as_dict=True)
	return process_journal_entry_now(e.source_name) if e.source_doctype == "Journal Entry" else process_source(e.source_doctype, e.source_name)


@frappe.whitelist()
def get_journal_entry_t24_info(journal_entry: str):
	_view()
	je = frappe.db.get_value("Journal Entry", journal_entry, ["company", "docstatus", "voucher_type"], as_dict=True)
	if not je:
		return {}
	conf = company_t24(je.company) or {}
	info = {"company": je.company, "t24_enabled": bool(conf.get("t24_company_id")), "t24_company": conf.get("t24_company_id"), "docstatus": je.docstatus}
	if not info["t24_enabled"]:
		info["note"] = _("This company is not configured for T24.")
		return info
	e = frappe.db.get_value("T24 Accounting Event", {"source_doctype": "Journal Entry", "source_name": journal_entry},
		["name", "integration_status", "mapping_status", "validation_status", "posting_batch", "total_debit", "total_credit", "difference",
			"last_attempt", "error_details", "posting_blockers"], as_dict=True)
	info["event"] = e
	if e and e.posting_batch:
		rec = frappe.get_all("T24 Financial Reconciliation", filters={"posting_batch": e.posting_batch}, order_by="modified desc", limit=1, fields=["name", "status"])
		info["reconciliation"] = rec[0] if rec else {"status": "Not Checked"}
	else:
		info["reconciliation"] = {"status": "Not Checked"}
	return info


# ------------------------------------------------------------------ missed events and recovery
def _scan_filters(company, from_date, to_date):
	companies = [company] if company else t24_enabled_companies()
	allowed = set(t24_enabled_companies())
	from lbi_core_banking_integration import financial_queue as _fq
	allowed &= set(_fq.allowed_companies())  # company isolation: T24-enabled AND permitted for this user
	companies = [c for c in companies if c in allowed]  # unrelated companies are never scanned
	return companies, from_date or add_days(nowdate(), -90), to_date or nowdate()


@frappe.whitelist()
def get_missed_events(company: str | None = None, from_date: str | None = None, to_date: str | None = None):
	_view()
	companies, f, t = _scan_filters(company, from_date, to_date)
	if not companies:
		return []
	jes = frappe.get_all("Journal Entry", filters={"company": ["in", companies], "docstatus": 1, "posting_date": ["between", [f, t]]},
		fields=["name", "company", "posting_date", "voucher_type"], order_by="posting_date desc", limit=SCAN_LIMIT)
	events = {e.source_name: e for e in frappe.get_all("T24 Accounting Event", filters={"source_doctype": "Journal Entry",
		"source_name": ["in", [j.name for j in jes] or ["__none__"]]}, fields=["name", "source_name", "integration_status", "processing_error", "posting_batch",
		"mapping_status", "cancellation_status"])}
	out = []
	for j in jes:
		e = events.get(j.name)
		reason = None
		if not e:
			reason = "No integration event"
		elif e.processing_error:
			reason = "Integration failed"
		elif e.cancellation_status == "Cancelled":
			reason = "Event marked cancelled but the Journal Entry is submitted"
		elif e.mapping_status == "Complete" and not e.posting_batch:
			reason = "Incomplete posting batch"
		elif e.posting_batch and not frappe.db.exists("T24 Posting Batch", e.posting_batch):
			reason = "Incomplete posting batch"
		if reason:
			out.append(dict(j, reason=reason, event=e.name if e else None))
	from lbi_core_banking_integration import financial_queue as queue
	seen = {o["name"] for o in out}
	out += [x for x in queue.recovery_items(companies) if x["name"] not in seen and str(f) <= str(x["posting_date"]) <= str(t)
		and not (x["reason"] == "Invalidated approval" and frappe.db.get_value("T24 Accounting Event", x["event"], "queue_status") in ("Pending Review", "Pending Approval", "Approved - Posting On Hold"))]
	return out


@frappe.whitelist()
def recover_missed_events(company: str | None = None, from_date: str | None = None, to_date: str | None = None):
	"""Idempotent re-processing of the missed events. Local records only; no T24 request is ever sent."""
	_manage()
	done, failed = [], []
	for m in get_missed_events(company, from_date, to_date):
		try:
			process_journal_entry_now(m["name"])
			done.append(m["name"])
		except Exception as e:
			failed.append({"journal_entry": m["name"], "error": f"{type(e).__name__}: {e}"[:200]})
	frappe.logger("lbi_t24").info(f"missed-event recovery by {frappe.session.user}: {len(done)} processed, {len(failed)} failed")
	return {"processed": done, "failed": failed}


# ------------------------------------------------------------------ dashboard
@frappe.whitelist()
def get_accounting_dashboard(company: str | None = None, from_date: str | None = None, to_date: str | None = None,
		voucher_type: str | None = None, finance_book: str | None = None, cost_center: str | None = None,
		status: str | None = None, mapping_status: str | None = None, currency: str | None = None):
	_view()
	companies, f, t = _scan_filters(company, from_date, to_date)
	je_f = {"company": ["in", companies or ["__none__"]], "docstatus": 1, "posting_date": ["between", [f, t]]}
	if voucher_type:
		je_f["voucher_type"] = voucher_type
	if finance_book:
		je_f["finance_book"] = finance_book
	jes = frappe.get_all("Journal Entry", filters=je_f, pluck="name", limit=100000)
	if cost_center:
		with_cc = set(frappe.get_all("Journal Entry Account", filters={"cost_center": cost_center, "parent": ["in", jes or ["__none__"]]}, pluck="parent"))
		jes = [j for j in jes if j in with_cc]
	ef = {"company": ["in", companies or ["__none__"]], "source_doctype": "Journal Entry", "posting_date": ["between", [f, t]]}
	for k, v in (("source_event_type", voucher_type), ("finance_book", finance_book), ("integration_status", status),
			("mapping_status", mapping_status), ("company_currency", currency)):
		if v:
			ef[k] = v
	if cost_center:
		ef["cost_center"] = ["in", [cost_center, "Multiple"]]
	events = frappe.get_all("T24 Accounting Event", filters=ef, fields=["name", "source_name", "integration_status", "mapping_status", "total_debit",
		"company_currency", "cancellation_status", "posting_batch", "processing_error"])
	captured_names = {e.source_name for e in frappe.get_all("T24 Accounting Event", filters={"source_doctype": "Journal Entry",
		"source_name": ["in", jes or ["__none__"]]}, fields=["source_name"])}
	live = [e for e in events if e.cancellation_status != "Cancelled" and e.source_name in set(jes)]
	cnt = lambda st: sum(1 for e in events if e.integration_status == st)
	by_ccy = {}
	for e in live:
		by_ccy[e.company_currency] = flt(by_ccy.get(e.company_currency, 0)) + flt(e.total_debit)
	return {"eligible_journal_entries": len(jes), "captured_events": len([e for e in events if e.source_name in set(jes)]),
		"missing_events": len([j for j in jes if j not in captured_names]), "mapped_entries": sum(1 for e in live if e.mapping_status == "Complete"),
		"missing_mapping_entries": sum(1 for e in live if e.mapping_status == "Missing"), "pending_mapping_entries": sum(1 for e in live if e.mapping_status == "Pending"),
		"draft_posting_batches": len({e.posting_batch for e in live if e.posting_batch}), "failed_validations": cnt("Validation Failed"),
		"completed_dry_runs": cnt("Dry Run Completed") + cnt("Ready for Review"), "ready_for_review": cnt("Ready for Review"),
		"cancelled_events": sum(1 for e in events if e.cancellation_status == "Cancelled"), "posting_disabled_events": cnt("Posting Disabled"),
		"processing_errors": sum(1 for e in events if e.processing_error), "total_debit_by_currency": by_ccy,
		"by_status": {s: cnt(s) for s in sorted({e.integration_status for e in events})}}
