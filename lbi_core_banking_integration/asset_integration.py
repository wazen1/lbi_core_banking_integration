"""Native ERPNext Asset / depreciation -> T24 Posting Batch preparation (LOCAL ONLY).

ERPNext stays the source of truth: depreciation is calculated and booked by the native Assets module
(Asset Depreciation Schedule -> Journal Entry of voucher type "Depreciation Entry", rows referencing the Asset).
This module only reads that Journal Entry, records a T24 Asset Event (idempotent), and prepares a T24 Posting Batch
through the existing mapping engine. It never calls T24, never creates reversals, never changes ERPNext financial records,
and the "Posted" / "Reconciled" statuses are reserved and unreachable.
"""
import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime

from lbi_core_banking_integration import accounting_engine as engine

MANAGE_ROLES = ("System Manager", "T24 Integration Manager", "Accounts Manager")
VIEW_ROLES = MANAGE_ROLES + ("Accounts User",)
DEPRECIATION_VOUCHER = "Depreciation Entry"


def _manage():
	frappe.only_for(MANAGE_ROLES)


def _view():
	frappe.only_for(VIEW_ROLES)


# ---------------------------------------------------------------- source identification
company_t24 = engine.company_t24
candidate_mappings = engine.candidate_mappings


def source_from_journal_entry(je) -> dict:
	"""Native depreciation event as ERPNext generated it (extraction is shared with the central engine). No recalculation."""
	if je.voucher_type != DEPRECIATION_VOUCHER:
		raise ValueError(_("Journal Entry {0} is not a native Depreciation Entry.").format(je.name))
	src = engine.extract_journal_entry(je)
	if len(src["assets"]) != 1:
		raise ValueError(_("A depreciation entry must reference exactly one Asset (found {0}).").format(len(src["assets"])))
	row = frappe.db.get_value("Depreciation Schedule", {"journal_entry": je.name}, ["name", "parent", "schedule_date"], as_dict=True)
	src.update({"asset": src["assets"][0], "journal_entry": je.name, "schedule_ref": row.parent if row else "",
		"schedule_row": row.name if row else "", "amount": src["debit"]})
	return src


def idempotency_key(src: dict) -> str:
	return "|".join(str(src.get(k) or "") for k in ("company", "asset", "journal_entry", "finance_book", "schedule_row", "posting_date"))


def validate_depreciation(src: dict) -> list:
	"""Asset-specific checks run inside the central engine (registered below)."""
	reasons = []
	if len(src.get("assets") or []) != 1:
		return [_("A depreciation entry must reference exactly one Asset (found {0}).").format(len(src.get("assets") or []))]
	row = frappe.db.get_value("Depreciation Schedule", {"journal_entry": src["source_name"]}, ["name"], as_dict=True)
	if not row:
		return [_("The Journal Entry is not linked to a native Depreciation Schedule row.")]
	key = "|".join([src["company"], src["assets"][0], src["source_name"], src["finance_book"], row.name, str(src["posting_date"])])
	dups = frappe.get_all("T24 Asset Event", filters={"asset": src["assets"][0], "finance_book": src["finance_book"],
		"posting_date": src["posting_date"], "schedule_row": row.name, "source_state": "Submitted", "idempotency_key": ["!=", key]}, pluck="name")
	if dups:
		reasons.append(_("Duplicate accounting event: {0} already represents this asset, finance book, schedule row and posting date.").format(", ".join(dups)))
	return reasons


engine.VALIDATORS.setdefault(DEPRECIATION_VOUCHER, []).append(validate_depreciation)


def evaluate(src: dict, asset_category: str) -> dict:
	"""Mapping/currency/company/balance evaluation: the central engine's logic (asset category is the context)."""
	return engine.evaluate(src, asset_category, extra_validation=False)


