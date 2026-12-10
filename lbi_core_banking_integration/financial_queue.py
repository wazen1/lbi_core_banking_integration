"""Financial Posting Queue and Maker/Checker workflow (LOCAL ONLY).

The queue is a view and workflow over the existing T24 Accounting Event and T24 Posting Batch (no second transaction model).
"Approved - Posting On Hold" is a LOCAL approval of the preparation: it is not a T24 authorization, nothing is sent to T24,
and it never removes the unresolved T24 execution blockers. Execution statuses (Posting, Posted, Reconciled ...) are reserved.
"""
import hashlib
import json

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, get_datetime, now_datetime, nowdate

from lbi_core_banking_integration import accounting_engine as engine

ADMIN_ROLES = ("System Manager", "T24 Integration Manager", "Accounts Manager")
MAKER, CHECKER, AUDITOR = "T24 Posting Maker", "T24 Posting Checker", "T24 Integration Auditor"
VIEW_ROLES = ADMIN_ROLES + ("Accounts User", MAKER, CHECKER, AUDITOR)
PREPARE_ROLES = ADMIN_ROLES + (MAKER,)
BASE_STATUS = {"Not Integrated": "Draft", "Draft Posting Batch": "Draft", "Missing Mapping": "Missing Mapping",
	"Pending Mapping Approval": "Pending Mapping Approval", "Validation Failed": "Validation Failed", "Dry Run Completed": "Dry Run Completed",
	"Ready for Review": "Dry Run Completed", "Posting Disabled": "Dry Run Completed", "Source Cancelled": "Source Cancelled"}


# ------------------------------------------------------------------ access control
def _require(roles):
	frappe.only_for(roles)


def allowed_companies():
	"""T24-enabled companies, narrowed by the user's Company User Permissions (cross-company access is refused)."""
	cos = set(engine.t24_enabled_companies())
	user = frappe.session.user
	if user != "Administrator":
		restricted = {p.for_value for p in frappe.get_all("User Permission", filters={"user": user, "allow": "Company"}, fields=["for_value"])}
		if restricted:
			cos &= restricted
	return sorted(cos)


def _event(name, roles=VIEW_ROLES):
	_require(roles)
	ev = frappe.get_doc("T24 Accounting Event", name)
	if ev.company not in allowed_companies():
		frappe.throw(_("You are not allowed to access events of company {0}.").format(ev.company), frappe.PermissionError)
	return ev


# ------------------------------------------------------------------ audit trail (append only)
def audit(ev, action, previous=None, new=None, reason=None, details=None):
	frappe.get_doc({"doctype": "T24 Integration Audit", "event": ev.name, "company": ev.company, "action": action,
		"previous_status": previous, "new_status": new, "user": frappe.session.user, "timestamp": now_datetime(),
		"fingerprint": ev.fingerprint, "reason": reason, "details": details and str(details)[:1000]}).insert(ignore_permissions=True)


def _set(ev, **vals):
	ev.flags.workflow = True
	ev.flags.ignore_permissions = True
	ev.update(vals)
	ev.save()
	return ev


# ------------------------------------------------------------------ signature (material change detection)
def compute_signature(ev):
	"""Hash of everything an approval depends on. Returns (hex, parts) where parts show WHAT changed."""
	parts = {"source": [ev.fingerprint, ev.cancellation_status, ev.source_doc_status, bool(ev.flags.get("source_changed"))],
		"state": [ev.integration_status], "date_company_currency": [str(ev.posting_date), ev.company, ev.company_currency]}
	if ev.posting_batch and frappe.db.exists("T24 Posting Batch", ev.posting_batch):
		b = frappe.get_doc("T24 Posting Batch", ev.posting_batch)
		rows = sorted([r.source_row or "", r.erpnext_account, "Debit", flt(r.amount, 2), r.mapping] for r in b.debit_entries) + \
			sorted([r.source_row or "", r.erpnext_account, "Credit", flt(r.amount, 2), r.mapping] for r in b.credit_entries)
		maps = []
		for n in sorted({r[4] for r in rows if r[4]}):
			m = frappe.db.get_value("T24 Account Mapping", n, ["t24_target_type", "t24_account", "t24_category", "transaction_code", "direction",
				"currency", "position_type", "t24_company", "verification_status", "approval_status", "mapping_status", "erpnext_account"])
			maps.append([n] + [str(x or "") for x in (m or [])])
		parts.update({"lines": rows, "mappings": maps, "target_currency": [b.currency],
			"connection": [b.connection, frappe.db.get_value("T24 Connection Settings", b.connection, ["company_id", "protocol", "hostname"]) if b.connection else None]})
	flat = json.dumps(parts, sort_keys=True, default=str)
	return hashlib.sha256(flat.encode()).hexdigest(), {k: hashlib.sha1(json.dumps(v, sort_keys=True, default=str).encode()).hexdigest()[:10] for k, v in parts.items()}


