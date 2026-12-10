"""Customer-level sync actions, CRM actions and the Customer 360 payload. Read-only towards T24."""
import frappe
from frappe import _
from frappe.utils import now_datetime

from lbi_core_banking_integration.t24 import parsers, sync
from lbi_core_banking_integration.t24.client import T24Error
from lbi_core_banking_integration.connectors import create_client
from lbi_core_banking_integration.t24.utils import redact

MANAGER_ROLES = ("System Manager", "T24 Integration Manager")
ACCOUNT_VIEW_ROLES = MANAGER_ROLES + ("Accounts Manager",)


def _sync_guard():
	frappe.only_for(MANAGER_ROLES)


def _cif(cif: str) -> str:
	cif = (cif or "").strip()
	if not sync.CIF_RE.fullmatch(cif):
		frappe.throw(_("Invalid customer ID."))
	return cif


def _connection(connection=None) -> str:
	if connection:
		return connection
	names = frappe.get_all("T24 Connection Settings", filters={"enabled": 1}, pluck="name")
	if len(names) != 1:
		frappe.throw(_("Select a connection profile."))
	return names[0]


def _result(log_name):
	return frappe.db.get_value("T24 Sync Log", log_name,
		["name", "sync_type", "status", "retrieved_records", "created_records", "updated_records", "failed_records", "error_message"], as_dict=True)


# ---------- synchronization interface ----------
@frappe.whitelist()
def preview_customer(cif: str, connection: str | None = None):
	"""Fetch and map one customer without saving anything."""
	_sync_guard()
	s = frappe.get_doc("T24 Connection Settings", _connection(connection))
	src = next((r for r in s.sync_sources if r.entity == "Customer"), None)
	if not src:
		frappe.throw(_("No Customer sync source configured."))
	src = frappe._dict(src.as_dict())
	src.selection_criteria = f"@ID:EQ={_cif(cif)}"
	try:
		rows = create_client(s).fetch_rows(src)
	except T24Error as e:
		return {"ok": False, "message": str(e)}
	if not rows:
		return {"ok": True, "found": False, "message": _("No customer found for this ID.")}
	colmap = frappe.parse_json(src.column_map) if src.column_map else {}
	data = parsers.map_row(rows[0], sync._fields("Customer", s), colmap)
	return {"ok": True, "found": True, "data": data}


ORDER = ["Customer", "Customer Details", "Customer Basic Details", "Customer Address and Contact"]


def _criteria(src, cif):
	c = (src.selection_criteria or "").strip()
	if "{cif}" in c:
		return c.replace("{cif}", cif)
	if src.entity == "Customer":
		return f"@ID:EQ={cif}"  # a per-CIF refresh never uses a fixed criterion
	return None  # supplementary sources must carry an explicit {cif} template


def _aggregate(results):
	ok = [r for r in results if r and r.status == "Success"]
	if len(ok) == len(results):
		status = "Success"
	elif ok or any(r and r.status == "Partial" for r in results):
		status = "Partial"
	else:
		status = "Failed"
	tot = lambda k: sum((r or {}).get(k) or 0 for r in results)
	errs = [f"{r.sync_type}: {r.error_message}" for r in results if r and r.error_message and r.status != "Success"]
	return {"status": status, "steps": [{"step": r.sync_type, "status": r.status} for r in results if r],
		"retrieved_records": tot("retrieved_records"), "created_records": tot("created_records"),
		"updated_records": tot("updated_records"), "failed_records": tot("failed_records"),
		"error_message": "\n".join(errs) or None}


