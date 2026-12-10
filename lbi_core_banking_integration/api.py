"""Whitelisted endpoints used by the desk UI. All restricted to integration managers."""
import re

import frappe
from frappe import _
from frappe.utils import now_datetime

from lbi_core_banking_integration.t24 import parsers, sync
from lbi_core_banking_integration.t24.client import T24Error
from lbi_core_banking_integration.connectors import create_client
from lbi_core_banking_integration.t24.utils import redact

ROLES = ("System Manager", "T24 Integration Manager")


def _guard():
	frappe.only_for(ROLES)


def _record(name, ok, message, auth=False):
	vals = {"last_status_message": redact(message)}
	if ok:
		vals.update(connection_status="Connected", last_successful_connection=now_datetime())
	else:
		vals["connection_status"] = "Failed"
	frappe.db.set_value("T24 Connection Settings", name, vals)
	frappe.db.commit()


@frappe.whitelist()
def test_connection(connection: str):
	"""Network-level check: TCP reachability + HTTP response from the configured server."""
	_guard()
	c = create_client(frappe.get_doc("T24 Connection Settings", connection))
	steps = []
	try:
		c.tcp_check()
		steps.append(_("TCP connection OK"))
		code = c.http_probe()
		steps.append(_("HTTP GET / returned status {0}").format(code))
		msg = "; ".join(steps)
		_record(connection, True, msg)
		return {"ok": True, "message": msg}
	except T24Error as e:
		msg = "; ".join(steps + [str(e)])
		_record(connection, False, msg)
		return {"ok": False, "message": msg}


@frappe.whitelist()
def test_authentication(connection: str):
	"""Authenticated read-only call: REST GET, or OFS ENQUIRY.SELECT over SOAP with a configured enquiry."""
	_guard()
	s = frappe.get_doc("T24 Connection Settings", connection)
	c = create_client(s)
	src = next((r for r in s.sync_sources if r.enabled and (r.enquiry_name or r.rest_path)), None)
	try:
		if not src:
			raise T24Error(_("Configure at least one Sync Source (read-only enquiry) to test authentication."))
		if s.get("connector_type") == "Mock":
			raise T24Error(_("Offline mock connector has no bank authentication. Use Preview Source."))
		rows = c.fetch_rows(src)
		msg = _("Authenticated; read-only call for {0} returned {1} row(s).").format(src.entity, len(rows))
		_record(connection, True, msg)
		return {"ok": True, "message": msg}
	except T24Error as e:
		_record(connection, False, str(e))
		return {"ok": False, "message": str(e)}


@frappe.whitelist()
def check_services(connection: str):
	"""Discover what the server actually exposes (WSDL operations, Axis2 service list, REST probe)."""
	_guard()
	s = frappe.get_doc("T24 Connection Settings", connection)
	c = create_client(s)
	lines, ok = [], False
	try:
		c.tcp_check()
	except T24Error as e:
		_record(connection, False, str(e))
		return {"ok": False, "message": str(e), "services": ""}
	if s.soap_service_path or s.wsdl_url:
		try:
			info = c.parse_wsdl(c.fetch_wsdl())
			ok = True
			lines.append("SOAP WSDL: " + ", ".join(info["operations"]))
			po = info["processOFS"]
			lines.append(f"processOFS: {po}" if po else "processOFS: NOT exposed")
		except (T24Error, Exception) as e:
			lines.append("SOAP WSDL: unavailable - " + redact(e))
	if s.rest_service_path:
		try:
			code = c.http_probe(s.rest_service_path)
			ok = ok or code < 500
			lines.append(f"REST {s.rest_service_path}: HTTP {code}")
		except T24Error as e:
			lines.append("REST: " + str(e))
	if not lines:
		lines.append("No SOAP/WSDL or REST path configured.")
	text = "\n".join(lines)
	frappe.db.set_value("T24 Connection Settings", connection, "available_services", text)
	frappe.db.commit()
	return {"ok": ok, "message": text, "services": text}