# ---------------------------------------------------------------- processing
def process_journal_entry(je_name: str, create_batch: bool = True) -> str:
	"""Asset layer on top of the central engine. ONE accounting event and ONE posting batch exist per Journal Entry (engine);
	this adds/refreshes the T24 Asset Event (idempotent) linked to them. Returns the asset event name."""
	je = frappe.get_doc("Journal Entry", je_name)
	if je.docstatus == 2:
		return cancel_journal_entry(je_name)
	if je.docstatus != 1:
		raise ValueError(_("Only submitted Journal Entries are processed."))
	src = source_from_journal_entry(je)
	if not (company_t24(src["company"]) or {}).get("t24_company_id"):
		raise ValueError(_("Company {0} is not configured for T24.").format(src["company"]))
	cev = frappe.get_doc("T24 Accounting Event", engine.process_source("Journal Entry", je_name, create_batch))
	asset_category = frappe.db.get_value("Asset", src["asset"], "asset_category")
	key = idempotency_key(src)
	name = frappe.db.get_value("T24 Asset Event", {"idempotency_key": key})
	ev = frappe.get_doc("T24 Asset Event", name) if name else frappe.new_doc("T24 Asset Event")
	ev.update({"idempotency_key": key, "company": src["company"], "asset": src["asset"], "asset_category": asset_category,
		"finance_book": src["finance_book"], "journal_entry": src["journal_entry"], "schedule_ref": src["schedule_ref"],
		"schedule_row": src["schedule_row"], "posting_date": src["posting_date"], "amount": src["amount"], "currency": src["currency"],
		"source_state": "Submitted", "integration_status": cev.integration_status, "posting_batch": cev.posting_batch,
		"accounting_event": cev.name, "last_processed": now_datetime(), "validation_message": cev.error_details})
	ev.flags.ignore_permissions = True
	ev.save() if name else ev.insert()
	return ev.name


def cancel_journal_entry(je_name: str) -> str | None:
	"""Cancelled/amended Journal Entry: the central event and batch are invalidated by the engine; asset events follow.
	No reversal is created in T24 (see the phase report for future reversal requirements)."""
	engine.cancel_source("Journal Entry", je_name)
	names = frappe.get_all("T24 Asset Event", filters={"journal_entry": je_name}, pluck="name")
	for n in names:
		ev = frappe.get_doc("T24 Asset Event", n)
		ev.source_state, ev.integration_status, ev.last_processed = "Cancelled", "Source Cancelled", now_datetime()
		ev.validation_message = _("Source Journal Entry was cancelled. Any T24 posting batch for it is void; a T24 reversal is not implemented.")
		ev.flags.ignore_permissions = True
		ev.save()
	return names[0] if names else None


# ---------------------------------------------------------------- doc_events (never block ERPNext)
def on_journal_entry_submit(doc, method=None):
	_hook(doc, process_journal_entry)


def on_journal_entry_cancel(doc, method=None):
	_hook(doc, lambda n: cancel_journal_entry(n))


def _hook(doc, fn):
	if doc.voucher_type != DEPRECIATION_VOUCHER or not (company_t24(doc.company) or {}).get("t24_company_id"):
		return
	frappe.db.savepoint("t24_asset_hook")
	try:
		fn(doc.name)
	except Exception as e:
		frappe.db.rollback(save_point="t24_asset_hook")
		frappe.log_error(title="T24 asset integration hook failed", message=f"{type(e).__name__}: {e}")


# ---------------------------------------------------------------- whitelisted actions
@frappe.whitelist()
def process_journal_entry_api(journal_entry: str):
	_manage()
	return process_journal_entry(journal_entry)


@frappe.whitelist()
def reprocess_event(event: str):
	_manage()
	je = frappe.db.get_value("T24 Asset Event", event, "journal_entry")
	return process_journal_entry(je)


@frappe.whitelist()
def mark_ready(event: str):
	"""Only an event whose dry run passed with approved and verified mappings can be marked Ready for Review."""
	_manage()
	ev = frappe.get_doc("T24 Asset Event", event)
	ev.flags.ignore_permissions = True
	if ev.integration_status != "Dry Run Completed":
		frappe.throw(_("Only an event with a completed, clean dry run can be marked Ready for Review (current: {0}).").format(ev.integration_status))
	ev.integration_status = "Ready for Review"
	ev.save()
	return ev.integration_status