@frappe.whitelist()
def sync_customer(cif: str, connection: str | None = None, include_accounts: int = 1):
	"""Unified refresh: run every enabled customer enquiry for one CIF (+ its accounts).

	A failing supplementary enquiry never discards what the others synchronized; the result is
	reported as Partial."""
	_sync_guard()
	conn = _connection(connection)
	cif = _cif(cif)
	s = frappe.get_doc("T24 Connection Settings", conn)
	results = []
	for ent in ORDER:
		src = next((r for r in s.sync_sources if r.entity == ent and r.enabled), None)
		if not src:
			continue
		crit = _criteria(src, cif)
		if not crit:
			results.append(frappe._dict(sync_type=ent, status="Failed", error_message=_("Source has no {cif} selection template.")))
			continue
		results.append(_result(sync.sync_entity(conn, ent, criteria=crit, extra={"customer_cif": cif}, reference=cif)))
	if int(include_accounts) and any(r.status == "Success" for r in results):
		if any(r.entity == "Account" and r.enabled for r in s.sync_sources):
			results.append(_result(sync.sync_entity(conn, "Account", criteria=f"CUSTOMER:EQ={cif}", extra={"customer_cif": cif}, limit=50, reference=cif)))
	if not results:
		frappe.throw(_("No enabled customer sync source is configured."))
	return _aggregate(results)


@frappe.whitelist()
def sync_customer_accounts(cif: str, connection: str | None = None):
	"""Retrieve one customer's accounts; verified T24 responses also store links and balance observations."""
	_sync_guard()
	conn = _connection(connection)
	cif = _cif(cif)
	company = frappe.db.get_value("T24 Connection Settings", conn, "company_id")
	cust = frappe.db.get_value("T24 Customer", {"t24_key": sync.make_key(conn, company, cif)})
	return _result(sync.sync_entity(conn, "Account", criteria=f"CUSTOMER:EQ={cif}", extra={"customer_cif": cif}, limit=50, reference=cif))


@frappe.whitelist()
def sync_selected_customers(cifs, connection: str | None = None):
	_sync_guard()
	cifs = frappe.parse_json(cifs) if isinstance(cifs, str) else cifs
	if not cifs or len(cifs) > 20:
		frappe.throw(_("Select between 1 and 20 customers."))
	return [sync_customer(c, connection) for c in cifs]


@frappe.whitelist()
def bulk_customer_sync(connection: str | None = None):
	"""Disabled unless explicitly enabled on the profile together with a verified source-side filter."""
	_sync_guard()
	s = frappe.get_doc("T24 Connection Settings", _connection(connection))
	if not s.allow_bulk_customer_sync or not (s.bulk_customer_criteria or "").strip():
		frappe.throw(_("Bulk customer synchronization is disabled. Enable it on the connection profile and set a verified selection criterion."))
	return _result(sync.sync_entity(s.name, "Customer", criteria=s.bulk_customer_criteria.strip(), limit=100))


@frappe.whitelist()
def sync_accounts_by_category(category: str):
	"""Sync accounts for a chosen T24 Category (CATEGORY:EQ=<code>), capped at 50 records."""
	_sync_guard()
	cat = frappe.get_doc("T24 Category", category)
	return _result(sync.sync_entity(cat.connection, "Account", criteria=f"CATEGORY:EQ={_cif(cat.category_code)}", limit=50))


# ---------- ERPNext / CRM actions (explicit user actions only) ----------
def _t24(name):
	frappe.has_permission("T24 Customer", "write", throw=True)
	return frappe.get_doc("T24 Customer", name)


def _display_name(doc):
	return doc.full_name or doc.customer_name


