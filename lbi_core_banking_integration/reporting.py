"""Financial Reporting and Reconciliation Center: integration-specific reports (no ERPNext GL/TB/BS/P&L is rebuilt).

Every report is bounded (REPORT_LIMIT), server-side permission checked (roles + company isolation + T24 account visibility)
and read-only. Nothing here posts, synchronises balances or creates entries.
"""
import json

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, get_datetime, getdate, now_datetime, nowdate

from lbi_core_banking_integration import accounting_engine as engine
from lbi_core_banking_integration import coa_mapping as coa
from lbi_core_banking_integration import financial_queue as fq
from lbi_core_banking_integration import reconciliation_center as rcc

REPORT_LIMIT = 1000
ACCOUNT_VIEW_ROLES = ("System Manager", "T24 Integration Manager", "Accounts Manager")  # may see T24 account references
EXPORT_ROLES = ("System Manager", "T24 Integration Manager", "Accounts Manager", "T24 Integration Auditor")
BUCKETS = ("Less than 1 day", "1-3 days", "4-7 days", "8-15 days", "16-30 days", "More than 30 days")
STALE_DAYS = 3


# ------------------------------------------------------------------ access
def access():
	frappe.only_for(fq.VIEW_ROLES)


def companies_for(f) -> list:
	"""Allowed T24 companies narrowed by the report filters (company, T24 company, connection profile)."""
	cos = fq.allowed_companies()
	if f.get("company"):
		cos = [c for c in cos if c == f["company"]]
	if f.get("t24_company"):
		cos = [c for c in cos if (engine.company_t24(c) or {}).get("t24_company_id") == f["t24_company"]]
	if f.get("connection"):
		cos = [c for c in cos if (engine.company_t24(c) or {}).get("t24_connection") == f["connection"]]
	return cos


def mask_t24(value):
	return value if value is None or set(frappe.get_roles()) & set(ACCOUNT_VIEW_ROLES) else _("Restricted")


def can_export(user=None) -> bool:
	return bool(set(frappe.get_roles(user)) & set(EXPORT_ROLES))


def col(label, fieldname, fieldtype="Data", options=None, width=120):
	return {"label": _(label), "fieldname": fieldname, "fieldtype": fieldtype, "options": options, "width": width}


def _f(filters):
	return frappe.parse_json(filters) if isinstance(filters, str) else (frappe._dict(filters or {}))


def _ccy_summary(rows, key="company_currency", amount="total_debit"):
	tot = {}
	for r in rows:
		if r.get(key):
			tot[r[key]] = flt(tot.get(r[key], 0)) + flt(r.get(amount))
	return [{"label": f"{_('Total debit')} ({c})", "value": v, "indicator": "Blue", "datatype": "Currency", "currency": c} for c, v in sorted(tot.items())]


MSG_TRUNC = _("Showing the first {0} rows. Narrow the filters to see more.")


def _bounded(rows):
	return rows[:REPORT_LIMIT], (MSG_TRUNC.format(REPORT_LIMIT) if len(rows) > REPORT_LIMIT else None)


# ------------------------------------------------------------------ 1. account mapping report
def mapping_report(filters=None):
	access()
	f = _f(filters)
	cos = companies_for(f)
	flt_ = {"erpnext_company": ["in", cos or ["__none__"]]}
	for k, fld in (("account", "erpnext_account"), ("asset_category", "asset_category"), ("approval_status", "approval_status"), ("mapping_status", "mapping_status"), ("currency", "currency")):
		if f.get(k):
			flt_[fld] = f[k]
	maps = frappe.get_all("T24 Account Mapping", filters=flt_, order_by="erpnext_company, erpnext_account", limit=REPORT_LIMIT + 1,
		fields=["name", "erpnext_company", "erpnext_account", "t24_target_type", "t24_account", "t24_category", "t24_company", "currency", "transaction_code",
			"direction", "asset_category", "verification_status", "approval_status", "mapping_status", "verified_on", "approved_by"])
	rows = []
	for m in maps:
		a = frappe.db.get_value("Account", m.erpnext_account, ["account_number", "account_type", "account_currency"], as_dict=True) or {}
		if f.get("account_type") and a.get("account_type") != f["account_type"]:
			continue
		ta = frappe.db.get_value("T24 Account", m.t24_account, ["t24_record_id", "description"], as_dict=True) if m.t24_account else None
		tc = frappe.db.get_value("T24 Category", m.t24_category, ["category_code", "description"], as_dict=True) if m.t24_category else None
		rows.append({"mapping": m.name, "company": m.erpnext_company, "account": m.erpnext_account, "account_code": a.get("account_number"),
			"account_type": a.get("account_type"), "currency": m.currency or a.get("account_currency"), "t24_company": m.t24_company,
			"mapping_type": m.t24_target_type, "t24_account": mask_t24(ta and ta.t24_record_id), "t24_category": tc and tc.category_code,
			"t24_description": (ta and ta.description) or (tc and tc.description), "transaction_code": m.transaction_code, "direction": m.direction,
			"asset_category": m.asset_category, "verification_status": m.verification_status, "approval_status": m.approval_status,
			"mapping_status": m.mapping_status, "verified_on": m.verified_on, "approved_by": m.approved_by})
	rows, msg = _bounded(rows)
	cols = [col("Mapping", "mapping", "Link", "T24 Account Mapping"), col("ERPNext Company", "company", "Link", "Company"), col("ERPNext Account", "account", "Link", "Account", 200),
		col("Account Code", "account_code"), col("Account Type", "account_type"), col("Currency", "currency"), col("T24 Company", "t24_company"), col("Mapping Type", "mapping_type"),
		col("T24 Account", "t24_account"), col("T24 Category", "t24_category"), col("T24 Description", "t24_description", width=180), col("Transaction Code", "transaction_code"),
		col("Direction", "direction"), col("Asset Category", "asset_category", "Link", "Asset Category"), col("Verification Status", "verification_status"),
		col("Approval Status", "approval_status"), col("Mapping Status", "mapping_status"), col("Last Verification Date", "verified_on", "Datetime"), col("Approved By", "approved_by", "Link", "User")]
	return cols, rows, msg


