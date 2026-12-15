"""Customer service records; banking data is read only and explicitly projected."""
import re

import frappe
from frappe.utils import get_datetime, now_datetime

from lbi_core_banking_integration.bank_crm_setup import AGENT, COMPLAINT, CUSTOMER, MANAGER

ACTIVE = ("جديدة", "مسندة", "قيد المعالجة", "بانتظار العميل", "بانتظار القسم المختص")
TERMINAL = ("تم الحل", "مغلقة")


def normalize_phone(value):
	"""Normalize a single Libyan or international number, never use suffix matching."""
	value = str(value or "").strip()
	if not value or re.search(r"[^\d+\s().-]", value):
		return ""
	digits = "".join(str(int(c)) for c in value if c.isdecimal())
	if digits.startswith("00"):
		digits = digits[2:]
	elif digits.startswith("0"):
		digits = "218" + digits[1:]
	return "+" + digits if 8 <= len(digits) <= 15 else ""


def _manager():
	frappe.only_for(["System Manager", MANAGER])


def _snapshot(source):
	return dict(customer_name=source.full_name or source.customer_name or source.short_name or source.customer_id,
		cif=source.customer_id, branch=source.branch, customer_type=source.customer_type,
		mobile_number=source.mobile_number, phone_number=source.phone_number, email=source.email,
		mobile_normalized=normalize_phone(source.mobile_number), phone_normalized=normalize_phone(source.phone_number),
		last_source_sync=source.last_synchronization, profile_refreshed_on=now_datetime())


def validate_customer(doc, method=None):
	previous = doc.get_doc_before_save()
	if previous and previous.t24_customer != doc.t24_customer:
		frappe.throw("لا يمكن تغيير العميل المصرفي المرتبط بملف خدمة قائم.")
	if not previous:
		_manager()
		source = frappe.get_doc("T24 Customer", doc.t24_customer)
		source.check_permission("read")
	else:
		# Agents edit service notes only; snapshots always come from the existing source.
		source = frappe.get_doc("T24 Customer", previous.t24_customer)
		if previous.disabled != doc.disabled:
			_manager()
	doc.update(_snapshot(source))


@frappe.whitelist(methods=["POST"])
def import_customer(t24_customer: str):
	"""Explicit manager action; no additional source permissions are granted."""
	_manager()
	source = frappe.get_doc("T24 Customer", t24_customer)
	source.check_permission("read")
	name = frappe.db.get_value(CUSTOMER, {"t24_customer": source.name})
	if name:
		doc = frappe.get_doc(CUSTOMER, name)
		doc.check_permission("write")
		doc.save()
	else:
		# Explicitly activate new imports; retain intentional suspension on existing profiles.
		doc = frappe.get_doc(dict(doctype=CUSTOMER, t24_customer=source.name, disabled=0)).insert()
	return doc.name


@frappe.whitelist(methods=["POST"])
def refresh_customer(customer: str):
	doc = frappe.get_doc(CUSTOMER, customer)
	doc.check_permission("write")
	doc.save()
	return doc.name


@frappe.whitelist(methods=["POST"])
def find_by_phone(phone: str):
	frappe.has_permission(CUSTOMER, "read", throw=True)
	phone = normalize_phone(phone)
	if not phone:
		frappe.throw("أدخل رقم هاتف واحدًا صحيحًا مع رمز الدولة أو الصفر المحلي.")
	return frappe.get_list(CUSTOMER, or_filters={"mobile_normalized": phone, "phone_normalized": phone},
		fields=["name", "customer_name", "cif", "branch", "disabled"], limit_page_length=50)


def validate_complaint(doc, method=None):
	profile = frappe.get_doc(CUSTOMER, doc.customer)
	profile.check_permission("read")
	previous = doc.get_doc_before_save()
	if previous and previous.customer != doc.customer:
		frappe.throw("لا يمكن نقل شكوى مسجلة إلى عميل آخر.")
	if not previous and profile.disabled:
		frappe.throw("ملف العميل موقوف عن استقبال شكاوى جديدة.")
	doc.customer_name, doc.cif = profile.customer_name, profile.cif
	doc.subject = (doc.subject or "").strip()
	doc.description = (doc.description or "").strip()
	if not doc.subject or not doc.description:
		frappe.throw("الموضوع وتفاصيل الطلب مطلوبان.")
	if not previous and doc.status != "جديدة":
		frappe.throw("تبدأ الطلبات الجديدة بالحالة جديدة.")
	if doc.status not in ACTIVE + TERMINAL:
		frappe.throw("حالة الطلب غير صحيحة.")
	if doc.status != "جديدة" and not doc.assigned_to:
		frappe.throw("حدد الموظف المسؤول قبل بدء معالجة الطلب.")
	if doc.assigned_to:
		user = frappe.db.get_value("User", doc.assigned_to, ["enabled", "user_type"], as_dict=True)
		if not user or not user.enabled or user.user_type != "System User" or not set(frappe.get_roles(doc.assigned_to)).intersection({"System Manager", AGENT, MANAGER}):
			frappe.throw("يجب أن يكون المسؤول مستخدمًا نشطًا وله صلاحية خدمة العملاء.")
	if doc.status in TERMINAL and not (doc.resolution or "").strip():
		frappe.throw("سجل الحل أو الرد النهائي قبل إنهاء الطلب.")
	if doc.status == "مغلقة" and (not previous or previous.status not in TERMINAL):
		frappe.throw("يجب تسجيل الحل قبل إغلاق الطلب.")
	if previous and previous.status in TERMINAL and doc.status in ACTIVE:
		if doc.status != "قيد المعالجة" or not (doc.reopen_reason or "").strip():
			frappe.throw("لإعادة الفتح اختر قيد المعالجة وسجل سبب إعادة الفتح.")
	if previous and previous.status == "مغلقة" and doc.status != "مغلقة":
		_manager()
	if doc.due_date and not previous and get_datetime(doc.due_date) <= now_datetime():
		frappe.throw("موعد المتابعة للطلب الجديد يجب أن يكون في المستقبل.")
	# Audit timestamps cannot be supplied or overwritten by the client.
	doc.resolved_on = previous.resolved_on if previous else None
	doc.closed_on = previous.closed_on if previous else None
	if doc.status == "تم الحل" and previous and previous.status not in TERMINAL:
		doc.resolved_on = now_datetime()
		doc.reopen_reason = None
	if doc.status == "مغلقة" and previous and previous.status != "مغلقة":
		doc.closed_on = now_datetime()
	if doc.status in ACTIVE:
		doc.resolved_on = doc.closed_on = None