def _changed_parts(old_json, new_parts):
	try:
		old = json.loads(old_json or "{}")
	except ValueError:
		old = {}
	return sorted(k for k in set(old) | set(new_parts) if old.get(k) != new_parts.get(k))


# ------------------------------------------------------------------ queue status
def queue_status(ev) -> str:
	if ev.cancellation_status == "Cancelled" or ev.integration_status == "Source Cancelled":
		return "Source Cancelled"
	if ev.approval_status == "Approved":
		return "Approved - Posting On Hold"
	if ev.review_status == "Submitted for Review":
		return "Pending Approval" if ev.reviewed_by else "Pending Review"
	if ev.approval_status == "Rejected":
		return "Rejected"
	return BASE_STATUS.get(ev.integration_status, "Draft")


def _invalidate(ev, reason, parts=None):
	"""Previous dry run / approval no longer apply. The history stays in the audit trail."""
	had = ev.approval_status in ("Approved", "Pending") or ev.review_status == "Submitted for Review"
	if not had:
		return False
	prev_q = ev.queue_status
	prior = {"approved_by": ev.approved_by, "approved_on": str(ev.approved_on or ""), "submitted_by": ev.submitted_by}
	_set(ev, approval_status="Invalidated", review_status="Not Submitted", reviewed_by=None, approved_by=None, approved_on=None,
		approved_signature=None, submitted_signature=None, last_decision_reason=reason)
	_set(ev, queue_status=queue_status(ev))
	audit(ev, "Approval Invalidated", prev_q, ev.queue_status, reason, {"changed": parts, "previous_approval": prior})
	return True


def on_processed(ev, previous_integration, created):
	"""Called by the engine after every (re)processing of a Journal Entry event."""
	sig, parts = compute_signature(ev)
	changed = _changed_parts(ev.signature_parts, parts) if ev.current_signature else []
	vals = {"current_signature": sig, "signature_parts": json.dumps(parts)}
	if created or (changed and ev.current_signature != sig):
		vals["last_material_editor"] = frappe.session.user
	_set(ev, **vals)
	prev_q = ev.queue_status
	if ev.cancellation_status == "Cancelled":
		_invalidate(ev, _("Source cancelled."), changed)
	elif (ev.approval_status == "Approved" and ev.approved_signature and ev.approved_signature != sig) or \
			(ev.review_status == "Submitted for Review" and ev.submitted_signature and ev.submitted_signature != sig):
		_invalidate(ev, _("Material change after review/approval: {0}.").format(", ".join(changed) or _("source or mapping data")), changed)
	new_q = queue_status(ev)
	if new_q != ev.queue_status:
		_set(ev, queue_status=new_q)
	if created:
		audit(ev, "Event Captured", None, ev.queue_status, None, {"source": f"{ev.source_doctype} {ev.source_name}"})
	if previous_integration != ev.integration_status or created:
		if ev.posting_batch:
			audit(ev, "Batch Prepared", previous_integration, ev.integration_status, None, {"batch": ev.posting_batch})
		failed = ev.integration_status in ("Validation Failed", "Missing Mapping")
		audit(ev, "Validation Failed" if failed else "Validation Completed", previous_integration, ev.integration_status, (ev.error_details or "")[:300] if failed else None)
		if ev.integration_status == "Dry Run Completed":
			audit(ev, "Dry Run Completed", previous_integration, ev.integration_status, None, {"batch": ev.posting_batch})