# ------------------------------------------------------------------ 2. unmapped accounts report
def unmapped_issues(company: str, f=None):
	"""Returns [(account row, issue, detail)]. Eligibility is coa_mapping's rule: leaf, enabled, not Temporary/Round Off.
	Limitation: it does not know which accounts a bank would actually book to; it is a structural rule only."""
	f = f or {}
	accounts = frappe.get_all("Account", filters={"company": company, "is_group": 0}, fields=["name", "account_name", "account_number", "account_type", "root_type",
		"account_currency", "disabled"], limit=REPORT_LIMIT * 3)
	maps = {}
	for m in coa._mappings(company):
		maps.setdefault(m.erpnext_account, []).append(m)
	out = []
	for a in accounts:
		if f.get("account_type") and a.account_type != f["account_type"]:
			continue
		if f.get("account") and a.name != f["account"]:
			continue
		if f.get("currency") and a.account_currency != f["currency"]:
			continue
		if a.disabled or a.account_type in coa.EXCLUDED_TYPES:
			out.append((a, "Not eligible", _("Disabled, Temporary or Round Off account: excluded from integration (not a missing mapping).")))
			continue
		ms = maps.get(a.name, [])
		if not ms:
			out.append((a, "Missing mapping", _("Eligible account without any mapping.")))
			continue
		if coa._is_ambiguous(ms):
			out.append((a, "Ambiguous mapping", _("Generic and asset-category mappings both exist for the same direction.")))
		for m in ms:
			if m.mapping_status in ("Invalid", "Draft") or not (m.transaction_code or "").strip() or not m.direction or not (m.t24_account or m.t24_category):
				out.append((a, "Incomplete mapping", f"{m.name}: {(m.validation_message or _('missing transaction code, direction or target')).replace(chr(10), ' ')}"))
			if coa._currency_mismatch(m, a.account_currency):
				out.append((a, "Currency mismatch", f"{m.name}: {a.account_currency} vs {m.currency}"))
			if m.verification_status != "Verified":
				out.append((a, "Unverified mapping", m.name))
			if m.approval_status != "Approved":
				out.append((a, "Unapproved mapping", f"{m.name}: {m.approval_status}"))
			if m.t24_target_type == "P&L Category" and m.t24_category and frappe.db.get_value("T24 Category", m.t24_category, "classification") != "Profit and Loss":
				out.append((a, "Unknown T24 classification", f"{m.name}: category {frappe.db.get_value('T24 Category', m.t24_category, 'category_code')}"))
	return out


def unmapped_report(filters=None):
	access()
	f = _f(filters)
	rows = []
	for c in companies_for(f):
		for a, issue, detail in unmapped_issues(c, f):
			if issue == "Not eligible" and not cint(f.get("show_not_eligible")):
				continue
			rows.append({"company": c, "account": a.name, "account_code": a.account_number, "account_type": a.account_type, "currency": a.account_currency,
				"eligibility": _("Not eligible") if issue == "Not eligible" else _("Eligible"), "issue": issue, "detail": detail})
	if f.get("mapping_status"):
		rows = [r for r in rows if r["issue"] == f["mapping_status"]]
	rows, msg = _bounded(rows)
	return [col("ERPNext Company", "company", "Link", "Company"), col("ERPNext Account", "account", "Link", "Account", 220), col("Account Code", "account_code"),
		col("Account Type", "account_type"), col("Currency", "currency"), col("Eligibility", "eligibility"), col("Issue", "issue", width=170), col("Detail", "detail", width=360)], rows, msg


# ------------------------------------------------------------------ events / queue / exceptions
def _event_filters(f):
	cos = companies_for(f)
	flt_ = {"company": ["in", cos or ["__none__"]]}
	for k, fld in (("source_doctype", "source_doctype"), ("currency", "company_currency"), ("finance_book", "finance_book"), ("mapping_status", "mapping_status"),
			("integration_status", "integration_status"), ("approval_status", "approval_status"), ("cost_center", "cost_center")):
		if f.get(k):
			flt_[fld] = f[k]
	if f.get("from_date") and f.get("to_date"):
		flt_["posting_date"] = ["between", [f["from_date"], f["to_date"]]]
	elif f.get("from_date"):
		flt_["posting_date"] = [">=", f["from_date"]]
	elif f.get("to_date"):
		flt_["posting_date"] = ["<=", f["to_date"]]
	if f.get("connection"):
		bs = frappe.get_all("T24 Posting Batch", filters={"connection": f["connection"]}, pluck="name")
		flt_["posting_batch"] = ["in", bs or ["__none__"]]
	if f.get("asset_category"):
		bs = {r.parent for r in frappe.get_all("T24 Posting Entry", filters={"asset_category": f["asset_category"], "parenttype": "T24 Posting Batch"}, fields=["parent"])}
		flt_["posting_batch"] = ["in", list(bs) or ["__none__"]]
	if f.get("account"):
		bs = {r.parent for r in frappe.get_all("T24 Posting Entry", filters={"erpnext_account": f["account"], "parenttype": "T24 Posting Batch"}, fields=["parent"])}
		flt_["posting_batch"] = ["in", list(bs) or ["__none__"]]
	return flt_


EVENT_FIELDS = ["name", "company", "t24_company", "source_doctype", "source_name", "source_event_type", "posting_date", "finance_book", "company_currency",
	"total_debit", "total_credit", "difference", "integration_status", "validation_status", "mapping_status", "posting_batch", "queue_status", "review_status",
	"approval_status", "submitted_by", "reviewed_by", "approved_by", "submitted_on", "error_details", "cancellation_status", "processing_error", "cost_center"]


