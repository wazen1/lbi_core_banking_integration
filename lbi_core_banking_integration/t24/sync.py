"""Read-only synchronization from T24 into local mirror DocTypes."""
import json
import re

import frappe
from frappe import _
from frappe.utils import now_datetime

from lbi_core_banking_integration.t24 import parsers
from lbi_core_banking_integration.t24.client import T24Error
from lbi_core_banking_integration.connectors import create_client
from lbi_core_banking_integration.t24.utils import redact

COMMON = ["t24_record_id", "t24_company", "description", "currency", "status"]

# Customer fields. Personal ones are only synchronized when the profile's personal-data switch is on.
CUSTOMER_BASE = ["customer_name", "short_name", "full_name", "mnemonic", "customer_type", "customer_status", "client_status", "branch",
	"language", "customer_since", "nationality", "residence", "sector", "industry", "target_group",
	"account_officer", "customer_segment", "relationship_manager", "internet_banking", "mobile_banking",
	"secure_message", "preferred_channel", "communication_type", "confidential_indicator"]
CUSTOMER_PERSONAL = ["phone_number", "office_phone_number", "mobile_number", "email", "address", "street",
	"building_name", "building_number", "flat_number", "post_code", "po_box", "address_type", "city", "country"]
CUSTOMER_FAMILY = ["Customer", "Customer Details", "Customer Basic Details", "Customer Address and Contact"]

ENTITIES = {
	"Category": ("T24 Category", "category_code", []),
	"Account": ("T24 Account", "account_number", ["category_code", "product", "account_officer"]),
	"Financial Report": ("T24 Financial Report", "report_code", []),
	"Report Line": ("T24 Report Line", "line_code", ["report_code"]),
	"Report Line Content": ("T24 Report Line", "line_code", ["line_content"]),
	**{e: ("T24 Customer", "customer_id", CUSTOMER_BASE + CUSTOMER_PERSONAL) for e in CUSTOMER_FAMILY},
}
ACCOUNTING = ["Category", "Account", "Financial Report", "Report Line", "Report Line Content"]
CIF_RE = re.compile(r"[A-Za-z0-9]{1,20}")


def allowed_customer_fields(settings) -> list[str]:
	chosen = [r.field_name for r in (settings.get("customer_sync_fields") or [])]
	allowed = chosen or list(CUSTOMER_BASE)
	if not settings.import_contact_details:
		allowed = [f for f in allowed if f not in CUSTOMER_PERSONAL]
	return allowed


def _fields(entity, settings=None):
	doctype, code, extra = ENTITIES[entity]
	if entity in CUSTOMER_FAMILY:
		allowed = allowed_customer_fields(settings) if settings else CUSTOMER_BASE
		return ["t24_record_id", "t24_company", code] + [f for f in extra if f in allowed]
	return COMMON + [code] + extra


def make_key(connection, company, record_id, entity=None):
	return f"{connection}::{company or '-'}::{record_id}"


def create_log(sync_type, connection, reference=None):
	log = frappe.get_doc({"doctype": "T24 Sync Log", "sync_type": sync_type, "connection": connection, "reference": reference,
		"status": "Running", "start_time": now_datetime()})
	log.insert(ignore_permissions=True)
	frappe.db.commit()
	return log


def finish_log(log, counts, errors):
	log.update({
		"end_time": now_datetime(),
		"retrieved_records": counts["retrieved"], "created_records": counts["created"],
		"updated_records": counts["updated"], "failed_records": counts["failed"],
		"error_message": "\n".join(errors[:50]) or None,
	})
	if counts.get("fatal"):
		log.status = "Failed"
	elif counts["failed"] == 0:
		log.status = "Success"
	elif counts["created"] + counts["updated"] > 0:
		log.status = "Partial"
	else:
		log.status = "Failed"
	log.save(ignore_permissions=True)
	frappe.db.commit()