def on_cancelled(ev):
	prev = ev.queue_status
	_invalidate(ev, _("Source cancelled."))
	_set(ev, queue_status="Source Cancelled")
	audit(ev, "Source Cancelled", prev, "Source Cancelled", None, {"posting_batch_invalidated": ev.posting_batch})


# ------------------------------------------------------------------ hooks that re-validate approvals
def _events_for_mapping(mapping):
	batches = {r.parent for r in frappe.get_all("T24 Posting Entry", filters={"mapping": mapping, "parenttype": "T24 Posting Batch"}, fields=["parent"])}
	return frappe.get_all("T24 Accounting Event", filters={"posting_batch": ["in", list(batches) or ["__none__"]]}, pluck="name")


def _reprocess_safely(names):
	for n in names:
		frappe.db.savepoint("t24_queue_reval")
		try:
			ev = frappe.get_doc("T24 Accounting Event", n)
			if ev.source_doctype == "Journal Entry" and ev.cancellation_status != "Cancelled":
				engine.process_source("Journal Entry", ev.source_name)
		except Exception as e:
			frappe.db.rollback(save_point="t24_queue_reval")
			frappe.log_error(title="T24 queue revalidation failed", message=f"{type(e).__name__}: {e}")


def on_mapping_changed(doc, method=None):
	if frappe.flags.get("t24_engine_running"):
		return
	_reprocess_safely(_events_for_mapping(doc.name))


def on_connection_changed(doc, method=None):
	if frappe.flags.get("t24_engine_running"):
		return
	batches = frappe.get_all("T24 Posting Batch", filters={"connection": doc.name}, pluck="name")
	names = frappe.get_all("T24 Accounting Event", filters={"posting_batch": ["in", batches or ["__none__"]],
		"queue_status": ["in", ["Pending Review", "Pending Approval", "Approved - Posting On Hold"]]}, pluck="name")
	_reprocess_safely(names)


# ------------------------------------------------------------------ approval requirements
def execution_blockers():
	"""T24 execution requirements. Local approval never changes any of them."""
	conn = frappe.db.get_value("T24 Connection Settings", {}, ["protocol", "verify_ssl"], as_dict=True) or {}
	https = (conn.get("protocol") or "").upper() == "HTTPS"
	items = [
		("Dedicated write-authorized OFS source", "ERP.OFS does not exist; MB.OFS/GCS/TWS must not be used."),
		("Dedicated integration user", "ERP.MAKER has not been created."),
		("Secure transport", "HTTPS with certificate verification is required." + ("" if https else " The connection profile uses plain HTTP.")),
		("Verified T24 posting application", "DATA.CAPTURE,LCL is a candidate only; its use for posting is not verified."),
		("Verified T24 Maker/Checker", "The T24 authorization workflow (DATA.CAPTURE,AUTH, one authoriser) has not been verified end to end."),
		("Verified transaction codes", "116/166 were observed in BrowserWeb; their accounting suitability for depreciation is not approved."),
		("Verified target classifications", "Category 64605 is still Unknown."),
		("Verified batch atomicity", "Atomic posting of multi-line batches in T24 is unverified."),
		("Verified multi-currency semantics", "Foreign-currency posting in T24 is unverified."),
		("Verified final GL posting enquiry", "No read-only enquiry confirms final GL posting."),
		("Verified reversal process", "No T24 reversal workflow exists or is verified.")]
	return [{"requirement": r, "status": "Unresolved", "detail": d} for r, d in items]