def events_report(filters=None):
	access()
	f = _f(filters)
	evs = frappe.get_all("T24 Accounting Event", filters=_event_filters(f), fields=EVENT_FIELDS, order_by="posting_date desc, creation desc", limit=REPORT_LIMIT + 1)
	rec = rcc.latest_status([e.name for e in evs])
	if f.get("reconciliation_status"):
		evs = [e for e in evs if rec[e.name] == f["reconciliation_status"]]
	rows = [dict(e, event=e.name, currency=e.company_currency, debit=e.total_debit, credit=e.total_credit, workflow_status=_(e.queue_status),
		reconciliation_status=rec[e.name]) for e in evs]
	data, msg = _bounded(rows)
	cols = [col("Accounting Event", "event", "Link", "T24 Accounting Event"), col("ERPNext Company", "company", "Link", "Company"), col("T24 Company", "t24_company"),
		col("Source DocType", "source_doctype"), col("Source Document", "source_name", "Dynamic Link", "source_doctype", 160), col("Posting Date", "posting_date", "Date"),
		col("Finance Book", "finance_book"), col("Currency", "currency"), col("Debit", "debit", "Currency", "currency"), col("Credit", "credit", "Currency", "currency"),
		col("Difference", "difference", "Currency", "currency"), col("Integration Status", "integration_status"), col("Validation Status", "validation_status"),
		col("Mapping Status", "mapping_status"), col("Posting Batch", "posting_batch", "Link", "T24 Posting Batch"), col("Workflow Status", "workflow_status", width=170),
		col("Reconciliation Status", "reconciliation_status", width=170)]
	return cols, data, msg, None, _ccy_summary(rows, "currency", "debit")


def queue_report(filters=None):
	access()
	f = _f(filters)
	flt_ = _event_filters(f)
	if f.get("maker"):
		flt_["submitted_by"] = f["maker"]
	evs = frappe.get_all("T24 Accounting Event", filters=flt_, fields=EVENT_FIELDS, order_by="posting_date desc, creation desc", limit=REPORT_LIMIT + 1)
	nb = len(fq.execution_blockers())
	rows = []
	for e in evs:
		active = e.queue_status in ("Pending Review", "Pending Approval")
		rows.append({"batch": e.posting_batch, "event": e.name, "source_doctype": e.source_doctype, "source_name": e.source_name, "posting_date": e.posting_date,
			"company": e.company, "currency": e.company_currency, "total_debit": e.total_debit, "total_credit": e.total_credit, "maker": e.submitted_by,
			"checker": e.approved_by or e.reviewed_by, "review_status": e.review_status, "approval_status": e.approval_status,
			"queue_status": _(e.queue_status) if e.queue_status != "Approved - Posting On Hold" else "Approved — Posting On Hold",
			"pending_days": date_diff(nowdate(), get_datetime(e.submitted_on).date()) if active and e.submitted_on else None,
			"validation_result": f"{e.validation_status} / {e.integration_status}", "execution_blockers": _("{0} unresolved").format(nb)})
	data, msg = _bounded(rows)
	cols = [col("Posting Batch", "batch", "Link", "T24 Posting Batch"), col("Accounting Event", "event", "Link", "T24 Accounting Event"), col("Source Document", "source_name", "Dynamic Link", "source_doctype", 160),
		col("Posting Date", "posting_date", "Date"), col("Company", "company", "Link", "Company"), col("Currency", "currency"), col("Total Debit", "total_debit", "Currency", "currency"),
		col("Total Credit", "total_credit", "Currency", "currency"), col("Maker", "maker", "Link", "User"), col("Checker", "checker", "Link", "User"), col("Review Status", "review_status"),
		col("Approval Status", "approval_status"), col("Queue Status", "queue_status", width=190), col("Pending Duration (days)", "pending_days", "Int"),
		col("Validation Result", "validation_result", width=200), col("T24 Execution Blockers", "execution_blockers", width=150)]
	return cols, data, msg, None, _ccy_summary(rows, "currency", "total_debit")


EXC_TYPES = ("Missing accounting events", "Failed integration events", "Missing mappings", "Invalid mappings", "Failed validations", "Incomplete posting batches",
	"Invalidated approvals", "Changed source fingerprints", "Cancelled sources", "Currency mismatches", "Unverified classifications", "Ambiguous mappings")


def exception_rows(f):
	cos = companies_for(f)
	if not cos:
		return []
	rows = []
	add = lambda t, e=None, src=None, doc=None, company=None, date=None, detail=None, link=None: rows.append({"exception_type": t, "event": e, "source_doctype": src,
		"source_name": doc, "company": company, "posting_date": date, "detail": (detail or "")[:400], "recovery": link})
	can_recover = bool(set(frappe.get_roles()) & set(fq.ADMIN_ROLES))
	evs = frappe.get_all("T24 Accounting Event", filters={"company": ["in", cos]}, fields=EVENT_FIELDS, limit=REPORT_LIMIT * 2)
	for e in evs:
		link = e.name if can_recover else None
		args = (e.name, e.source_doctype, e.source_name, e.company, e.posting_date)
		txt = e.error_details or ""
		if e.processing_error:
			add("Failed integration events", *args, txt, link)
		if e.mapping_status == "Missing":
			add("Missing mappings", *args, txt, link)
		if e.mapping_status == "Ambiguous":
			add("Ambiguous mappings", *args, txt, link)
		if e.validation_status == "Failed" and not e.processing_error:
			add("Failed validations", *args, txt, link)
		if e.mapping_status == "Complete" and not e.posting_batch:
			add("Incomplete posting batches", *args, _("Mappings complete but no posting batch."), link)
		if e.approval_status == "Invalidated":
			add("Invalidated approvals", *args, txt, link)
		if "changed after it was captured" in txt:
			add("Changed source fingerprints", *args, txt, link)
		if e.cancellation_status == "Cancelled":
			add("Cancelled sources", *args, _("Source document cancelled; batch invalid."), link)
		if "currency" in txt.lower() and ("differs" in txt.lower() or "mismatch" in txt.lower()):
			add("Currency mismatches", *args, txt, link)
		if "classification" in txt.lower():
			add("Unverified classifications", *args, txt, link)
	for c in cos:
		for m in frappe.get_all("T24 Account Mapping", filters={"erpnext_company": c, "mapping_status": "Invalid"}, fields=["name", "erpnext_account", "validation_message"], limit=200):
			add("Invalid mappings", None, "T24 Account Mapping", m.name, c, None, f"{m.erpnext_account}: {(m.validation_message or '').replace(chr(10), ' ')}", None)
	for m in engine.get_missed_events(None, f.get("from_date"), f.get("to_date")):  # existing recovery engine; scans only T24-enabled, permitted companies
		if m["company"] in cos and m["reason"] in ("No integration event", "Incomplete posting batch"):
			add("Missing accounting events" if m["reason"] == "No integration event" else "Incomplete posting batches", m.get("event"), "Journal Entry", m["name"], m["company"],
				m["posting_date"], m["reason"], m["name"] if can_recover else None)
	return rows