@frappe.whitelist()
def create_erpnext_customer(t24_customer: str, customer_type: str | None = None):
	"""customer_type (Individual / Company) is required unless T24 supplied a verified type."""
	doc = _t24(t24_customer)
	frappe.has_permission("Customer", "create", throw=True)
	if doc.linked_erpnext_customer:
		frappe.throw(_("Already linked to ERPNext Customer {0}.").format(doc.linked_erpnext_customer))
	name = _display_name(doc)
	dup = frappe.db.get_value("Customer", {"t24_cif": doc.customer_id})
	if dup:
		frappe.throw(_("ERPNext Customer {0} already carries this CIF. Link to it instead.").format(dup))
	if frappe.db.exists("Customer", {"customer_name": name}):
		frappe.throw(_("An ERPNext Customer named {0} already exists. Link to it instead.").format(name))
	t24_type = (doc.customer_type or "").strip().lower()
	verified = {"individual": "Individual", "corporate": "Company", "company": "Company"}.get(t24_type)
	ctype = verified or customer_type
	if ctype not in ("Individual", "Company"):
		frappe.throw(_("The T24 customer type is unknown. An authorized user must choose Individual or Company explicitly."))
	c = frappe.get_doc({"doctype": "Customer", "customer_name": name, "customer_type": ctype,
		"customer_group": frappe.db.get_single_value("Selling Settings", "customer_group") or frappe.db.get_value("Customer Group", {"is_group": 0}),
		"territory": frappe.db.get_single_value("Selling Settings", "territory") or frappe.db.get_value("Territory", {"is_group": 0}),
		"t24_cif": doc.customer_id}).insert()
	doc.linked_erpnext_customer = c.name
	doc.save()
	return c.name


@frappe.whitelist()
def link_contact(t24_customer: str, contact: str):
	doc = _t24(t24_customer)
	cur = frappe.db.get_value("Contact", contact, "t24_cif")
	if cur and cur != doc.customer_id:
		frappe.throw(_("Contact is already linked to CIF {0}.").format(cur))
	frappe.db.set_value("Contact", contact, "t24_cif", doc.customer_id)
	return contact


@frappe.whitelist()
def create_contact(t24_customer: str):
	doc = _t24(t24_customer)
	frappe.has_permission("Contact", "create", throw=True)
	if not (doc.email or doc.mobile_number or doc.phone_number):
		frappe.throw(_("T24 returned no email or phone for this customer (or personal-data sync is disabled); a Contact needs at least one."))
	if frappe.db.exists("Contact", {"t24_cif": doc.customer_id}):
		frappe.throw(_("A Contact for this CIF already exists."))
	c = frappe.get_doc({"doctype": "Contact", "first_name": _display_name(doc), "t24_cif": doc.customer_id})
	if doc.email:
		c.append("email_ids", {"email_id": doc.email, "is_primary": 1})
	if doc.mobile_number:
		c.append("phone_nos", {"phone": doc.mobile_number, "is_primary_mobile_no": 1})
	for ph in (doc.phone_number, doc.office_phone_number):
		if ph:
			c.append("phone_nos", {"phone": ph, "is_primary_phone": 0 if c.phone_nos else 1})
	if doc.linked_erpnext_customer:
		c.append("links", {"link_doctype": "Customer", "link_name": doc.linked_erpnext_customer})
	c.insert()
	return c.name


@frappe.whitelist()
def create_address(t24_customer: str):
	doc = _t24(t24_customer)
	frappe.has_permission("Address", "create", throw=True)
	line1 = doc.street or doc.address
	missing = [lbl for lbl, v in ((_("Street / Address"), line1), (_("Town / City"), doc.city), (_("Country"), doc.country)) if not v]
	if missing:
		frappe.throw(_("Not enough valid T24 address data (missing: {0}), or personal-data sync is disabled.").format(", ".join(missing)))
	if not frappe.db.exists("Country", doc.country):
		frappe.throw(_("T24 country {0} does not match an ERPNext Country.").format(doc.country))
	if frappe.db.exists("Address", {"t24_cif": doc.customer_id}):
		frappe.throw(_("An Address for this CIF already exists."))
	a = frappe.get_doc({"doctype": "Address", "address_title": _display_name(doc), "address_line1": line1,
		"address_line2": doc.address if doc.street and doc.address != doc.street else None,
		"city": doc.city, "pincode": doc.post_code, "country": doc.country, "t24_cif": doc.customer_id})
	if doc.linked_erpnext_customer:
		a.append("links", {"link_doctype": "Customer", "link_name": doc.linked_erpnext_customer})
	a.insert()
	return a.name