def approval_requirements(ev):
	"""Returns (list of unmet LOCAL requirements, dict of check results). Pure read except for the fresh re-extraction."""
	checks, bad = [], []

	def chk(name, ok, detail=""):
		checks.append({"check": name, "ok": bool(ok), "detail": detail})
		if not ok:
			bad.append(f"{name}: {detail}" if detail else name)
	je = frappe.db.get_value(ev.source_doctype, ev.source_name, ["docstatus", "company"], as_dict=True) if frappe.db.exists(ev.source_doctype, ev.source_name) else None
	chk(_("Source submitted"), je and je.docstatus == 1, _("source document is not submitted or no longer exists"))
	chk(_("Source not cancelled"), ev.cancellation_status != "Cancelled" and (not je or je.docstatus != 2), _("source was cancelled"))
	fp_ok = False
	if je and je.docstatus == 1:
		fp_ok = engine.SOURCE_ADAPTERS[ev.source_doctype](frappe.get_doc(ev.source_doctype, ev.source_name))["fingerprint"] == ev.fingerprint
	chk(_("Source fingerprint unchanged"), fp_ok, _("the source changed after it was captured"))
	b = frappe.get_doc("T24 Posting Batch", ev.posting_batch) if ev.posting_batch and frappe.db.exists("T24 Posting Batch", ev.posting_batch) else None
	chk(_("Posting batch balanced"), b and b.balanced_status == "Balanced", _("no balanced posting batch"))
	chk(_("Mappings exist"), ev.mapping_status in ("Complete", "Pending") and b, _("a required mapping is missing or ambiguous"))
	maps = {}
	if b:
		for r in b.debit_entries + b.credit_entries:
			maps[r.mapping] = frappe.db.get_value("T24 Account Mapping", r.mapping, ["verification_status", "approval_status", "mapping_status", "transaction_code", "t24_target_type", "t24_category", "currency", "t24_company"], as_dict=True) if r.mapping else None
	chk(_("Mappings verified"), maps and all(m and m.verification_status == "Verified" for m in maps.values()), _("a mapping is not verified"))
	chk(_("Mappings approved"), maps and all(m and m.approval_status == "Approved" for m in maps.values()), _("a mapping is not approved"))
	chk(_("Transaction codes valid"), maps and all(m and (m.transaction_code or "").strip() for m in maps.values()), _("a transaction code is missing"))
	chk(_("Currency valid"), maps and b and all(m and m.mapping_status == "Validated" and m.currency == b.currency for m in maps.values()) and not ev.multi_currency, _("currency validation failed or the entry is multi-currency"))
	conf = engine.company_t24(ev.company) or {}
	chk(_("Company valid"), conf.get("t24_company_id") and ev.t24_company == conf.get("t24_company_id") and b and all(m and (not m.t24_company or m.t24_company == ev.t24_company) for m in maps.values()), _("company validation failed"))
	chk(_("Accounting classification verified"), maps and all(m and (m.t24_target_type != "P&L Category" or frappe.db.get_value("T24 Category", m.t24_category, "classification") == "Profit and Loss") for m in maps.values()), _("T24 P&L category classification is not verified"))
	chk(_("Duplicate check"), ev.validation_status != "Failed" or "Duplicate" not in (ev.error_details or ""), _("a duplicate accounting event exists"))
	chk(_("Successful dry run"), b and b.verification_status == "Dry Run Passed" and ev.integration_status in ("Dry Run Completed", "Ready for Review", "Posting Disabled"), _("no successful dry run"))
	chk(_("Validation passed"), ev.validation_status == "Passed", _("validation has not passed"))
	return bad, checks


# ------------------------------------------------------------------ workflow actions
def _refresh(ev_name):
	ev = frappe.get_doc("T24 Accounting Event", ev_name)
	frappe.flags.t24_engine_running = True
	try:
		if ev.source_doctype == "Journal Entry" and frappe.db.get_value("Journal Entry", ev.source_name, "docstatus") == 1:
			from lbi_core_banking_integration import asset_integration as ai
			if ev.source_event_type == "Depreciation Entry":
				ai.process_journal_entry(ev.source_name)
			engine.process_source("Journal Entry", ev.source_name)
	finally:
		frappe.flags.t24_engine_running = False
	return frappe.get_doc("T24 Accounting Event", ev_name)


@frappe.whitelist()
def validate_batch(event: str):
	ev = _event(event, PREPARE_ROLES)
	ev = _refresh(ev.name)
	audit(ev, "Reprocessed", ev.queue_status, ev.queue_status, "Validate batch")
	return {"queue_status": ev.queue_status, "integration_status": ev.integration_status}