def exceptions_report(filters=None):
	access()
	f = _f(filters)
	rows = exception_rows(f)
	if f.get("exception_type"):
		rows = [r for r in rows if r["exception_type"] == f["exception_type"]]
	rows, msg = _bounded(rows)
	return [col("Exception Type", "exception_type", width=190), col("Accounting Event", "event", "Link", "T24 Accounting Event"), col("Source Document", "source_name", "Dynamic Link", "source_doctype", 160),
		col("Company", "company", "Link", "Company"), col("Posting Date", "posting_date", "Date"), col("Detail", "detail", width=420),
		col("Recovery (open the event; actions need permission)", "recovery", "Link", "T24 Accounting Event", 200)], rows, msg


# ------------------------------------------------------------------ ageing
def bucket(days: int) -> str:
	return BUCKETS[0] if days < 1 else BUCKETS[1] if days <= 3 else BUCKETS[2] if days <= 7 else BUCKETS[3] if days <= 15 else BUCKETS[4] if days <= 30 else BUCKETS[5]


def ageing_report(filters=None):
	"""Age = whole days between the Maker's submission timestamp (submitted_on) and today. Only events currently Pending Review or
	Pending Approval are listed; rejected, returned, cancelled, invalidated and approved events are not active pending transactions."""
	access()
	f = _f(filters)
	flt_ = _event_filters(f)
	flt_["queue_status"] = ["in", ["Pending Review", "Pending Approval"]]
	if f.get("maker"):
		flt_["submitted_by"] = f["maker"]
	or_f = [["approved_by", "=", f["checker"]], ["reviewed_by", "=", f["checker"]]] if f.get("checker") else None
	evs = frappe.get_all("T24 Accounting Event", filters=flt_, or_filters=or_f, fields=EVENT_FIELDS, order_by="submitted_on asc", limit=REPORT_LIMIT + 1)
	rows = []
	for e in evs:
		d = date_diff(nowdate(), get_datetime(e.submitted_on).date()) if e.submitted_on else 0
		rows.append({"event": e.name, "source_doctype": e.source_doctype, "source_name": e.source_name, "company": e.company, "currency": e.company_currency,
			"amount": e.total_debit, "stage": e.queue_status, "maker": e.submitted_by, "checker": e.reviewed_by, "submitted_on": e.submitted_on, "age_days": d, "bucket": bucket(d)})
	data, msg = _bounded(rows)
	summary = [{"label": b, "value": sum(1 for r in rows if r["bucket"] == b), "indicator": "Orange" if b in BUCKETS[3:] else "Blue", "datatype": "Int"} for b in BUCKETS]
	cols = [col("Accounting Event", "event", "Link", "T24 Accounting Event"), col("Source Document", "source_name", "Dynamic Link", "source_doctype", 160), col("Company", "company", "Link", "Company"),
		col("Currency", "currency"), col("Amount", "amount", "Currency", "currency"), col("Stage", "stage"), col("Maker", "maker", "Link", "User"), col("Checker", "checker", "Link", "User"),
		col("Submitted On", "submitted_on", "Datetime"), col("Age (days)", "age_days", "Int"), col("Ageing Bucket", "bucket", width=150)]
	return cols, data, msg, None, summary


# ------------------------------------------------------------------ approval history and audit
def _cycles(event: str) -> list:
	"""Builds submission cycles from the append-only audit records."""
	cyc, cur = [], None
	for a in frappe.get_all("T24 Integration Audit", filters={"event": event, "action": ["in", ["Submitted for Review", "Review Started", "Approved", "Rejected",
			"Returned for Correction", "Approval Invalidated"]]}, order_by="creation asc, name asc", fields=["action", "user", "timestamp", "reason", "details"]):
		if a.action == "Submitted for Review" or cur is None:
			cur = {"maker": a.user if a.action == "Submitted for Review" else None, "submitted": a.timestamp if a.action == "Submitted for Review" else None,
				"checker": None, "review_ts": None, "approval_ts": None, "decision": "Pending", "reason": None, "invalidation": None}
			cyc.append(cur)
		if a.action == "Review Started":
			cur["checker"], cur["review_ts"] = a.user, a.timestamp
		elif a.action == "Approved":
			cur.update(checker=a.user, approval_ts=a.timestamp, decision="Approved", reason=a.reason)
		elif a.action in ("Rejected", "Returned for Correction"):
			cur.update(checker=a.user, decision="Rejected" if a.action == "Rejected" else "Returned", reason=a.reason)
		elif a.action == "Approval Invalidated":
			cur["invalidation"] = a.reason
			if cur["decision"] == "Pending":
				cur["decision"] = "Invalidated"
	return cyc


