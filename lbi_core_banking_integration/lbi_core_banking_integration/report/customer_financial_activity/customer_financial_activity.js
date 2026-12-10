frappe.query_reports["Customer Financial Activity"] = {
    filters: [
        {fieldname: "view", label: __("طريقة العرض"), fieldtype: "Select", options: [
            {value: "Accounts", label: __("ملخص العملاء والحسابات")},
            {value: "Movements", label: __("الحركات والتدفقات")},
            {value: "Cards", label: __("البطاقات")}
        ], default: "Accounts", reqd: 1},
        {fieldname: "connection", label: __("ملف الاتصال"), fieldtype: "Link", options: "T24 Connection Settings"},
        {fieldname: "t24_company", label: __("رمز الشركة المصرفية"), fieldtype: "Data"},
        {fieldname: "customer", label: __("العميل أو الشركة"), fieldtype: "Link", options: "T24 Customer"},
        {fieldname: "customer_type", label: __("نوع العميل كما ورد من المصدر"), fieldtype: "Data"},
        {fieldname: "account", label: __("الحساب"), fieldtype: "Link", options: "T24 Account"},
        {fieldname: "currency", label: __("عملة الحساب"), fieldtype: "Link", options: "Currency"},
        {fieldname: "from_date", label: __("الحركات من تاريخ"), fieldtype: "Date"},
        {fieldname: "to_date", label: __("الحركات إلى تاريخ"), fieldtype: "Date"}
    ]
};