@frappe.whitelist()
def run_dry_run(event: str):
	ev = _event(event, PREPARE_ROLES)
	if ev.approval_status == "Approved" or ev.review_status == "Submitted for Review":
		frappe.throw(_("A batch under review or approved cannot be re-run; return or reject it first."))
	ev = _refresh(ev.name)
	if ev.posting_batch:
		frappe.flags.t24_engine_running = True
		try:
			frappe.get_doc("T24 Posting Batch", ev.posting_batch).run_dry_run()
		finally:
			frappe.flags.t24_engine_running = False
		ev = _refresh(ev.name)
	return {"queue_status": ev.queue_status, "dry_run": frappe.db.get_value("T24 Posting Batch", ev.posting_batch, "verification_status") if ev.posting_batch else None}


reprocess = validate_batch


@frappe.whitelist()
def submit_for_review(event: str):
	"""Maker step."""
	ev = _event(event, (MAKER,))
	ev = _refresh(ev.name)
	if queue_status(ev) != "Dry Run Completed" or ev.integration_status != "Dry Run Completed":
		frappe.throw(_("Only an event with a successful dry run can be submitted for review (current: {0}).").format(ev.queue_status))
	prev = ev.queue_status
	sig = ev.current_signature
	_set(ev, review_status="Submitted for Review", approval_status="Pending", submitted_by=frappe.session.user, submitted_on=now_datetime(),
		submitted_signature=sig, reviewed_by=None, approved_by=None, approved_on=None, approved_signature=None, last_decision_reason=None)
	_set(ev, queue_status=queue_status(ev))
	audit(ev, "Submitted for Review", prev, ev.queue_status)
	return ev.queue_status


def _independence(ev, user):
	b = frappe.db.get_value("T24 Posting Batch", ev.posting_batch, "owner") if ev.posting_batch else None
	src_owner = frappe.db.get_value(ev.source_doctype, ev.source_name, "owner")
	blocked = {"Maker who submitted it": ev.submitted_by, "creator of the event": ev.owner, "creator of the batch": b,
		"creator of the source document": src_owner, "last material editor": ev.last_material_editor}
	for why, who in blocked.items():
		if who and who == user:
			frappe.throw(_("Independence rule: you are the {0} and cannot review or approve this batch.").format(_(why)), frappe.PermissionError)


@frappe.whitelist()
def start_review(event: str):
	ev = _event(event, (CHECKER,))
	if ev.review_status != "Submitted for Review":
		frappe.throw(_("The event has not been submitted for review."))
	_independence(ev, frappe.session.user)
	prev = ev.queue_status
	_set(ev, reviewed_by=frappe.session.user)
	_set(ev, queue_status=queue_status(ev))
	audit(ev, "Review Started", prev, ev.queue_status)
	return ev.queue_status


@frappe.whitelist()
def approve(event: str, remarks: str | None = None):
	"""Checker step: LOCAL approval of the preparation. It does not authorize or post anything in T24."""
	ev = _event(event, (CHECKER,))
	if ev.review_status != "Submitted for Review" or ev.approval_status != "Pending":
		frappe.throw(_("Only an event that was submitted for review can be approved."))
	_independence(ev, frappe.session.user)
	submitted_sig = ev.submitted_signature
	ev = _refresh(ev.name)  # fresh evaluation; any material change invalidates the submission
	if ev.review_status != "Submitted for Review" or ev.submitted_signature != submitted_sig or ev.current_signature != submitted_sig:
		frappe.throw(_("The batch changed after it was submitted for review; it must be validated and submitted again."))
	bad, _checks = approval_requirements(ev)
	if bad:
		audit(ev, "Posting Blocked", ev.queue_status, ev.queue_status, "; ".join(bad)[:500])
		frappe.throw(_("Approval blocked:") + "<br>" + "<br>".join(bad))
	prev = ev.queue_status
	_set(ev, approval_status="Approved", approved_by=frappe.session.user, approved_on=now_datetime(), approved_signature=ev.current_signature,
		reviewed_by=ev.reviewed_by or frappe.session.user, last_decision_reason=remarks)
	_set(ev, queue_status=queue_status(ev))
	audit(ev, "Approved", prev, ev.queue_status, remarks, {"note": "local approval only; not a T24 authorization; execution blockers remain"})
	return ev.queue_status