def approval_history_report(filters=None):
	access()
	f = _f(filters)
	evs = frappe.get_all("T24 Accounting Event", filters=_event_filters(f), fields=["name", "company", "posting_batch", "source_doctype", "source_name"],
		order_by="creation desc", limit=REPORT_LIMIT)
	rows = []
	for e in evs:
		approved_before = []
		for i, c in enumerate(_cycles(e.name), 1):
			rows.append({"event": e.name, "batch": e.posting_batch, "company": e.company, "cycle": i, "maker": c["maker"], "checker": c["checker"], "submitted": c["submitted"],
				"review_ts": c["review_ts"], "approval_ts": c["approval_ts"], "decision": c["decision"], "rejection_return_reason": c["reason"] if c["decision"] in ("Rejected", "Returned") else None,
				"invalidation": c["invalidation"], "previous_approvals": "; ".join(approved_before) or None})
			if c["decision"] == "Approved" or (c["approval_ts"] and c["invalidation"]):
				approved_before.append(f"#{i} {c['checker']} {c['approval_ts']}")
	rows, msg = _bounded(rows)
	return [col("Accounting Event", "event", "Link", "T24 Accounting Event"), col("Posting Batch", "batch", "Link", "T24 Posting Batch"), col("Company", "company", "Link", "Company"), col("Cycle", "cycle", "Int", width=60),
		col("Maker", "maker", "Link", "User"), col("Checker", "checker", "Link", "User"), col("Submission", "submitted", "Datetime"), col("Review", "review_ts", "Datetime"),
		col("Approval", "approval_ts", "Datetime"), col("Decision", "decision"), col("Rejection / Return Reason", "rejection_return_reason", width=200), col("Approval Invalidation", "invalidation", width=220),
		col("Previous Approval History", "previous_approvals", width=240)], rows, msg


def audit_report(filters=None):
	access()
	f = _f(filters)
	cos = companies_for(f)
	flt_ = {"company": ["in", cos or ["__none__"]]}
	if f.get("event"):
		flt_["event"] = f["event"]
	if f.get("action"):
		flt_["action"] = f["action"]
	if f.get("user"):
		flt_["user"] = f["user"]
	if f.get("from_date") and f.get("to_date"):
		flt_["timestamp"] = ["between", [f["from_date"], add_days(f["to_date"], 1)]]
	rows = frappe.get_all("T24 Integration Audit", filters=flt_, order_by="creation desc, name desc", limit=REPORT_LIMIT + 1,
		fields=["name", "event", "action", "user", "timestamp", "previous_status", "new_status", "reason", "fingerprint"])
	data, msg = _bounded(rows)
	return [col("Audit Record", "name", "Link", "T24 Integration Audit"), col("Event", "event", "Link", "T24 Accounting Event"), col("Action", "action", width=170), col("User", "user", "Link", "User"),
		col("Timestamp", "timestamp", "Datetime"), col("Previous Status", "previous_status", width=170), col("New Status", "new_status", width=170), col("Reason", "reason", width=240),
		col("Record Fingerprint", "fingerprint", width=140)], data, msg


# ------------------------------------------------------------------ reconciliation, balances, depreciation, sync, readiness
def reconciliation_report(filters=None):
	access()
	f = _f(filters)
	evs = frappe.get_all("T24 Accounting Event", filters=_event_filters(f), fields=["name", "company", "source_doctype", "source_name", "posting_batch", "queue_status"],
		order_by="creation desc", limit=REPORT_LIMIT + 1)
	status = rcc.latest_status([e.name for e in evs])
	latest = {}
	for r in frappe.get_all("T24 Reconciliation Evidence", filters={"event": ["in", [e.name for e in evs] or ["__none__"]]}, order_by="creation asc, name asc",
			fields=["name", "event", "evidence_class", "enquiries", "retrieved_on", "t24_entry_ids", "matching_rules", "limitations", "t24_company", "connection"]):
		latest[r.event] = r
	rows = []
	for e in evs:
		if f.get("reconciliation_status") and status[e.name] != f["reconciliation_status"]:
			continue
		ev = latest.get(e.name, {})
		old = frappe.get_all("T24 Financial Reconciliation", filters={"posting_batch": e.posting_batch}, order_by="modified desc", limit=1, pluck="status") if e.posting_batch else []
		rows.append({"event": e.name, "source_name": e.source_name, "source_doctype": e.source_doctype, "batch": e.posting_batch, "workflow": e.queue_status,
			"status": status[e.name], "evidence": ev.get("name"), "evidence_class": ev.get("evidence_class"), "connection": ev.get("connection"), "t24_company": ev.get("t24_company"),
			"enquiries": ev.get("enquiries"), "retrieved_on": ev.get("retrieved_on"), "entry_ids": ev.get("t24_entry_ids"), "rules": ev.get("matching_rules"),
			"limitations": ev.get("limitations"), "phase24_status": old[0] if old else None})
	data, msg = _bounded(rows)
	return [col("Accounting Event", "event", "Link", "T24 Accounting Event"), col("Source Document", "source_name", "Dynamic Link", "source_doctype", 150), col("Posting Batch", "batch", "Link", "T24 Posting Batch"),
		col("Workflow Status", "workflow", width=170), col("Reconciliation Result", "status", width=170), col("Evidence", "evidence", "Link", "T24 Reconciliation Evidence"), col("Evidence Class", "evidence_class", width=170),
		col("Connection", "connection"), col("T24 Company", "t24_company"), col("Enquiry and Criteria", "enquiries", width=300), col("Retrieved", "retrieved_on", "Datetime"),
		col("T24 Entry IDs", "entry_ids", width=200), col("Matching Rules", "rules", width=300), col("Evidence Limitations", "limitations", width=300), col("Earlier Reconciliation Record", "phase24_status", width=160)], data, msg


VERIFIED_BALANCE_SOURCES: dict = {}  # No T24 balance field has been verified (account, currency, company, effective date AND meaning). Nothing is invented.


