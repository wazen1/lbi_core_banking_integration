(() => {
	const api = "lbi_core_banking_integration.bank_crm.";
	const manager = () => frappe.user.has_role(["System Manager", "Bank CRM Manager"]);
	const helpdeskAgent = () => frappe.boot?.versions?.helpdesk && (frappe.session.user === "Administrator" || frappe.user.has_role(["Agent", "Agent Manager"]));
	frappe.ui.form.on("T24 Customer", {
		refresh(frm) {
			if (frm.is_new() || !manager()) return;
			frm.add_custom_button("ملف خدمة العملاء", async () => {
				const r = await frappe.call({method: api + "import_customer", args: {t24_customer: frm.doc.name}, freeze: true});
				frappe.set_route("Form", "Bank CRM Customer", r.message);
			});
		}
	});
	frappe.ui.form.on("Bank CRM Customer", {
		refresh(frm) {
			frm.set_df_property("t24_customer", "read_only", !frm.is_new() || !manager());
			if (frm.is_new()) {
				frm.set_intro("اختر عميل المنظومة المصرفية بالاسم أو رقم CIF ثم احفظ. تُجلب بيانات العميل تلقائيًا من آخر مزامنة T24.", "blue");
				return;
			}
			frm.add_custom_button("الشكاوى والملاحظات", () => frappe.set_route("List", "Bank CRM Complaint", {customer: frm.doc.name}));
			if (helpdeskAgent()) {
				frm.add_custom_button("العميل في Helpdesk", async () => {
					const r = await frappe.call({method: "lbi_core_banking_integration.helpdesk_bridge.customer_link", args: {customer: frm.doc.name}});
					if (r.message) window.location.assign("/helpdesk/customers/" + encodeURIComponent(r.message));
					else frappe.msgprint("احفظ ملف العميل لتحديث الربط، وتأكد من صلاحية الوصول إلى Helpdesk.");
				});
			}
			if (!frm.doc.disabled) frm.add_custom_button("تسجيل طلب جديد", () => frappe.new_doc("Bank CRM Complaint", {customer: frm.doc.name}));
			frm.add_custom_button("تحديث بيانات العميل", async () => {
				await frappe.call({method: api + "refresh_customer", args: {customer: frm.doc.name}, freeze: true});
				await frm.reload_doc();
			});
			frm.set_intro("البيانات من آخر مزامنة T24. زر التحديث يقرأ النسخة المحلية؛ الملاحظات وسجل التغييرات للاستخدام الداخلي.", "blue");
			frm.set_df_property("disabled", "read_only", !manager());
		}
	});
	frappe.ui.form.on("Bank CRM Complaint", {
		setup(frm) {
			frm.set_query("customer", () => ({filters: {disabled: 0}}));
			frm.set_query("assigned_to", () => ({filters: {enabled: 1, user_type: "System User"}}));
		},
		refresh(frm) {
			if (frm.doc.customer) frm.add_custom_button("ملف العميل", () => frappe.set_route("Form", "Bank CRM Customer", frm.doc.customer));
			if (!frm.is_new() && helpdeskAgent()) frm.add_custom_button("فتح الشكوى في Helpdesk", async () => {
				if (frm.is_dirty()) return frappe.msgprint("احفظ التغييرات أولًا.");
				const r = await frappe.call({method: "lbi_core_banking_integration.helpdesk_bridge.open_complaint", args: {complaint: frm.doc.name}, freeze: true});
				window.location.assign("/helpdesk/tickets/" + encodeURIComponent(r.message));
			});
			if (!frm.is_new()) frm.set_df_property("customer", "read_only", 1);
			if (["تم الحل", "مغلقة"].includes(frm.doc.status)) {
				if (frm.doc.status !== "مغلقة" || manager()) frm.add_custom_button("إعادة فتح الطلب", () => {
					frappe.prompt([{fieldname: "reason", fieldtype: "Small Text", label: "سبب إعادة الفتح", reqd: 1}], async v => {
						await frm.set_value({status: "قيد المعالجة", reopen_reason: v.reason});
						await frm.save();
					}, "إعادة فتح الطلب");
				});
			} else if (frm.doc.due_date && frappe.datetime.now_datetime() > frm.doc.due_date) {
				frm.set_intro("تجاوز الطلب موعد المتابعة المحدد.", "orange");
			}
		}
	});
})();
