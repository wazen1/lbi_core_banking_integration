(() => {
	const api = "lbi_core_banking_integration.bank_crm.";
	frappe.listview_settings["Bank CRM Customer"] = {
		onload(list) {
			if (frappe.user.has_role(["System Manager", "Bank CRM Manager"])) {
				const import_customer = () => frappe.prompt([
					{fieldname: "customer", fieldtype: "Link", options: "T24 Customer", label: "العميل المصرفي", reqd: 1}
				], async v => {
					const r = await frappe.call({method: api + "import_customer", args: {t24_customer: v.customer}, freeze: true});
					frappe.set_route("Form", "Bank CRM Customer", r.message);
				}, "استيراد ملف العميل");
				list.page.add_inner_button("استيراد عميل من T24", import_customer);
				list.page.set_primary_action("استيراد عميل من T24", import_customer);
			}
			list.page.add_inner_button("بحث برقم الهاتف", () => frappe.prompt([
				{fieldname: "phone", fieldtype: "Data", label: "رقم الهاتف", reqd: 1}
			], async v => {
				const r = await frappe.call({method: api + "find_by_phone", args: {phone: v.phone}});
				if (!r.message.length) return frappe.msgprint("لا يوجد ملف خدمة مطابق. يمكن للمسؤول استيراد العميل من T24 أولًا.");
				frappe.set_route("List", "Bank CRM Customer", {name: ["in", r.message.map(x => x.name)]});
				if (r.message.length > 1) frappe.show_alert({message: "الرقم مرتبط بأكثر من ملف؛ تحقق من هوية العميل قبل الاختيار.", indicator: "orange"});
			}, "البحث في ملفات خدمة العملاء"));
		}
	};
	frappe.listview_settings["Bank CRM Complaint"] = {
		add_fields: ["status", "priority", "due_date"],
		get_indicator(doc) {
			const colors = {"جديدة": "blue", "مسندة": "purple", "قيد المعالجة": "orange", "بانتظار العميل": "yellow", "بانتظار القسم المختص": "yellow", "تم الحل": "green", "مغلقة": "gray"};
			return [doc.status, colors[doc.status] || "blue", "status,=," + doc.status];
		},
		onload(list) {
			list.page.add_inner_button("الطلبات المتأخرة", () => {
				list.filter_area.add([["Bank CRM Complaint", "status", "not in", ["تم الحل", "مغلقة"]], ["Bank CRM Complaint", "due_date", "<", frappe.datetime.now_datetime()]]);
			});
			list.page.add_inner_button("طلباتي", () => list.filter_area.add([["Bank CRM Complaint", "assigned_to", "=", frappe.session.user]]));
		}
	};
})();