def balance_comparison(erp: dict, t24: dict | None, today=None, stale_days=STALE_DAYS) -> dict:
	"""Pure function. erp: {balance, date, currency, company, scope_verified(bool: mapping is 1:1 and independently verified), is_pl(bool)}.
	t24: {balance, account, currency, company, date, source, source_verified, meaning} or None. Never substitutes zero."""
	r = {"status": "Not Comparable — Insufficient Evidence", "difference": None, "reasons": []}
	if erp.get("is_pl"):
		r["reasons"].append(_("P&L category: balances are not inferred from internal accounts."))
		return r
	if not erp.get("scope_verified"):
		r["reasons"].append(_("Mapping scope (1:1 account) is not independently verified."))
	if not t24 or t24.get("balance") is None:
		r["reasons"].append(_("No T24 balance data is available."))
		return r
	if not t24.get("source_verified") or t24.get("source") not in VERIFIED_BALANCE_SOURCES and not t24.get("source_verified"):
		r["reasons"].append(_("The T24 balance source field is not verified."))
	for k, msg in (("account", _("T24 account not identified.")), ("currency", _("T24 currency unknown.")), ("company", _("T24 company unknown.")), ("date", _("T24 balance date unknown."))):
		if not t24.get(k):
			r["reasons"].append(msg)
	if not t24.get("meaning"):
		r["reasons"].append(_("The accounting meaning of the T24 balance (e.g. online actual vs ledger closing) is not established."))
	if t24.get("currency") and erp.get("currency") and t24["currency"] != erp["currency"]:
		r["reasons"].append(_("Currency differs ({0} vs {1}).").format(erp["currency"], t24["currency"]))
	if t24.get("company") and erp.get("t24_company") and t24["company"] != erp["t24_company"]:
		r["reasons"].append(_("T24 company differs."))
	if r["reasons"]:
		return r
	age = date_diff(today or nowdate(), t24["date"])
	if age > stale_days or t24["date"] != erp.get("date"):
		r["status"] = "Stale or Different Date — Not Comparable"
		r["reasons"].append(_("T24 balance date {0} differs from the ERPNext balance date {1} or is older than {2} days.").format(t24["date"], erp.get("date"), stale_days))
		return r
	r["difference"] = flt(erp["balance"]) - flt(t24["balance"])
	r["status"] = "Comparable — Matched" if abs(r["difference"]) < 0.005 else "Comparable — Difference"
	return r


def balance_report(filters=None):
	access()
	f = _f(filters)
	from erpnext.accounts.utils import get_balance_on
	as_of = f.get("to_date") or nowdate()
	rows = []
	for c in companies_for(f):
		conf = engine.company_t24(c) or {}
		maps = frappe.get_all("T24 Account Mapping", filters={"erpnext_company": c, "t24_target_type": "Internal Account"}, limit=REPORT_LIMIT,
			fields=["name", "erpnext_account", "t24_account", "currency", "approval_status", "verification_status", "asset_category"])
		per_account = {}
		for m in maps:
			per_account.setdefault(m.erpnext_account, []).append(m)
		for m in maps:
			if f.get("account") and m.erpnext_account != f["account"]:
				continue
			bal = get_balance_on(account=m.erpnext_account, date=as_of, company=c)
			t24 = frappe.db.get_value("T24 Account", m.t24_account, ["t24_record_id", "currency", "t24_company", "last_synchronization"], as_dict=True) or {}
			scope = len(per_account[m.erpnext_account]) == 1 and m.approval_status == "Approved" and m.verification_status == "Verified"
			cmp_ = balance_comparison({"balance": bal, "date": str(as_of), "currency": m.currency, "company": c, "t24_company": conf.get("t24_company_id"), "scope_verified": scope}, None)
			rows.append({"company": c, "account": m.erpnext_account, "t24_account": mask_t24(t24.get("t24_record_id")), "currency": m.currency, "erpnext_balance": bal,
				"t24_balance": None, "difference": None, "erpnext_date": as_of, "t24_date": None, "source": _("No verified T24 balance source"),
				"freshness": _("T24 account synchronized {0}; no balance data stored").format(t24.get("last_synchronization") or "-"),
				"status": cmp_["status"], "reasons": " ".join(cmp_["reasons"])})
	data, msg = _bounded(rows)
	return [col("ERPNext Company", "company", "Link", "Company"), col("ERPNext Account", "account", "Link", "Account", 200), col("T24 Account", "t24_account"), col("Currency", "currency"),
		col("ERPNext Balance", "erpnext_balance", "Currency", "currency"), col("T24 Balance", "t24_balance", "Currency", "currency"), col("Difference", "difference", "Currency", "currency"),
		col("ERPNext Balance Date", "erpnext_date", "Date"), col("T24 Balance Date", "t24_date", "Date"), col("Balance Source", "source", width=200), col("Data Freshness", "freshness", width=240),
		col("Comparison Status", "status", width=260), col("Reasons", "reasons", width=420)], data, msg