def sync_entity(connection: str, entity: str, client=None, criteria: str | None = None,
		extra: dict | None = None, limit: int | None = None, reference: str | None = None) -> str:
	"""Synchronize one entity (optionally with a caller-supplied source-side criterion).

	`criteria`/`extra` are used by targeted syncs (one CIF, one category). Returns the sync log name.
	Never raises for T24 errors.
	"""
	settings = frappe.get_doc("T24 Connection Settings", connection)
	log = create_log(entity, connection, reference)
	counts = {"retrieved": 0, "created": 0, "updated": 0, "failed": 0, "unchanged_touch": 0}
	errors: list[str] = []
	secrets = (settings.get_password("password", raise_exception=False), settings.username)
	try:
		if not settings.enabled:
			raise T24Error(_("Connection is disabled."))
		source = next((s for s in settings.sync_sources if s.entity == entity and (s.enabled or criteria)), None)
		if not source:
			raise T24Error(_("No enabled sync source is configured for {0}.").format(entity))
		eff_criteria = (criteria or source.selection_criteria or "").strip()
		if entity in CUSTOMER_FAMILY and (not eff_criteria or "{" in eff_criteria):
			raise T24Error(_("Customer synchronization requires a Selection Criteria (e.g. @ID:EQ=<customer id>); unrestricted customer enquiries are not allowed."))
		client = client or create_client(settings)
		if criteria:
			source = frappe._dict(source.as_dict())
			source.selection_criteria = criteria
		rows = client.fetch_rows(source)
		counts["retrieved"] = len(rows)
		cap = limit if limit is not None else int(source.max_records or 0)
		if cap:
			rows = rows[:cap]
		colmap = json.loads(source.column_map) if source.column_map else {}
		fields = _fields(entity, settings)
		banking_evidence = (entity == "Account" and source.enquiry_name == "%ACCOUNT"
			and settings.integration_method == "SOAP/OFS"
			and (settings.get("connector_type") or "T24") == "T24"
			and extra and extra.get("customer_cif")
			and eff_criteria == f"CUSTOMER:EQ={extra['customer_cif']}")
		for row in rows:
			try:
				data = parsers.map_row(row, fields, colmap)
				if entity in CUSTOMER_FAMILY and extra and extra.get("customer_cif"):
					if (data.get("t24_record_id") or "").strip() != extra["customer_cif"]:
						raise ValueError("customer identifier mismatch between request and response")
				if entity in CUSTOMER_FAMILY and not data.get("address") and any(data.get(k) for k in ("street", "building_name")):
					data["address"] = ", ".join(data[k] for k in ("flat_number", "building_number", "building_name", "street") if data.get(k))
				if entity == "Account" and not colmap.get("category_code"):
					m = re.fullmatch(r"CATEGORY:EQ=(\w+)", eff_criteria)
					if m:  # T24 returns the category *name*; the selection guarantees the code
						data["category_code"] = m.group(1)
				if extra:
					data.update({k: v for k, v in extra.items() if k != "customer_cif" or entity == "Account"})
				counts[upsert(settings, entity, data)] += 1
				if banking_evidence:
					_record_customer_account(settings, log, row, extra["customer_cif"], eff_criteria)
			except Exception as e:
				counts["failed"] += 1
				if len(errors) < 20:
					errors.append(redact(f"Row failed: {type(e).__name__}: {e}", secrets))
		if cap and counts["retrieved"] > cap:
			errors.append(_("Sample limit: only first {0} of {1} records processed.").format(cap, counts["retrieved"]))
		if banking_evidence:
			complete = not counts["failed"] and len(rows) == counts["retrieved"]
			frappe.get_doc({"doctype": "T24 Data Source", "connection": connection,
				"t24_company": settings.company_id, "sync_log": log.name,
				"retrieved_on": now_datetime(), "enquiry": "%ACCOUNT", "criteria": eff_criteria,
				"source_group": "Relationship", "success": int(complete),
				"verification": "Verified with limits" if complete else "Failed",
				"records_returned": counts["retrieved"], "records_imported": counts["created"],
				"records_updated": counts["updated"],
				"limitations": "Customer selection verified; balance meaning and effective date unverified."
					+ (" Incomplete local import." if not complete else "")}).insert(ignore_permissions=True)
	except (T24Error, ValueError, json.JSONDecodeError) as e:
		errors.append(redact(str(e), secrets))
		counts["fatal"] = True
	except Exception as e:
		frappe.log_error(title="T24 sync error", message=type(e).__name__)
		errors.append(redact(f"Unexpected error: {type(e).__name__}"))
		counts["fatal"] = True
	finish_log(log, counts, errors)
	if entity == "Account" and criteria and not counts.get("fatal"):
		_record_category_check(settings, criteria, counts["retrieved"])
	return log.name