def _decide(event, reason, kind):
	ev = _event(event, (CHECKER,))
	if not (reason or "").strip():
		frappe.throw(_("A reason is required."))
	if ev.review_status != "Submitted for Review":
		frappe.throw(_("The event has not been submitted for review."))
	prev = ev.queue_status
	if kind == "Rejected":
		_set(ev, approval_status="Rejected", review_status="Not Submitted", reviewed_by=frappe.session.user, last_decision_reason=reason, approved_by=None, approved_on=None)
	else:
		_set(ev, approval_status="Not Requested", review_status="Returned for Correction", reviewed_by=frappe.session.user, last_decision_reason=reason, approved_by=None, approved_on=None)
	_set(ev, queue_status=queue_status(ev) if kind == "Rejected" else BASE_STATUS.get(ev.integration_status, "Draft"), submitted_signature=None)
	audit(ev, "Rejected" if kind == "Rejected" else "Returned for Correction", prev, ev.queue_status, reason)
	return ev.queue_status


@frappe.whitelist()
def reject(event: str, reason: str):
	return _decide(event, reason, "Rejected")


@frappe.whitelist()
def return_for_correction(event: str, reason: str):
	return _decide(event, reason, "Returned")


@frappe.whitelist()
def send_to_t24(event: str):
	"""Execution is disabled on the server. This exists only to refuse (and audit) any attempt."""
	ev = _event(event, VIEW_ROLES)
	audit(ev, "Posting Blocked", ev.queue_status, ev.queue_status, _("Send to T24 attempted; financial posting is disabled."))
	frappe.throw(_("Financial posting is disabled. Nothing was sent to T24."), frappe.PermissionError)


# ------------------------------------------------------------------ queries
def _queue_filters(f):
	flt_ = {"company": ["in", allowed_companies() or ["__none__"]], "source_doctype": ["is", "set"]}
	for k, fld in (("company", "company"), ("t24_company", "t24_company"), ("source_doctype", "source_doctype"), ("journal_entry_type", "source_event_type"),
			("currency", "company_currency"), ("posting_date", "posting_date"), ("integration_status", "queue_status"),
			("validation_status", "validation_status"), ("mapping_status", "mapping_status"), ("approval_status", "approval_status"), ("maker", "submitted_by")):
		if f.get(k):
			flt_[fld] = f[k] if k != "company" else ["in", [c for c in allowed_companies() if c == f[k]] or ["__none__"]]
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
		flt_["posting_batch"] = ["in", [b for b in bs if "posting_batch" not in flt_ or b in flt_["posting_batch"][1]] or ["__none__"]]
	return flt_