def asset_depreciation_report(filters=None):
	"""One row per native depreciation Journal Entry (T24 Asset Event). Amounts are ERPNext's own; nothing is recalculated.
	Totals use these rows only, so a depreciation entry is never counted again through its accounting event."""
	access()
	f = _f(filters)
	cos = companies_for(f)
	flt_ = {"company": ["in", cos or ["__none__"]], "source_state": "Submitted"}
	for k, fld in (("asset_category", "asset_category"), ("finance_book", "finance_book"), ("integration_status", "integration_status")):
		if f.get(k):
			flt_[fld] = f[k]
	if f.get("from_date") and f.get("to_date"):
		flt_["posting_date"] = ["between", [f["from_date"], f["to_date"]]]
	aes = frappe.get_all("T24 Asset Event", filters=flt_, order_by="posting_date desc", limit=REPORT_LIMIT + 1,
		fields=["name", "company", "asset", "asset_category", "finance_book", "schedule_ref", "journal_entry", "posting_date", "amount", "currency", "integration_status", "posting_batch", "accounting_event"])
	rec = rcc.latest_status([a.accounting_event for a in aes if a.accounting_event])
	rows = []
	for a in aes:
		ce = frappe.db.get_value("T24 Accounting Event", a.accounting_event, ["mapping_status", "validation_status"], as_dict=True) if a.accounting_event else {}
		cat = acc = None
		if a.posting_batch and frappe.db.exists("T24 Posting Batch", a.posting_batch):
			b = frappe.get_doc("T24 Posting Batch", a.posting_batch)
			for r in b.debit_entries + b.credit_entries:
				m = frappe.db.get_value("T24 Account Mapping", r.mapping, ["t24_target_type", "t24_category", "t24_account"], as_dict=True) if r.mapping else None
				if m and m.t24_target_type == "P&L Category":
					cat = frappe.db.get_value("T24 Category", m.t24_category, "category_code")
				elif m and m.t24_target_type == "Internal Account":
					acc = mask_t24(frappe.db.get_value("T24 Account", m.t24_account, "t24_record_id"))
		rows.append({"asset": a.asset, "asset_category": a.asset_category, "company": a.company, "finance_book": a.finance_book, "schedule": a.schedule_ref,
			"journal_entry": a.journal_entry, "posting_date": a.posting_date, "amount": a.amount, "currency": a.currency, "t24_expense_category": cat, "t24_accumulated_account": acc,
			"mapping_status": (ce or {}).get("mapping_status"), "validation_status": (ce or {}).get("validation_status"), "batch": a.posting_batch,
			"reconciliation_status": rec.get(a.accounting_event, "Not Attempted"), "event": a.name})
	if f.get("reconciliation_status"):
		rows = [r for r in rows if r["reconciliation_status"] == f["reconciliation_status"]]
	data, msg = _bounded(rows)
	return [col("Asset", "asset", "Link", "Asset"), col("Asset Category", "asset_category", "Link", "Asset Category"), col("Company", "company", "Link", "Company"), col("Finance Book", "finance_book"),
		col("Depreciation Schedule", "schedule"), col("Depreciation Journal Entry", "journal_entry", "Link", "Journal Entry"), col("Posting Date", "posting_date", "Date"),
		col("ERPNext Depreciation Amount", "amount", "Currency", "currency"), col("Currency", "currency"), col("Proposed T24 Expense Category", "t24_expense_category"),
		col("Proposed T24 Accumulated Depreciation Account", "t24_accumulated_account"), col("Mapping Status", "mapping_status"), col("Validation Status", "validation_status"),
		col("Posting Batch", "batch", "Link", "T24 Posting Batch"), col("Reconciliation Status", "reconciliation_status", width=170), col("Asset Event", "event", "Link", "T24 Asset Event")], data, msg, None, _ccy_summary(rows, "currency", "amount")


def sync_report(filters=None):
	access()
	f = _f(filters)
	flt_ = {}
	if f.get("connection"):
		flt_["connection"] = f["connection"]
	if f.get("from_date") and f.get("to_date"):
		flt_["start_time"] = ["between", [f["from_date"], add_days(f["to_date"], 1)]]
	logs = frappe.get_all("T24 Sync Log", filters=flt_, order_by="start_time desc", limit=REPORT_LIMIT + 1,
		fields=["name", "connection", "sync_type", "reference", "status", "start_time", "end_time", "retrieved_records", "created_records", "updated_records", "failed_records", "error_message"])
	last_ok = {}
	for r in frappe.db.sql("select connection, sync_type, max(end_time) from `tabT24 Sync Log` where status='Success' group by connection, sync_type"):
		last_ok[(r[0], r[1])] = r[2]
	rows = []
	for l in logs:
		dur = (get_datetime(l.end_time) - get_datetime(l.start_time)).total_seconds() if l.end_time and l.start_time else None
		skipped = max(cint(l.retrieved_records) - cint(l.created_records) - cint(l.updated_records) - cint(l.failed_records), 0)
		rows.append({"log": l.name, "connection": l.connection, "source": l.sync_type, "reference": l.reference, "type": _("Data retrieval (read-only)"), "status": l.status,
			"start": l.start_time, "end": l.end_time, "received": l.retrieved_records, "created": l.created_records, "updated": l.updated_records, "skipped": skipped,
			"errors": l.failed_records, "error_message": (l.error_message or "")[:200], "duration": dur, "last_success": last_ok.get((l.connection, l.sync_type))})
	data, msg = _bounded(rows)
	return [col("Log", "log", "Link", "T24 Sync Log"), col("Connection Profile", "connection", "Link", "T24 Connection Settings"), col("Synchronization Source", "source"), col("Reference", "reference"),
		col("Type", "type", width=170), col("Status", "status"), col("Start", "start", "Datetime"), col("Completion", "end", "Datetime"), col("Received", "received", "Int"), col("Created", "created", "Int"),
		col("Updated", "updated", "Int"), col("Skipped / unchanged (derived)", "skipped", "Int"), col("Errors", "errors", "Int"), col("Duration (s)", "duration", "Float"), col("Last Successful Sync (this source)", "last_success", "Datetime"),
		col("Error Message", "error_message", width=240)], data, msg


