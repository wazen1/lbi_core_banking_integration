"""Versioned, idempotent Desk schema for the bank customer service module."""
import json

import frappe

CUSTOMER = "Bank CRM Customer"
COMPLAINT = "Bank CRM Complaint"
AGENT = "Bank CRM Agent"
MANAGER = "Bank CRM Manager"
MODULE = "LBI Core Banking Integration"


def field(name, kind, label, **kwargs):
	return dict(fieldname=name, fieldtype=kind, label=label, **kwargs)


def install():
	for role in (AGENT, MANAGER):
		if not frappe.db.exists("Role", role):
			frappe.get_doc(dict(doctype="Role", role_name=role, desk_access=1)).insert(ignore_permissions=True)
	profiles = [
		field("t24_customer", "Link", "عميل المنظومة المصرفية", options="T24 Customer", reqd=1, unique=1,
			set_only_once=1, read_only_depends_on="eval:!doc.__islocal",
			description="اختر العميل من T24 بالاسم أو رقم CIF. تُعبأ بياناته تلقائيًا عند الحفظ."),
		field("customer_name", "Data", "اسم العميل", read_only=1, in_list_view=1),
		field("cif", "Data", "رقم العميل المصرفي CIF", read_only=1, in_list_view=1, search_index=1),
		field("branch", "Data", "الفرع", read_only=1, in_standard_filter=1),
		field("customer_type", "Data", "نوع العميل", read_only=1),
		field("contact_section", "Section Break", "بيانات التواصل من المنظومة المصرفية"),
		field("mobile_number", "Data", "الهاتف المحمول", read_only=1),
		field("phone_number", "Data", "الهاتف", read_only=1),
		field("email", "Data", "البريد الإلكتروني", read_only=1),
		field("mobile_normalized", "Data", "الهاتف المحمول الموحد", read_only=1, hidden=1, search_index=1),
		field("phone_normalized", "Data", "الهاتف الموحد", read_only=1, hidden=1, search_index=1),
		field("last_source_sync", "Datetime", "آخر مزامنة مصرفية", read_only=1),
		field("profile_refreshed_on", "Datetime", "آخر تحديث لملف الخدمة", read_only=1),
		field("service_section", "Section Break", "متابعة خدمة العملاء"),
		field("disabled", "Check", "إيقاف استقبال شكاوى جديدة", default=0),
		field("service_notes", "Small Text", "ملاحظات خدمة العملاء الداخلية"),
	]
	complaints = [
		field("subject", "Data", "الموضوع", reqd=1, in_list_view=1),
		field("customer", "Link", "ملف العميل", options=CUSTOMER, reqd=1, in_list_view=1, in_standard_filter=1),
		field("customer_name", "Data", "اسم العميل", read_only=1),
		field("cif", "Data", "رقم العميل المصرفي CIF", read_only=1, search_index=1),
		field("request_type", "Select", "نوع الطلب", options="شكوى\nملاحظة\nاستفسار", default="شكوى", reqd=1, in_standard_filter=1),
		field("channel", "Select", "قناة الاستقبال", options="الفرع\nهاتف\nبريد إلكتروني\nالموقع\nأخرى", default="الفرع", reqd=1,
			description="التسجيل يدوي في هذه المرحلة؛ الربط الآلي بالموقع والهاتف لاحقًا."),
		field("category", "Select", "التصنيف", options="الحسابات\nالبطاقات\nالصراف الآلي\nالتحويلات\nالخدمات الإلكترونية\nخدمة الفرع\nأخرى", default="أخرى", reqd=1, in_standard_filter=1),
		field("description", "Small Text", "تفاصيل الطلب", reqd=1),
		field("handling_section", "Section Break", "المعالجة والمتابعة"),
		field("status", "Select", "الحالة", options="جديدة\nمسندة\nقيد المعالجة\nبانتظار العميل\nبانتظار القسم المختص\nتم الحل\nمغلقة", default="جديدة", reqd=1, in_list_view=1, in_standard_filter=1),
		field("priority", "Select", "الأولوية", options="منخفضة\nعادية\nعالية\nعاجلة", default="عادية", reqd=1, in_list_view=1, in_standard_filter=1),
		field("department", "Link", "القسم المسؤول", options="Department", in_standard_filter=1),
		field("assigned_to", "Link", "الموظف المسؤول", options="User", in_standard_filter=1),
		field("due_date", "Datetime", "موعد المتابعة / الحل المستهدف", reqd=1, in_list_view=1,
			description="يحدده الموظف وفق إجراءات المصرف؛ لا توجد مدة SLA مفترضة."),
		field("internal_notes", "Small Text", "ملاحظات داخلية"),
		field("resolution", "Small Text", "الحل / الرد النهائي"),
		field("reopen_reason", "Small Text", "سبب إعادة الفتح"),
		field("resolved_on", "Datetime", "تاريخ الحل", read_only=1, no_copy=1),
		field("closed_on", "Datetime", "تاريخ الإغلاق", read_only=1, no_copy=1),
	]
	for name, fields, prefix, title, search in (
		(CUSTOMER, profiles, "BCL", "customer_name", "customer_name,cif,mobile_number,phone_number,mobile_normalized,phone_normalized"),
		(COMPLAINT, complaints, "BCS", "subject", "subject,customer_name,cif"),
	):
		permissions = [dict(role=r, read=1, write=1, create=int(name == COMPLAINT or r != AGENT), report=1) for r in ("System Manager", MANAGER, AGENT)]
		values = dict(module=MODULE, custom=1, autoname=f"format:{prefix}-{{#####}}", title_field=title,
			search_fields=search, track_changes=1, allow_rename=0, sort_field="modified", sort_order="DESC",
			fields=fields, permissions=permissions)
		if frappe.db.exists("DocType", name):
			doc = frappe.get_doc("DocType", name)
			doc.update(values)
			doc.save(ignore_permissions=True)
		else:
			frappe.get_doc(dict(doctype="DocType", name=name, **values)).insert(ignore_permissions=True)
	_install_workspace()


def _install_workspace():
	name = "Bank Customer Service"
	if frappe.db.exists("Workspace", name):
		return
	shortcuts = [("ملفات العملاء", CUSTOMER), ("الشكاوى والملاحظات", COMPLAINT)]
	content = [dict(id="bank-crm-heading", type="header", data=dict(text="<b>خدمة عملاء المصرف</b>", col=12))]
	content += [dict(id=f"bank-crm-{i}", type="shortcut", data=dict(shortcut_name=label, col=6)) for i, (label, _) in enumerate(shortcuts)]
	frappe.get_doc(dict(doctype="Workspace", name=name, label=name, title=name, module=MODULE,
		public=1, icon="support", sequence_id=54, content=json.dumps(content),
		roles=[dict(role=r) for r in ("System Manager", MANAGER, AGENT)],
		shortcuts=[dict(label=label, type="DocType", link_to=dt, doc_view="List", color="Blue") for label, dt in shortcuts]
	)).insert(ignore_permissions=True)
