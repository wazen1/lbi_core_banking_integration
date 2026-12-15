"""Optional Helpdesk adapter. Bank CRM remains the source of customer identity."""
import hashlib
import json

import frappe
from frappe.utils import cint, escape_html

from lbi_core_banking_integration.bank_crm_setup import COMPLAINT, CUSTOMER, MANAGER

PROFILE = "custom_bank_crm_customer"
LEGACY = "custom_bank_crm_complaint"


def available():
	return "helpdesk" in frappe.get_installed_apps() and frappe.db.exists("Custom Field", f"HD Customer-{PROFILE}")


def install():
	if "helpdesk" not in frappe.get_installed_apps():
		return
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
	def field(name, label, kind="Data", **kw):
		return dict(fieldname=name, label=label, fieldtype=kind, read_only=1, **kw)
	create_custom_fields({
		"HD Customer": [
			field(PROFILE, "ملف العميل المصرفي", "Link", options=CUSTOMER, unique=1, insert_after="customer_name"),
			field("custom_t24_customer", "مرجع T24", insert_after=PROFILE),
			field("custom_bank_cif", "رقم العميل المصرفي CIF", insert_after="custom_t24_customer"),
			field("custom_bank_branch", "الفرع", insert_after="custom_bank_cif"),
			field("custom_bank_phone", "هاتف العميل", insert_after="custom_bank_branch"),
			field("custom_bank_disabled", "إيقاف الطلبات الجديدة", "Check", insert_after="custom_bank_phone"),
		],
		"HD Ticket": [
			field(PROFILE, "ملف العميل المصرفي", "Link", options=CUSTOMER, permlevel=8, insert_after="customer"),
			field("custom_bank_cif", "رقم العميل المصرفي CIF", permlevel=8, insert_after=PROFILE),
			field("custom_bank_branch", "الفرع", permlevel=8, insert_after="custom_bank_cif"),
			field(LEGACY, "الشكوى الأصلية", "Link", options=COMPLAINT, unique=1, permlevel=8, insert_after="custom_bank_branch"),
		],
	}, update=True)
	# Agent-only fields also use Helpdesk's reserved internal permission level.
	template = frappe.get_doc("HD Ticket Template", "Default")
	existing = {r.fieldname for r in template.fields}
	changed = False
	for name in (PROFILE, "custom_bank_cif", "custom_bank_branch", LEGACY):
		if name not in existing:
			template.append("fields", dict(fieldname=name, visible_to="Agents", editable_after_creation=0))
			changed = True
	if changed:
		template.save(ignore_permissions=True)


def customer_values(profile):
	return {
		"customer_name": f"{(profile.customer_name or profile.cif or profile.name)[:110]} [{profile.name}]",
		"customer_type": "Individual" if str(profile.customer_type or "").lower() in ("individual", "person", "private") else "Company",
		PROFILE: profile.name,
		"custom_t24_customer": profile.t24_customer,
		"custom_bank_cif": profile.cif,
		"custom_bank_branch": profile.branch,
		"custom_bank_phone": profile.mobile_number or profile.phone_number,
		"custom_bank_disabled": cint(profile.disabled),
	}


def sync_profile(doc, method=None):
	"""Trusted document hook: project only customer-service fields, never portal memberships."""
	if not available():
		return
	name = frappe.db.get_value("HD Customer", {PROFILE: doc.name})
	target = frappe.get_doc("HD Customer", name) if name else frappe.new_doc("HD Customer")
	values = customer_values(doc)
	if name and all(target.get(k) == v for k, v in values.items()):
		return name
	target.update(values)
	target.flags.bank_crm_sync = True
	target.save(ignore_permissions=True)
	return target.name


def validate_hd_customer(doc, method=None):
	previous = doc.get_doc_before_save()
	if previous and previous.get(PROFILE) != doc.get(PROFILE):
		frappe.throw("لا يمكن تغيير ربط العميل المصرفي بعد إنشائه.")
	if not doc.get(PROFILE):
		return
	if not previous and not doc.flags.bank_crm_sync:
		frappe.throw("أنشئ عميل المصرف من ملف خدمة العملاء أو استيراد T24.")
	profile = frappe.get_doc(CUSTOMER, doc.get(PROFILE))
	doc.update(customer_values(profile))


def validate_ticket(doc, method=None):
	if not available():
		return
	profile_name = frappe.db.get_value("HD Customer", doc.customer, PROFILE) if doc.customer else None
	previous = doc.get_doc_before_save()
	if previous and previous.get(PROFILE) and previous.get(PROFILE) != profile_name:
		frappe.throw("لا يمكن نقل تذكرة مصرفية مسجلة إلى عميل آخر.")
	if doc.get(LEGACY):
		if not previous and not doc.flags.bank_crm_transfer:
			frappe.throw("استخدم إجراء فتح الشكوى الأصلية في Helpdesk.")
		if previous and previous.get(LEGACY) != doc.get(LEGACY):
			frappe.throw("لا يمكن تغيير مرجع الشكوى الأصلية.")
	if previous and previous.get(LEGACY) and not doc.get(LEGACY):
		frappe.throw("لا يمكن إزالة مرجع الشكوى الأصلية.")
	if not profile_name:
		doc.update({PROFILE: None, "custom_bank_cif": None, "custom_bank_branch": None})
		return
	profile = frappe.get_doc(CUSTOMER, profile_name)
	if doc.is_new() and cint(profile.disabled):
		frappe.throw("ملف العميل موقوف عن استقبال شكاوى جديدة.")
	# Never trust client-supplied CIFs or service profile references.
	doc.update({PROFILE: profile.name, "custom_bank_cif": profile.cif, "custom_bank_branch": profile.branch})