EVIDENCE = {
	"Dedicated write-authorized OFS source": ("ERP.OFS confirmed absent via %OFS.SOURCE on 2026-12-01; MB.OFS/TWS are TELNET sources for browser use.", "2026-12-01", "Obtain administrator review and creation of a dedicated source; confirm the source type used by OFSConnectorServiceWS."),
	"Dedicated integration user": ("ERP.MAKER has not been created; BrowserWeb inspection was blocked by popup restrictions.", None, "Administrator to create a least-privilege user and an independent checker."),
	"Secure transport": ("The connection profile uses HTTP.", None, "Enable HTTPS with certificate verification before any write."),
	"Verified T24 posting application": ("DATA.CAPTURE,LCL is a candidate; DATA.CAPTURE,MB.OFS.AUTH must not be used.", None, "Verify the application/version for local-currency accounting entries."),
	"Verified T24 Maker/Checker": ("DATA.CAPTURE,AUTH (one authoriser) inspected manually; not tested end to end.", None, "Verify independent authorisation and that the OFS source does not override it."),
	"Verified transaction codes": ("116 Provision/Debit and 166 Provision/Credit observed in BrowserWeb and read through %TRANSACTION (narrative, Data Capture Y).", "2026-12-01", "Accountants to confirm suitability for depreciation."),
	"Verified target classifications": ("Category 64605 is Unknown; 51000 evidenced as P&L through %CATEG.ENTRY entries.", "2026-12-01", "Obtain verified metadata for each target category."),
	"Verified batch atomicity": ("Multi-line atomic posting in T24 has not been tested.", None, "Verify DC batch behaviour for multi-item batches."),
	"Verified multi-currency semantics": ("Not tested.", None, "Verify foreign-currency posting and rates in T24."),
	"Verified final GL posting enquiry": ("%STMT.ENTRY / %CATEG.ENTRY return historical entries; no enquiry confirms final posting of a new transaction.", "2026-12-01", "Identify a read-only enquiry that confirms final posting."),
	"Verified reversal process": ("No reversal workflow exists or is verified.", None, "Define and verify a Maker/Checker reversal."),
}


def readiness_rows():
	rows = []
	for b in fq.execution_blockers():
		ev, ver, act = EVIDENCE.get(b["requirement"], (b["detail"], None, ""))
		rows.append({"requirement": b["requirement"], "status": b["status"], "evidence": ev, "detail": b["detail"], "last_verified": ver, "remaining_action": act})
	return rows


def readiness_report(filters=None):
	access()
	rows = readiness_rows()
	return [col("Requirement", "requirement", width=260), col("Current Status", "status"), col("Available Evidence", "evidence", width=420), col("Last Verification Date", "last_verified", "Date"),
		col("Remaining Action", "remaining_action", width=420)], rows, _("Local approval does not resolve any of these requirements. The integration is not production-ready.")


# ------------------------------------------------------------------ center summary
@frappe.whitelist()
def get_center_summary(company: str | None = None, from_date: str | None = None, to_date: str | None = None):
	"""KPIs with explicit definitions and denominators. Depreciation entries are ONE accounting event each (the asset event is context and is
	never added again)."""
	access()
	acc = engine.get_accounting_dashboard(company=company, from_date=from_date, to_date=to_date)
	q = fq.get_queue_dashboard(company)
	cos = [c for c in fq.allowed_companies() if not company or c == company]
	ms = [coa.get_stats(c) for c in cos] if cos else []
	elig = sum(m["eligible_accounts"] for m in ms)
	approved_accounts = sum(round(m["completion_percent"] * m["eligible_accounts"] / 100) for m in ms)
	evs = frappe.get_all("T24 Accounting Event", filters={"company": ["in", cos or ["__none__"]]}, fields=["name", "posting_batch", "integration_status", "source_event_type", "cancellation_status"], limit=100000)
	rec = rcc.latest_status([e.name for e in evs])
	rec_counts = {}
	for v in rec.values():
		rec_counts[v] = rec_counts.get(v, 0) + 1
	logs = frappe.get_all("T24 Sync Log", fields=["status"], limit=100000)
	kpis = [
		{"key": "mapping_completion", "label": _("Mapping completion"), "value": round(100.0 * approved_accounts / elig, 1) if elig else 0.0, "unit": "%",
			"definition": _("Eligible accounts with an approved mapping / eligible accounts"), "numerator": approved_accounts, "denominator": elig},
		{"key": "integration_coverage", "label": _("Integration coverage"), "value": round(100.0 * acc["captured_events"] / acc["eligible_journal_entries"], 1) if acc["eligible_journal_entries"] else 0.0, "unit": "%",
			"definition": _("Captured accounting events / eligible submitted Journal Entries in the period"), "numerator": acc["captured_events"], "denominator": acc["eligible_journal_entries"]},
		{"key": "prepared_batches", "label": _("Prepared batches"), "value": sum(1 for e in evs if e.posting_batch and e.cancellation_status != "Cancelled"), "unit": "",
			"definition": _("Active accounting events that have a local posting batch"), "denominator": len(evs)},
		{"key": "depreciation_events", "label": _("of which depreciation entries"), "value": sum(1 for e in evs if e.source_event_type == "Depreciation Entry"), "unit": "",
			"definition": _("A subset of accounting events, never added to them again")}]
	return {"label": _("Local preparation only. No transaction has been posted to T24; posting is disabled."), "kpis": kpis,
		"eligible_transactions": acc["eligible_journal_entries"], "captured_events": acc["captured_events"], "missing_events": acc["missing_events"],
		"prepared_batches": kpis[2]["value"], "missing_mappings": q["missing_mappings"], "pending_mapping_approvals": q["pending_mapping_approvals"],
		"validation_failures": q["validation_failures"], "successful_dry_runs": q["successful_dry_runs"], "pending_review": q["pending_review"], "pending_approval": q["pending_approval"],
		"approved_on_hold": q["approved_on_hold"], "rejected": q["rejected"], "cancelled_sources": q["cancelled_sources"], "invalidated_approvals": q["invalidated_approvals"],
		"integration_exceptions": q["integration_exceptions"], "reconciliation_results": rec_counts, "totals_by_currency": q["totals_by_currency"],
		"event_status_distribution": acc["by_status"], "queue_status_distribution": {k: v for k, v in q.items() if k in ("draft_batches", "missing_mappings", "pending_mapping_approvals", "validation_failures", "successful_dry_runs", "pending_review", "pending_approval", "rejected", "approved_on_hold", "cancelled_sources")},
		"ageing": q["ageing"], "sync_activity": {"total": len(logs), "success": sum(1 for l in logs if l.status == "Success"), "failed": sum(1 for l in logs if l.status in ("Failed", "Partial")),
			"note": _("Successful synchronisation is data retrieval, never financial posting.")},
		"execution_readiness": {"unresolved": len(readiness_rows()), "total": 11, "production_ready": False},
		"t24_executed_transactions": 0}