def _record_customer_account(settings, log, row, cif, criteria):
	"""Preserve the verified relationship and balance from the SAME enquiry response.

	Generic account masters alone are not sufficient for Customer 360. Only the
	verified T24 account/customer selection may create this banking evidence.
	"""
	from types import SimpleNamespace
	from lbi_core_banking_integration.dwh import extract as x

	context = SimpleNamespace(connection=settings.name, company=settings.company_id, log=log)
	context.lineage = lambda enquiry, selection, verification: x.Run.lineage(context, enquiry, selection, verification)
	name, _ = x._store_account(context, row, criteria, "Verified Customer", cif)
	if not name:
		raise ValueError("Account response has no valid account identifier")
	aid = x._first(row, "id", "account_id")
	x._link(context, cif, name, aid, criteria)
	x._balance(context, name, aid, row, criteria)


def _record_category_check(settings, criteria: str, found: int):
	"""Remember that T24 was asked for the accounts of this category (so 'no accounts' can be told apart from 'not checked')."""
	m = re.fullmatch(r"CATEGORY:EQ=(\w+)", criteria.strip())
	if not m:
		return
	name = frappe.db.get_value("T24 Category", {"connection": settings.name, "category_code": m.group(1)})
	if name:
		frappe.db.set_value("T24 Category", name, {"accounts_checked_on": now_datetime(), "accounts_found": found}, update_modified=False)


def upsert(settings, entity: str, data: dict) -> str:
	doctype, code_field, _extra = ENTITIES[entity]
	rid = data.get("t24_record_id")
	if not rid:
		raise ValueError("record has no T24 id")
	company = data.get("t24_company") or settings.company_id
	data["t24_company"] = company
	data.setdefault(code_field, rid)
	if entity == "Account" and data.get("category_code"):
		data["t24_category"] = frappe.db.get_value(
			"T24 Category", {"t24_key": make_key(settings.name, company, data["category_code"])}) or ""
	if entity == "Account" and data.get("customer_cif"):
		data["customer"] = frappe.db.get_value(
			"T24 Customer", {"t24_key": make_key(settings.name, company, data["customer_cif"])}) or ""
	if entity in CUSTOMER_FAMILY:
		data["sync_status"] = "Synchronized"
	key = make_key(settings.name, company, rid)
	now = now_datetime()
	name = frappe.db.get_value(doctype, {"t24_key": key})
	if name:
		doc = frappe.get_doc(doctype, name)
		changed = [k for k, v in data.items() if (doc.get(k) or "") != v]
		doc.flags.in_t24_sync = True
		if changed:
			doc.update(data)
			doc.last_synchronization = now
			doc.save(ignore_permissions=True)  # only T24-owned fields; ERPNext/CRM link fields are never in `data`
			return "updated"
		frappe.db.set_value(doctype, name, "last_synchronization", now, update_modified=False)
		return "unchanged_touch"
	doc = frappe.get_doc({"doctype": doctype, "t24_key": key, "connection": settings.name,
		"last_synchronization": now, **data})
	doc.flags.in_t24_sync = True
	doc.insert(ignore_permissions=True)
	return "created"


def sync_many(connection: str, entities: list[str]) -> list[str]:
	return [sync_entity(connection, e) for e in entities]