@frappe.whitelist()
def request_posting(event: str):
	"""Financial posting is disabled: this records the request outcome only and sends nothing to T24."""
	_manage()
	ev = frappe.get_doc("T24 Asset Event", event)
	ev.flags.ignore_permissions = True
	ev.integration_status = "Posting Disabled"
	ev.validation_message = _("Financial posting is disabled. No request was sent to T24.")
	ev.save()
	frappe.throw(_("Financial posting is disabled. No request was sent to T24."), frappe.PermissionError)


# ---------------------------------------------------------------- native form support
def _category_accounts(asset_category, company):
	row = frappe.db.get_value("Asset Category Account", {"parent": asset_category, "company_name": company},
		["fixed_asset_account", "accumulated_depreciation_account", "depreciation_expense_account", "capital_work_in_progress_account"], as_dict=True)
	return row or {}


def _map_info(company, account, direction, asset_category):
	if not account:
		return {"account": None, "status": "No account configured"}
	ms = candidate_mappings(company, account, direction, asset_category)
	if not ms:
		return {"account": account, "status": "Missing Mapping", "mappings": []}
	if len(ms) > 1:
		return {"account": account, "status": "Ambiguous", "mappings": [m.name for m in ms]}
	m = ms[0]
	return {"account": account, "status": "Approved" if m.approval_status == "Approved" and m.verification_status == "Verified" else
		("Pending" if m.approval_status == "Pending" else m.approval_status), "mapping": m.name, "t24_target_type": m.t24_target_type,
		"t24_category": frappe.db.get_value("T24 Category", m.t24_category, "category_code") if m.t24_category else None,
		"t24_account": frappe.db.get_value("T24 Account", m.t24_account, "t24_record_id") if m.t24_account else None,
		"transaction_code": m.transaction_code, "verification_status": m.verification_status, "approval_status": m.approval_status,
		"mapping_status": m.mapping_status}


@frappe.whitelist()
def get_category_t24_info(asset_category: str, company: str | None = None):
	_view()
	companies = [company] if company else frappe.get_all("Asset Category Account", filters={"parent": asset_category}, pluck="company_name")
	out = []
	for c in companies:
		a = _category_accounts(asset_category, c)
		if not (company_t24(c) or {}).get("t24_company_id"):
			out.append({"company": c, "t24_enabled": False})
			continue
		cost = _map_info(c, a.get("fixed_asset_account"), "Debit", asset_category)
		dep = _map_info(c, a.get("depreciation_expense_account"), "Debit", asset_category)
		acc = _map_info(c, a.get("accumulated_depreciation_account"), "Credit", asset_category)
		sts = [x["status"] for x in (dep, acc)]
		ready = lambda xs: "Ready" if all(x["status"] == "Approved" for x in xs) else ("Missing" if any(x["status"] in ("Missing Mapping", "No account configured") for x in xs) else "Not ready")
		out.append({"company": c, "t24_enabled": True, "cost": cost, "depreciation_expense": dep, "accumulated_depreciation": acc,
			"depreciation_readiness": ready([dep, acc]), "cost_readiness": ready([cost]), "full_readiness": ready([dep, acc, cost]),
			"mapping_status": "Approved" if all(s == "Approved" for s in sts) else ("Missing Mapping" if "Missing Mapping" in sts else
				("Ambiguous" if "Ambiguous" in sts else "Pending"))})
	return out


@frappe.whitelist()
def get_asset_t24_info(asset: str):
	_view()
	a = frappe.db.get_value("Asset", asset, ["company", "asset_category"], as_dict=True)
	if not a:
		return {}
	conf = company_t24(a.company) or {}
	info = {"company": a.company, "t24_company": conf.get("t24_company_id"), "asset_category": a.asset_category, "t24_enabled": bool(conf.get("t24_company_id"))}
	if not info["t24_enabled"]:
		info["status"] = "Not Integrated"
		info["note"] = _("This company is not configured for T24.")
		return info
	cat = get_category_t24_info(a.asset_category, a.company)
	cat = cat[0] if cat else {}
	info.update({k: cat.get(k) for k in ("cost", "depreciation_expense", "accumulated_depreciation", "mapping_status",
		"depreciation_readiness", "cost_readiness", "full_readiness")})
	ev = frappe.get_all("T24 Asset Event", filters={"asset": asset}, order_by="modified desc", limit=1,
		fields=["name", "integration_status", "posting_batch", "journal_entry", "last_processed", "validation_message"])
	info["last_event"] = ev[0] if ev else None
	info["status"] = ev[0].integration_status if ev else ("Missing Mapping" if cat.get("mapping_status") == "Missing Mapping" else
		("Pending Mapping Approval" if cat.get("mapping_status") == "Pending" else "Not Integrated"))
	rec = frappe.get_all("T24 Financial Reconciliation", filters={"posting_batch": ev[0].posting_batch}, order_by="modified desc", limit=1,
		fields=["name", "status"]) if ev and ev[0].posting_batch else []
	info["reconciliation"] = rec[0] if rec else {"status": "Not Checked"}
	return info


