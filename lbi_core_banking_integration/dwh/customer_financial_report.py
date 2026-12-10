"""Read-only customer financial report. Amounts never imply unverified banking semantics."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation

import frappe
from frappe import _
from frappe.utils import getdate

from lbi_core_banking_integration.dwh import classification as cls, reports as r

ROW_LIMIT = 1000
ENTRY_LIMIT = 10000
VIEWS = ("Accounts", "Movements", "Cards")


def number(value):
    try:
        result = Decimal(str(value)) if value not in (None, "") else None
        return result if result is not None and result.is_finite() else None
    except InvalidOperation:
        return None


def flows(entries, currency, convention, classes):
    totals = dict(deposits=Decimal(0), withdrawals=Decimal(0), inflow=Decimal(0), outflow=Decimal(0))
    classified = 0
    for e in entries:
        classification = cls.classify(e.amount_sign, e.transaction_code, convention, classes)
        amount = number(e.amount_fcy if e.amount_fcy not in (None, "") else e.amount_lcy)
        if not currency or e.currency != currency or not classification["classification"] or amount is None:
            continue
        amount = abs(amount)
        classified += 1
        totals["inflow" if classification["direction"] == "Credit" else "outflow"] += amount
        if classification["classification"] == "Deposit":
            totals["deposits"] += amount
        elif classification["classification"] == "Withdrawal":
            totals["withdrawals"] += amount
    totals["net_flow"] = totals["inflow"] - totals["outflow"]
    return {**{k: str(v) if classified else None for k, v in totals.items()},
            "classified": classified, "unclassified": len(entries) - classified}


def load_accounts(f):
    conditions = ["c.t24_company in %(companies)s"]
    params = {"companies": tuple(r.scope(f) or ["__none__"]), "limit": ROW_LIMIT + 1}
    for key, column in (("connection", "c.connection"), ("customer", "c.name"),
                        ("customer_type", "c.customer_type"), ("currency", "a.currency"),
                        ("account", "a.name")):
        if f.get(key):
            conditions.append(f"{column} = %({key})s")
            params[key] = f[key]
    return frappe.db.sql("""
        select distinct c.name customer_ref, c.customer_id, c.customer_name, c.short_name,
            c.full_name, c.customer_type, c.client_status, c.branch, c.connection, c.t24_company,
            a.name account_ref, a.account_number, a.currency, a.product_name, a.product,
            a.status account_status, a.last_synchronization
        from `tabT24 Customer` c
        left join `tabT24 Customer Account Link` l on l.customer=c.name
            and l.connection=c.connection and l.t24_company=c.t24_company
        left join `tabT24 Account` a on a.name=l.account
            and a.connection=c.connection and a.t24_company=c.t24_company
        where """ + " and ".join(conditions) + " order by c.customer_id, a.account_number limit %(limit)s", params, as_dict=True)


def load_details(accounts, f):
    names = tuple({a.account_ref for a in accounts if a.account_ref})
    if not names:
        return {}, [], [], False
    # Select one latest observation per account in SQL, rather than summing historical snapshots.
    balances = frappe.db.sql("""select * from (
        select b.*, row_number() over (partition by b.account order by b.retrieved_on desc, b.creation desc, b.name desc) rn
        from `tabT24 Balance Observation` b join `tabT24 Account` a on a.name=b.account
            and a.connection=b.connection and a.t24_company=b.t24_company
        where b.account in %(names)s) latest where rn=1""", {"names": names}, as_dict=True)
    filters = {"account": ["in", names]}
    if f.get("from_date"):
        filters["value_date"] = ["between", [f.from_date, f.to_date]]
    entries = frappe.get_all("T24 Statement Entry", filters=filters,
        fields=["account", "entry_id", "currency", "value_date", "amount_fcy", "amount_lcy", "amount_sign",
                "transaction_code", "trans_reference", "retrieved_on", "connection", "t24_company"],
        order_by="value_date desc, entry_id", limit_page_length=ENTRY_LIMIT + 1)
    cards = frappe.get_all("T24 Card", filters={"account": ["in", names]},
        fields=["account", "masked_card", "card_type_name", "card_type", "status_code", "status_description",
                "currency", "retrieved_on", "connection", "t24_company"],
        order_by="account, masked_card", limit_page_length=ENTRY_LIMIT + 1)
    truncated = len(entries) > ENTRY_LIMIT or len(cards) > ENTRY_LIMIT
    return {b.account: b for b in balances}, entries[:ENTRY_LIMIT], cards[:ENTRY_LIMIT], truncated


def identity(a):
    return dict(customer=r.mask_customer_id(a.customer_id),
        customer_name=r.mask_name(a.full_name or a.customer_name or a.short_name),
        customer_type=a.customer_type or _("غير متاح"), client_status=a.client_status,
        bank_company=a.t24_company, connection=a.connection, branch=a.branch or _("غير متاح"),
        account=r.mask_account(a.account_number), currency=a.currency)


def columns(view):
    common = [r.col("العميل / CIF", "customer"), r.col("اسم العميل أو الشركة", "customer_name", width=220),
        r.col("نوع العميل كما ورد", "customer_type"), r.col("الشركة المصرفية", "bank_company"),
        r.col("ملف الاتصال", "connection", width=170), r.col("فرع العميل كما ورد", "branch"),
        r.col("الحساب", "account", width=170), r.col("العملة", "currency", width=80)]
    if view == "Movements":
        return common + [r.col("مرجع الحركة", "entry"), r.col("تاريخ القيمة", "value_date", "Date"),
            r.col("المبلغ كما ورد", "amount"), r.col("كود العملية", "transaction_code"),
            r.col("التصنيف المعتمد", "classification", width=180), r.col("سبب عدم التصنيف", "reason", width=220),
            r.col("إيداع مصنف", "deposit"), r.col("سحب مصنف", "withdrawal"),
            r.col("تدفق داخل مصنف", "inflow"), r.col("تدفق خارج مصنف", "outflow"),
            r.col("مرجع العملية", "reference"), r.col("تاريخ الجلب", "retrieved", "Datetime")]
    if view == "Cards":
        return common + [r.col("البطاقة (رقم محجوب)", "card", width=190), r.col("نوع البطاقة", "card_type"),
            r.col("حالة البطاقة كما وردت", "card_status"), r.col("عملة البطاقة", "card_currency"),
            r.col("رصيد الحساب المرتبط — ليس رصيد البطاقة", "balance", width=240),
            r.col("تاريخ جلب رصيد الحساب", "balance_retrieved", "Datetime"),
            r.col("رصيد البطاقة المستقل", "card_balance", width=180),
            r.col("سحوبات البطاقة", "card_withdrawals", width=180), r.col("تاريخ جلب البطاقة", "retrieved", "Datetime")]
    return common + [r.col("المنتج", "product", width=180), r.col("حالة الحساب كما وردت", "account_status"),
        r.col("النشاط المرصود خلال الفترة", "activity", width=210), r.col("آخر رصيد مرصود", "balance"),
        r.col("تاريخ جلب الرصيد", "balance_retrieved", "Datetime"), r.col("تاريخ سريان الرصيد", "effective_date", "Date"),
        r.col("دلالة الرصيد", "balance_status", width=190), r.col("عدد الحركات المخزنة", "movements", "Int"),
        r.col("آخر حركة مخزنة في الفترة", "last_movement", "Date"),
        r.col("إيداع مصنف", "deposits"), r.col("سحب مصنف", "withdrawals"),
        r.col("تدفق داخل مصنف", "inflow"), r.col("تدفق خارج مصنف", "outflow"),
        r.col("صافي التدفق المصنف", "net_flow"), r.col("حركات غير قابلة للتجميع", "unclassified", "Int"),
        r.col("عدد البطاقات المخزنة", "cards", "Int"), r.col("اكتمال البيانات", "coverage", width=220)]


def execute(filters=None):
    r.access()
    f = frappe._dict(r._f(filters))
    view = f.get("view") or "Accounts"
    if view not in VIEWS:
        frappe.throw(_("طريقة عرض غير صالحة"))
    if bool(f.get("from_date")) != bool(f.get("to_date")):
        frappe.throw(_("حدد تاريخ البداية والنهاية معًا، أو اتركهما لعرض كل الحركات المخزنة"))
    if f.get("from_date") and getdate(f.from_date) > getdate(f.to_date):
        frappe.throw(_("تاريخ البداية يجب أن يسبق تاريخ النهاية"))
    accounts = load_accounts(f)
    truncated_accounts = len(accounts) > ROW_LIMIT
    accounts = accounts[:ROW_LIMIT]
    balances, entries, cards, truncated_details = load_details(accounts, f)
    by_entry, by_card = defaultdict(list), defaultdict(list)
    owners = {a.account_ref: a for a in accounts if a.account_ref}
    for records, target in ((entries, by_entry), (cards, by_card)):
        for record in records:
            a = owners.get(record.account)
            if a and (record.connection, record.t24_company) == (a.connection, a.t24_company):
                target[record.account].append(record)
    conventions = {c: cls.active_convention(c) for c in {a.connection for a in accounts}}
    classes = {c: cls.approved_classes(c) for c in conventions}
    rows = []
    for a in accounts:
        b = balances.get(a.account_ref)
        observed = b.value if b and b.currency == a.currency else None
        base = identity(a)
        movements = by_entry[a.account_ref]
        if view == "Accounts":
            totals = flows(movements, a.currency, conventions[a.connection], classes[a.connection])
            if truncated_details:
                totals.update({k: None for k in ("deposits", "withdrawals", "inflow", "outflow", "net_flow")})
            rows.append(dict(base, product=a.product_name or a.product, account_status=a.account_status or _("غير متاح"),
                activity=_("توجد حركات مخزنة") if movements else _("لا توجد حركات مخزنة — النشاط غير محسوم"),
                balance=observed, balance_retrieved=b.retrieved_on if b else None, effective_date=b.effective_date if b else None,
                balance_status=_("معتمد الدلالة") if b and b.meaning_verified else _("دلالة الرصيد غير معتمدة"),
                movements=len(movements), last_movement=max((e.value_date for e in movements if e.value_date), default=None),
                cards=len(by_card[a.account_ref]), coverage=_("بيانات مبتورة؛ ضيّق الفلاتر") if truncated_details else
                    (_("بيانات مخزنة فقط؛ ليست كشفًا مصرفيًا كاملًا") if a.account_ref else _("لا حسابات مرتبطة؛ لا يثبت عدم وجودها")), **totals))
        elif view == "Movements":
            for e in movements:
                classification = cls.classify(e.amount_sign, e.transaction_code, conventions[a.connection], classes[a.connection])
                raw = e.amount_fcy if e.amount_fcy not in (None, "") else e.amount_lcy
                amount = number(raw)
                usable = classification["classification"] and amount is not None and bool(e.currency)
                amount = str(abs(amount)) if usable else None
                rows.append(dict(base, currency=e.currency, entry=r.mask_account(e.entry_id), value_date=e.value_date,
                    amount=raw, transaction_code=e.transaction_code, classification=_(classification["classification"] or "غير مصنف"),
                    reason=classification["reason"], deposit=amount if classification["classification"] == "Deposit" else None,
                    withdrawal=amount if classification["classification"] == "Withdrawal" else None,
                    inflow=amount if classification["direction"] == "Credit" else None,
                    outflow=amount if classification["direction"] == "Debit" else None,
                    reference=e.trans_reference if r.full_access() else _("Restricted"), retrieved=e.retrieved_on))
        else:
            for card in by_card[a.account_ref]:
                rows.append(dict(base, card=card.masked_card, card_type=card.card_type_name or card.card_type,
                    card_status=card.status_description or card.status_code, card_currency=card.currency,
                    balance=observed, balance_retrieved=b.retrieved_on if b else None,
                    card_balance=_("غير متاح من المصدر"), card_withdrawals=_("لا يوجد ربط موثق لحركة البطاقة"), retrieved=card.retrieved_on))
    msg = _("التقرير يعرض البيانات المحلية المجلبة فقط. الفترة تخص الحركات؛ الأرصدة هي آخر مشاهدة وليست أرصدة إقفال للفترة. نوع العميل وحالته كما وردا ولا يُستنتجان من الاسم. السحب والإيداع والتدفقات مبنية على التصنيفات المعتمدة فقط، والقيم الفارغة لا تعني صفرًا. لا تُجمع العملات المختلفة، ولا يُعتبر رصيد الحساب رصيدًا مستقلًا للبطاقة.")
    if truncated_accounts or truncated_details or len(rows) > ROW_LIMIT:
        msg += " " + _("تم بلوغ حد العرض؛ ضيّق الفلاتر. لا تمثل النتائج إجمالي المصرف.")
    return columns(view), rows[:ROW_LIMIT], msg, None, [
        {"label": _("صفوف معروضة"), "value": min(len(rows), ROW_LIMIT), "datatype": "Int"},
        {"label": _("عملاء ضمن النطاق المعروض"), "value": len({a.customer_ref for a in accounts}), "datatype": "Int"},
    ]