@frappe.whitelist()
def preview_source(connection: str, entity: str):
	"""Return the first parsed rows for an entity so the column mapping can be verified."""
	_guard()
	s = frappe.get_doc("T24 Connection Settings", connection)
	src = next((r for r in s.sync_sources if r.entity == entity), None)
	if not src:
		frappe.throw(_("No sync source for {0}").format(entity))
	try:
		rows = create_client(s).fetch_rows(src)[:3]
	except T24Error as e:
		return {"ok": False, "message": str(e)}
	cols = sorted({str(k) for r in rows for k in r if k != "__raw_keys"}, key=str)
	return {"ok": True, "message": _("{0} sample row(s). Columns: {1}").format(len(rows), ", ".join(cols))}


@frappe.whitelist()
def run_sync(connection: str, entity: str):
	"""entity: one of sync.ENTITIES, 'Categories', 'Accounts', 'Financial Reports', or 'All'."""
	_guard()
	groups = {
		"Categories": ["Category"],
		"Accounts": ["Account"],
		"Financial Reports": ["Financial Report", "Report Line", "Report Line Content"],
		"Customers": ["Customer"],
		"All": sync.ACCOUNTING + ["Customer"],
	}
	entities = groups.get(entity) or ([entity] if entity in sync.ENTITIES else None)
	if not entities:
		frappe.throw(_("Unknown entity {0}").format(entity))
	logs = sync.sync_many(connection, entities)
	res = frappe.get_all("T24 Sync Log", filters={"name": ["in", logs]},
		fields=["name", "sync_type", "status", "retrieved_records", "created_records", "updated_records", "failed_records", "error_message"])
	return res


# ---- customers
@frappe.whitelist()
def link_customer(t24_customer: str, erpnext_customer: str):
	frappe.has_permission("T24 Customer", "write", throw=True)
	if not frappe.db.exists("Customer", erpnext_customer):
		frappe.throw(_("Customer {0} not found").format(erpnext_customer))
	other = frappe.db.get_value("T24 Customer", {"linked_erpnext_customer": erpnext_customer, "name": ["!=", t24_customer]})
	if other:
		frappe.throw(_("ERPNext Customer {0} is already linked to {1}").format(erpnext_customer, other))
	doc = frappe.get_doc("T24 Customer", t24_customer)
	doc.linked_erpnext_customer = erpnext_customer
	doc.save()
	return doc.name


@frappe.whitelist()
def link_crm(t24_customer: str, crm_type: str, crm_record: str):
	frappe.has_permission("T24 Customer", "write", throw=True)
	if crm_type not in ("Lead", "Prospect", "Opportunity") or not frappe.db.exists(crm_type, crm_record):
		frappe.throw(_("CRM record not found"))
	doc = frappe.get_doc("T24 Customer", t24_customer)
	doc.crm_record_type, doc.linked_crm_record = crm_type, crm_record
	doc.save()
	return doc.name


# ---- dashboard indicators (Custom number cards)
@frappe.whitelist()
def connection_status_card():
	"""Number of enabled profiles whose last test succeeded (number cards need a numeric value)."""
	ok = frappe.db.count("T24 Connection Settings", {"enabled": 1, "connection_status": "Connected"})
	return {"value": ok, "fieldtype": "Int", "route": ["List", "T24 Connection Settings"]}


@frappe.whitelist()
def last_sync_card():
	"""Hours since the last successful or partial synchronization (empty value = never)."""
	t = frappe.db.get_value("T24 Sync Log", {"status": ["in", ["Success", "Partial"]]}, "end_time", order_by="end_time desc")
	if not t:
		return {"value": None, "fieldtype": "Int", "route": ["List", "T24 Sync Log"]}
	hours = int((frappe.utils.now_datetime() - frappe.utils.get_datetime(t)).total_seconds() // 3600)
	return {"value": hours, "fieldtype": "Int", "route": ["List", "T24 Sync Log"]}