@frappe.whitelist()
def get_asset_dashboard(company: str | None = None, asset_category: str | None = None, finance_book: str | None = None,
		from_date: str | None = None, to_date: str | None = None, status: str | None = None):
	_view()
	companies = [company] if company else frappe.get_all("Company", filters={"t24_company_id": ["is", "set"]}, pluck="name")
	companies = [c for c in companies if (company_t24(c) or {}).get("t24_company_id")]
	af = {"company": ["in", companies or ["__none__"]], "calculate_depreciation": 1, "docstatus": ["!=", 2]}
	if asset_category:
		af["asset_category"] = asset_category
	assets = frappe.get_all("Asset", filters=af, fields=["name", "company", "asset_category"])
	if finance_book:
		with_fb = set(frappe.get_all("Asset Finance Book", filters={"finance_book": finance_book, "parenttype": "Asset"}, pluck="parent"))
		assets = [x for x in assets if x.name in with_fb]
	cache, complete = {}, {"complete": 0, "missing": 0, "pending": 0, "other": 0}
	ready_n = {"depreciation": 0, "cost": 0, "full": 0}
	for x in assets:
		k = (x.asset_category, x.company)
		if k not in cache:
			cache[k] = (get_category_t24_info(*k) or [{}])[0]
		info = cache[k]
		s = info.get("mapping_status")
		complete["complete" if s == "Approved" else "missing" if s == "Missing Mapping" else "pending" if s == "Pending" else "other"] += 1
		ready_n["depreciation"] += info.get("depreciation_readiness") == "Ready"
		ready_n["cost"] += info.get("cost_readiness") == "Ready"
		ready_n["full"] += info.get("full_readiness") == "Ready"
	ef = {"company": ["in", companies or ["__none__"]]}
	if asset_category:
		ef["asset_category"] = asset_category
	if finance_book:
		ef["finance_book"] = finance_book
	if status:
		ef["integration_status"] = status
	if from_date and to_date:
		ef["posting_date"] = ["between", [from_date, to_date]]
	elif from_date:
		ef["posting_date"] = [">=", from_date]
	elif to_date:
		ef["posting_date"] = ["<=", to_date]
	events = frappe.get_all("T24 Asset Event", filters=ef, fields=["integration_status", "amount", "currency", "source_state", "posting_batch"])
	live = [e for e in events if e.source_state == "Submitted"]
	by_ccy = {}
	for e in live:
		by_ccy[e.currency] = flt(by_ccy.get(e.currency, 0)) + flt(e.amount)
	count = lambda st: sum(1 for e in events if e.integration_status == st)
	return {"eligible_assets": len(assets), "assets_complete_mappings": complete["complete"], "assets_missing_mappings": complete["missing"],
		"assets_pending_mappings": complete["pending"], "assets_depreciation_ready": ready_n["depreciation"],
		"assets_cost_mapping_ready": ready_n["cost"], "assets_fully_ready": ready_n["full"], "depreciation_events": len(live),
		"draft_posting_batches": len({e.posting_batch for e in live if e.posting_batch}), "failed_validations": count("Validation Failed"),
		"ready_for_review": count("Ready for Review"), "total_depreciation_by_currency": by_ccy,
		"by_status": {st: count(st) for st in sorted({e.integration_status for e in events})}}