@frappe.whitelist()
def create_opportunity(t24_customer: str):
	doc = _t24(t24_customer)
	frappe.has_permission("Opportunity", "create", throw=True)
	if doc.linked_erpnext_customer:
		frm, party = "Customer", doc.linked_erpnext_customer
	elif doc.crm_record_type == "Lead" and doc.linked_crm_record:
		frm, party = "Lead", doc.linked_crm_record
	else:
		frappe.throw(_("Link an ERPNext Customer or a Lead first."))
	o = frappe.get_doc({"doctype": "Opportunity", "opportunity_from": frm, "party_name": party, "t24_cif": doc.customer_id}).insert()
	return o.name


@frappe.whitelist()
def create_customer_request(t24_customer: str, subject: str, issue_type: str = "Customer Request", description: str = ""):
	doc = _t24(t24_customer)
	frappe.has_permission("Issue", "create", throw=True)
	if issue_type not in ("Customer Request", "Complaint"):
		frappe.throw(_("Invalid request type."))
	if not frappe.db.exists("Issue Type", issue_type):
		frappe.get_doc({"doctype": "Issue Type", "__newname": issue_type}).insert(ignore_permissions=True)
	i = frappe.get_doc({"doctype": "Issue", "subject": subject, "issue_type": issue_type, "description": description,
		"customer": doc.linked_erpnext_customer, "t24_cif": doc.customer_id}).insert()
	return i.name


# ---------- Customer 360 ----------
def _mask(value: str, full: bool) -> str:
	if full or not value:
		return value
	return "*" * max(len(value) - 4, 0) + value[-4:]


def _rows(doctype, filters=None, or_filters=None, fields=None, limit=20):
	if not frappe.has_permission(doctype, "read"):
		return None
	return frappe.get_all(doctype, filters=filters, or_filters=or_filters, fields=fields or ["name"], limit=limit, order_by="modified desc")


SECTIONS = {
	"overview": ["customer_name", "customer_id", "customer_type", "client_status", "branch", "account_officer"],
	"basic": ["customer_id", "full_name", "short_name", "mnemonic", "customer_type", "client_status", "customer_since", "language"],
	"classification": ["nationality", "residence", "sector", "industry", "target_group", "customer_segment", "relationship_manager"],
	"contact": ["mobile_number", "phone_number", "office_phone_number", "email"],
	"address": ["street", "building_name", "building_number", "flat_number", "address", "city", "post_code", "po_box", "country", "address_type"],
	"electronic": ["internet_banking", "mobile_banking", "secure_message", "preferred_channel", "communication_type", "confidential_indicator"],
}


