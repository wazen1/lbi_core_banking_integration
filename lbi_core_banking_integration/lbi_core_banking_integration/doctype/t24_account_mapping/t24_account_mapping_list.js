frappe.listview_settings["T24 Account Mapping"] = {
	add_fields: ["mapping_status", "t24_account"],
	get_indicator(doc) {
		return [__(doc.mapping_status), { Validated: "green", Invalid: "red", Draft: "orange" }[doc.mapping_status], "mapping_status,=," + doc.mapping_status];
	},
	formatters: { erpnext_account: (v, df, doc) => `${v} → ${doc.t24_account || ""}` },
};