@frappe.whitelist()
def get_queue(filters: str | dict | None = None, page: int = 1, page_size: int = 20, search: str | None = None):
	_require(VIEW_ROLES)
	f = frappe.parse_json(filters) or {}
	page, size = max(cint(page), 1), min(max(cint(page_size), 5), 100)
	flt_ = _queue_filters(f)
	or_f = None
	if f.get("checker"):
		or_f = [["approved_by", "=", f["checker"]], ["reviewed_by", "=", f["checker"]]]
	if search:
		flt_["source_name"] = ["like", f"%{search}%"]
	total = len(frappe.get_all("T24 Accounting Event", filters=flt_, or_filters=or_f, pluck="name"))
	evs = frappe.get_all("T24 Accounting Event", filters=flt_, or_filters=or_f, order_by="posting_date desc, creation desc", start=(page - 1) * size, page_length=size,
		fields=["name", "source_name", "source_doctype", "company", "t24_company", "posting_date", "company_currency", "total_debit", "total_credit",
			"difference", "mapping_status", "validation_status", "queue_status", "integration_status", "review_status", "approval_status", "last_attempt",
			"submitted_by", "reviewed_by", "approved_by", "error_details", "posting_batch", "owner", "source_event_type"])
	nblock = len(execution_blockers())
	rows = []
	for e in evs:
		created_by = frappe.db.get_value(e.source_doctype, e.source_name, "owner") if frappe.db.exists(e.source_doctype, e.source_name) else e.owner
		rows.append(dict(e, event=e.name, currency=e.company_currency, dry_run_status=frappe.db.get_value("T24 Posting Batch", e.posting_batch, "verification_status") if e.posting_batch else "Not Run",
			posting_availability=_("Disabled - {0} T24 execution blockers unresolved").format(nblock), created_by=created_by,
			maker=e.submitted_by, current_errors=(e.error_details or "")[:300]))
	return {"rows": rows, "total": total, "page": page, "page_size": size, "pages": max((total + size - 1) // size, 1)}


@frappe.whitelist()
def get_batch_review(event: str):
	ev = _event(event)
	info = {"event": ev.name, "queue_status": ev.queue_status, "integration_status": ev.integration_status, "review_status": ev.review_status,
		"approval_status": ev.approval_status, "maker": ev.submitted_by, "reviewed_by": ev.reviewed_by, "approved_by": ev.approved_by,
		"last_decision_reason": ev.last_decision_reason, "posting_blockers": ev.posting_blockers}
	src = {"doctype": ev.source_doctype, "name": ev.source_name, "posting_date": ev.posting_date, "company": ev.company, "currency": ev.company_currency,
		"finance_book": ev.finance_book, "cost_center": ev.cost_center, "status": ev.source_doc_status}
	erp, dims = [], {}
	if frappe.db.exists(ev.source_doctype, ev.source_name) and ev.source_doctype == "Journal Entry":
		je = frappe.get_doc("Journal Entry", ev.source_name)
		sdata = engine.extract_journal_entry(je)
		for l in sdata["lines"]:
			erp.append({"row": l["row"], "account": l["account"], "debit": l["base_amount"] if l["direction"] == "Debit" else 0,
				"credit": l["base_amount"] if l["direction"] == "Credit" else 0, "account_currency": l["currency"], "amount_in_account_currency": l["amount"],
				"cost_center": l["cost_center"], "reference": f"{l['reference_type'] or ''} {l['reference_name'] or ''}".strip(), "asset_category": l["asset_category"]})
			dims.update(l["dimensions"])
		src["accounting_dimensions"] = dims
		src["owner"] = je.owner
	t24 = []
	if ev.posting_batch and frappe.db.exists("T24 Posting Batch", ev.posting_batch):
		b = frappe.get_doc("T24 Posting Batch", ev.posting_batch)
		for side, rows in (("Debit", b.debit_entries), ("Credit", b.credit_entries)):
			for r in rows:
				m = frappe.db.get_value("T24 Account Mapping", r.mapping, ["t24_target_type", "t24_account", "t24_category", "transaction_code", "direction",
					"position_type", "verification_status", "approval_status"], as_dict=True) if r.mapping else {}
				t24.append({"side": side, "source_row": r.source_row, "t24_target_type": m.get("t24_target_type"),
					"t24_internal_account": frappe.db.get_value("T24 Account", m.get("t24_account"), "t24_record_id") if m.get("t24_account") else None,
					"t24_category": frappe.db.get_value("T24 Category", m.get("t24_category"), "category_code") if m.get("t24_category") else None,
					"transaction_code": m.get("transaction_code"), "direction": m.get("direction"), "amount": r.amount, "currency": b.currency,
					"position_type": m.get("position_type"), "mapping": r.mapping, "mapping_verification": m.get("verification_status"), "mapping_approval": m.get("approval_status")})
	bad, checks = approval_requirements(ev)
	return {"info": info, "source": src, "erpnext_entries": erp, "proposed_t24_entries": t24, "checks": checks, "unmet_local_requirements": bad,
		"dry_run": frappe.db.get_value("T24 Posting Batch", ev.posting_batch, ["verification_status", "error_message"], as_dict=True) if ev.posting_batch else None,
		"execution_blockers": execution_blockers(),
		"note": _("ERPNext entries are the actual accounting records; the T24 entries are a PROPOSAL. Local approval is not a T24 authorization.")}


@frappe.whitelist()
def get_audit_history(event: str):
	_event(event)
	return frappe.get_all("T24 Integration Audit", filters={"event": event}, order_by="creation asc, name asc",
		fields=["name", "action", "previous_status", "new_status", "user", "timestamp", "reason", "fingerprint", "details"])


@frappe.whitelist()
def get_execution_readiness():
	_require(VIEW_ROLES)
	return execution_blockers()


@frappe.whitelist()
def get_queue_dashboard(company: str | None = None):
	_require(VIEW_ROLES)
	cos = [c for c in allowed_companies() if not company or c == company]
	evs = frappe.get_all("T24 Accounting Event", filters={"company": ["in", cos or ["__none__"]]}, fields=["queue_status", "approval_status", "company_currency",
		"total_debit", "submitted_on", "processing_error", "validation_status", "posting_batch", "cancellation_status", "integration_status"])
	cnt = lambda s: sum(1 for e in evs if e.queue_status == s)
	by_ccy = {}
	for e in evs:
		if e.cancellation_status != "Cancelled":
			d = by_ccy.setdefault(e.company_currency or "?", {})
			d[e.queue_status] = flt(d.get(e.queue_status, 0)) + flt(e.total_debit)
	age = {"pending_review": {"<1 day": 0, "1-3 days": 0, "3-7 days": 0, ">7 days": 0}, "pending_approval": {"<1 day": 0, "1-3 days": 0, "3-7 days": 0, ">7 days": 0}}
	for e in evs:
		if e.queue_status in ("Pending Review", "Pending Approval") and e.submitted_on:
			d = date_diff(nowdate(), get_datetime(e.submitted_on).date())
			age["pending_review" if e.queue_status == "Pending Review" else "pending_approval"]["<1 day" if d < 1 else "1-3 days" if d <= 3 else "3-7 days" if d <= 7 else ">7 days"] += 1
	return {"total_events": len(evs), "draft_batches": cnt("Draft"), "missing_mappings": cnt("Missing Mapping"), "pending_mapping_approvals": cnt("Pending Mapping Approval"),
		"validation_failures": cnt("Validation Failed"), "successful_dry_runs": cnt("Dry Run Completed"), "pending_review": cnt("Pending Review"),
		"pending_approval": cnt("Pending Approval"), "rejected": cnt("Rejected"), "approved_on_hold": cnt("Approved - Posting On Hold"),
		"cancelled_sources": cnt("Source Cancelled"), "invalidated_approvals": sum(1 for e in evs if e.approval_status == "Invalidated"),
		"integration_exceptions": sum(1 for e in evs if e.processing_error or e.queue_status == "Validation Failed"),
		"totals_by_currency": by_ccy, "ageing": age, "execution_blockers_unresolved": len(execution_blockers())}


# ------------------------------------------------------------------ queue recovery
def recovery_items(companies, limit=200):
	"""Extra recovery categories beyond missing events: invalidated approvals, outdated mappings, revalidation needed, cancelled sources."""
	out = []
	for e in frappe.get_all("T24 Accounting Event", filters={"company": ["in", companies or ["__none__"]], "source_doctype": "Journal Entry"}, limit=limit,
			fields=["name", "source_name", "company", "posting_date", "source_event_type", "approval_status", "cancellation_status", "queue_status", "current_signature"]):
		ev = frappe.get_doc("T24 Accounting Event", e.name)
		src_doc = frappe.db.get_value("Journal Entry", e.source_name, "docstatus")
		reason = None
		if src_doc == 2 and e.cancellation_status != "Cancelled":
			reason = "Cancelled source document"
		elif e.approval_status == "Invalidated":
			reason = "Invalidated approval"
		elif e.cancellation_status != "Cancelled" and ev.posting_batch:
			sig, _p = compute_signature(ev)
			if sig != e.current_signature:
				reason = "Requires revalidation (outdated mappings or batch)" if e.queue_status not in ("Pending Review", "Pending Approval", "Approved - Posting On Hold") else "Requires revalidation (outdated approval)"
		if reason:
			out.append({"name": e.source_name, "company": e.company, "posting_date": e.posting_date, "voucher_type": e.source_event_type, "reason": reason, "event": e.name})
	return out


def on_batch_changed(doc, method=None):
	"""A user edited a posting batch directly: re-validate the event that owns it (invalidates reviews/approvals if material)."""
	if frappe.flags.get("t24_engine_running"):
		return
	_reprocess_safely(frappe.get_all("T24 Accounting Event", filters={"posting_batch": doc.name}, pluck="name"))