@frappe.whitelist()
def get_customer_360(t24_customer: str):
	frappe.has_permission("T24 Customer", "read", throw=True)
	d = frappe.get_doc("T24 Customer", t24_customer)
	full = bool(set(frappe.get_roles()) & set(ACCOUNT_VIEW_ROLES))
	meta = d.meta

	def section(fields):
		# every field is listed; missing values are shown by the page as "Not Available"
		return [{"label": _(meta.get_label(f)), "value": d.get(f) or ""} for f in fields]

	accounts = frappe.get_all("T24 Account", filters={"customer": d.name},
		fields=["name", "account_number", "product", "currency", "status", "category_code"], order_by="account_number")
	for i, a in enumerate(accounts):
		a["account_number"] = _mask(a["account_number"], full)
		if not full:  # the document name embeds the account number, so never expose it to unprivileged users
			a["name"] = f"#{i + 1}"
	refs = [("Customer", d.linked_erpnext_customer)] if d.linked_erpnext_customer else []
	if d.crm_record_type and d.linked_crm_record:
		refs.append((d.crm_record_type, d.linked_crm_record))
	cif = d.customer_id
	contacts = _rows("Contact", or_filters=[["t24_cif", "=", cif]] + ([["name", "in", frappe.get_all("Dynamic Link", filters={"link_doctype": "Customer", "link_name": d.linked_erpnext_customer, "parenttype": "Contact"}, pluck="parent") or [""]]] if d.linked_erpnext_customer else []), fields=["name", "first_name", "email_id", "mobile_no"])
	issues = _rows("Issue", or_filters=[["t24_cif", "=", cif]] + ([["customer", "=", d.linked_erpnext_customer]] if d.linked_erpnext_customer else []), fields=["name", "subject", "status", "issue_type"])
	ref_names = [n for _t, n in refs] + [x.name for x in (issues or [])]
	comms = _rows("Communication", filters={"reference_name": ["in", ref_names]} if ref_names else {"name": ""}, fields=["name", "subject", "communication_date", "sent_or_received"])
	todos = _rows("ToDo", filters={"reference_name": ["in", [n for _t, n in refs] + [d.name]]}, fields=["name", "description", "status", "date"])
	notes = frappe.get_all("Comment", filters={"reference_doctype": "T24 Customer", "reference_name": d.name, "comment_type": "Comment"}, fields=["content", "creation", "owner"], limit=20, order_by="creation desc")
	leads = _rows("Lead", filters={"name": d.linked_crm_record} if d.crm_record_type == "Lead" and d.linked_crm_record else {"name": ""}, fields=["name", "lead_name", "status"])
	opp_filters = [["t24_cif", "=", cif]] + [["party_name", "=", n] for t, n in refs if t in ("Customer", "Lead")]
	opps = _rows("Opportunity", or_filters=opp_filters, fields=["name", "party_name", "status", "opportunity_from"])
	history = frappe.get_all("T24 Sync Log", filters={"connection": d.connection, "reference": cif},
		fields=["name", "sync_type", "status", "end_time", "retrieved_records", "created_records", "updated_records", "failed_records"], order_by="creation desc", limit=15) if frappe.has_permission("T24 Sync Log", "read") else None
	return {
		"name": d.name,
		**{k: section(v) for k, v in SECTIONS.items()},
		"accounts": accounts, "accounts_masked": not full,
		"crm": {"leads": leads, "opportunities": opps, "contacts": contacts, "communications": comms,
			"requests": [i for i in (issues or []) if i.issue_type == "Customer Request"],
			"complaints": [i for i in (issues or []) if i.issue_type == "Complaint"], "followups": todos, "notes": notes},
		"history": history,
		"links": {"erpnext_customer": d.linked_erpnext_customer, "crm_type": d.crm_record_type, "crm_record": d.linked_crm_record},
		"sync": {"last": d.last_synchronization, "status": d.sync_status, "connection": d.connection, "cif": d.customer_id},
	}


@frappe.whitelist()
def find_new_customers(after_id: str, connection: str | None = None, limit: int = 100):
	"""Manual discovery of customers not yet synchronized: `%CUSTOMER` with `@ID:GT=<after_id>`.

	Nothing is saved. Only the ID, short name and mnemonic are returned so a user can choose which
	customers to synchronize (one by one, with the unified refresh)."""
	_sync_guard()
	after_id = (after_id or "").strip()
	if not after_id.isdigit():
		frappe.throw(_("Enter the customer ID after which to search (digits only)."))
	conn = _connection(connection)
	s = frappe.get_doc("T24 Connection Settings", conn)
	src = next((r for r in s.sync_sources if r.entity == "Customer"), None)
	if not src:
		frappe.throw(_("No Customer sync source configured."))
	src = frappe._dict(src.as_dict())
	src.selection_criteria = f"@ID:GT={after_id}"
	try:
		rows = create_client(s).fetch_rows(src)
	except T24Error as e:
		frappe.throw(str(e))
	company = s.company_id
	known = set(frappe.get_all("T24 Customer", filters={"connection": conn}, pluck="t24_key"))
	new = []
	for r in rows:
		cif = (r.get("id") or "").strip()
		if cif and sync.make_key(conn, company, cif) not in known:
			new.append({"cif": cif, "name": r.get("short_name") or "", "mnemonic": r.get("mnemonic") or ""})
	new.sort(key=lambda x: int(x["cif"]) if x["cif"].isdigit() else 0)
	limit = min(int(limit), 200)
	return {"found": len(rows), "new": len(new), "items": new[:limit], "truncated": len(new) > limit, "connection": conn}