@frappe.whitelist(methods=["POST"])
def customer_link(customer: str):
	profile = frappe.get_doc(CUSTOMER, customer)
	profile.check_permission("read")
	if not available() or not frappe.has_permission("HD Customer", "read"):
		return None
	rows = frappe.get_list("HD Customer", filters={PROFILE: profile.name}, pluck="name", limit_page_length=1)
	return rows[0] if rows else None


@frappe.whitelist(methods=["POST"])
def open_complaint(complaint: str):
	"""Create an independent linked Helpdesk ticket, retaining the complete original."""
	if not available():
		frappe.throw("Helpdesk غير مثبت أو لم يكتمل إعداد الربط.")
	from helpdesk.utils import is_agent
	if not is_agent():
		frappe.throw("يتطلب هذا الإجراء صلاحية موظف Helpdesk.", frappe.PermissionError)
	source = frappe.get_doc(COMPLAINT, complaint)
	source.check_permission("read")
	profile = frappe.get_doc(CUSTOMER, source.customer)
	profile.check_permission("read")
	existing = frappe.db.get_value("HD Ticket", {LEGACY: source.name})
	if existing:
		frappe.get_doc("HD Ticket", existing).check_permission("read")
		return existing
	if source.status in ("تم الحل", "مغلقة"):
		frappe.throw("الشكوى الأصلية منتهية. أعد فتحها أولًا إذا أردت مواصلة معالجتها في Helpdesk.")
	frappe.has_permission("HD Ticket", "create", throw=True)
	hd_customer = frappe.db.get_value("HD Customer", {PROFILE: profile.name})
	if not hd_customer:
		frappe.throw("احفظ ملف العميل أولًا لتحديث الربط مع Helpdesk.")
	frappe.get_doc("HD Customer", hd_customer).check_permission("read")
	ticket = frappe.get_doc(dict(doctype="HD Ticket", subject=source.subject, customer=hd_customer,
		description="<p>" + escape_html(source.description).replace("\n", "<br>") + "</p>",
		priority={"منخفضة": "Low", "عادية": "Medium", "عالية": "High", "عاجلة": "Urgent"}.get(source.priority, "Medium"),
		**{LEGACY: source.name}))
	ticket.flags.bank_crm_transfer = True
	# This is internal handoff, not a new message from or to the customer.
	previous_sync = frappe.flags.initial_sync
	frappe.flags.initial_sync = True
	try:
		ticket.insert()
	finally:
		frappe.flags.initial_sync = previous_sync
	return ticket.name


def existing_records_digest():
	"""Administrative audit: aggregate fingerprints, without returning customer data."""
	frappe.only_for("System Manager")
	result = {}
	for dt in (CUSTOMER, COMPLAINT):
		rows = frappe.get_all(dt, fields=["*"], order_by="name", limit_page_length=0)
		payload = json.dumps(rows, sort_keys=True, default=str, ensure_ascii=False)
		result[dt] = dict(count=len(rows), sha256=hashlib.sha256(payload.encode()).hexdigest())
	return result


def backfill_customers():
	"""Deployment job; only reads legacy records, safely repeatable after installation."""
	frappe.only_for("System Manager")
	if not available():
		frappe.throw("Helpdesk bridge is not installed")
	before = existing_records_digest()
	count = 0
	for name in frappe.get_all(CUSTOMER, pluck="name", limit_page_length=0):
		sync_profile(frappe.get_doc(CUSTOMER, name))
		count += 1
	after = existing_records_digest()
	if before != after:
		frappe.throw("Original service records changed during customer linkage; transaction aborted")
	return dict(linked_customers=count, original_records_unchanged=True, records=after)


def verify_linkage():
	"""Read-only deployment check using real linked customers and unsaved ticket objects."""
	frappe.only_for("System Manager")
	checks = 0
	for name in frappe.get_all(CUSTOMER, pluck="name", limit_page_length=0):
		profile = frappe.get_doc(CUSTOMER, name)
		linked = frappe.get_all("HD Customer", filters={PROFILE: name}, pluck="name", limit_page_length=2)
		if len(linked) != 1:
			frappe.throw("Expected exactly one Helpdesk customer per bank service profile")
		hd_customer = frappe.get_doc("HD Customer", linked[0])
		if any(hd_customer.get(k) != v for k, v in customer_values(profile).items()):
			frappe.throw("Customer projection mismatch")
		if not cint(profile.disabled):
			ticket = frappe.new_doc("HD Ticket")
			ticket.customer = hd_customer.name
			ticket.run_method("validate")
			if ticket.get(PROFILE) != name or ticket.custom_bank_cif != profile.cif:
				frappe.throw("Ticket hook did not resolve the bank customer")
		checks += 1
	return dict(linked_customers_checked=checks, ticket_validation="passed", original_records=existing_records_digest())
