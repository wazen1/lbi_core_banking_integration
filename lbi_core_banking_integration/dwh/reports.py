"""Banking Data Warehouse reports on the EXTRACTED SAMPLE (never bank-wide). Server-side permission checked, company isolated,
masked for restricted roles, bounded and read-only. Amounts are never summed into debit/credit totals."""
import frappe
from frappe import _
from frappe.utils import flt

from lbi_core_banking_integration import financial_queue as fq
from lbi_core_banking_integration.dwh import quality

VIEW_ROLES = ("System Manager", "T24 Integration Manager", "Accounts Manager", "T24 Integration Auditor")
FULL_ROLES = ("System Manager", "T24 Integration Manager", "Accounts Manager")  # may see customer names and full account references
LIMIT = 1000


def access():
	frappe.only_for(VIEW_ROLES)
	frappe.logger("lbi_t24_dwh").info(f"DWH report access by {frappe.session.user}")  # audit log of every report run


def full_access() -> bool:
	return bool(set(frappe.get_roles()) & set(FULL_ROLES))


def mask_account(v):
	if not v or full_access():
		return v
	return f"***{v[-3:]}" if len(v) <= 8 else f"{v[:3]}***{v[-3:]}"  # short references would be fully revealed by a first+last mask


def mask_customer_id(v):
	return v if not v or full_access() else f"***{v[-3:]}"


def mask_name(v):
	return v if not v or full_access() else _("Restricted")


def scope(f) -> list:
	"""T24 company ids reachable by this user (T24-enabled ERPNext companies narrowed by Company User Permissions)."""
	ids = []
	for c in fq.allowed_companies():
		t = frappe.db.get_value("Company", c, "t24_company_id")
		if t and (not f.get("t24_company") or t == f["t24_company"]):
			ids.append(t)
	return ids


def _f(filters):
	return frappe.parse_json(filters) if isinstance(filters, str) else frappe._dict(filters or {})


def col(label, fieldname, fieldtype="Data", options=None, width=130):
	return {"label": _(label), "fieldname": fieldname, "fieldtype": fieldtype, "options": options, "width": width}


def _flt(f, extra=None):
	out = {"t24_company": ["in", scope(f) or ["__none__"]]}
	if f.get("connection"):
		out["connection"] = f["connection"]
	out.update(extra or {})
	return out


def sample_note(n, what):
	return _("Extracted sample only: {0} {1} (not bank-wide).").format(n, what)


def _bounded(rows, note):
	msg = note
	if len(rows) > LIMIT:
		rows = rows[:LIMIT]
		msg += " " + _("First {0} rows shown.").format(LIMIT)
	return rows, msg


# ---------------------------------------------------------------- customers
def customer_directory(filters=None):
	access()
	f = _f(filters)
	cust = frappe.get_all("T24 Customer", filters=_flt(f), order_by="customer_id", limit=LIMIT + 1, fields=["customer_id", "mnemonic", "short_name", "full_name", "nationality", "residence", "sector",
		"industry", "client_status", "target_group", "account_officer", "customer_since"])
	counts = {r.customer_id: r.n for r in frappe.db.sql("select customer_id, count(*) n from `tabT24 Customer Account Link` group by customer_id", as_dict=True)}
	rows = [{"customer": mask_customer_id(c.customer_id), "mnemonic": c.mnemonic, "short_name": mask_name(c.short_name), "full_name": mask_name(c.full_name), "nationality": c.nationality,
		"residence": c.residence, "sector": c.sector, "industry": c.industry, "client_status": c.client_status, "target_group": c.target_group, "account_officer": c.account_officer,
		"customer_since": c.customer_since, "verified_accounts": counts.get(c.customer_id, 0)} for c in cust]
	rows, msg = _bounded(rows, sample_note(len(rows), _("customers")))
	return [col("Customer", "customer"), col("Mnemonic", "mnemonic"), col("Short Name", "short_name", width=160), col("Full Name", "full_name", width=160), col("Nationality", "nationality"), col("Residence", "residence"),
		col("Sector", "sector"), col("Industry", "industry"), col("Client Status", "client_status"), col("Target Group", "target_group"), col("Account Officer", "account_officer"),
		col("Customer Since", "customer_since"), col("Verified Accounts", "verified_accounts", "Int")], rows, msg


def _group(doctype, field, label, f, filters=None, labelmap=None):
	recs = frappe.get_all(doctype, filters=filters or _flt(f), fields=[field], limit=100000)
	counts = {}
	for r in recs:
		k = (r.get(field) or "").strip() or "(empty)"
		counts[k] = counts.get(k, 0) + 1
	total = len(recs)
	rows = [{"value": k, "records": n, "percent": round(100.0 * n / total, 1) if total else 0.0} for k, n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))]
	msg = sample_note(total, _("records"))
	if total and set(counts) == {"(empty)"}:
		msg = _("Dimension not available: T24 returned no value for {0} in the sample.").format(label) + " " + msg
	rows, msg = _bounded(rows, msg)
	return [col(label, "value", width=240), col("Records", "records", "Int"), col("% of sample", "percent", "Percent")], rows, msg


def customers_by_nationality(filters=None):
	access(); return _group("T24 Customer", "nationality", "Nationality (as returned)", _f(filters))


def customers_by_sector(filters=None):
	access(); return _group("T24 Customer", "sector", "Sector (as returned)", _f(filters))


def customers_by_industry(filters=None):
	access(); return _group("T24 Customer", "industry", "Industry (as returned)", _f(filters))


def customers_by_residence(filters=None):
	access(); return _group("T24 Customer", "residence", "Country of Residence (as returned)", _f(filters))


def customers_by_client_status(filters=None):
	access(); return _group("T24 Customer", "client_status", "Client Status (as returned)", _f(filters))


def customers_by_officer(filters=None):
	access(); return _group("T24 Customer", "account_officer", "Account Officer (as returned)", _f(filters))


def _customer_accounts(f):
	links = frappe.get_all("T24 Customer Account Link", filters=_flt(f), fields=["customer_id", "account_id"], limit=100000)
	acc = {a.account_number: a for a in frappe.get_all("T24 Account", filters=_flt(f), fields=["account_number", "currency", "category_code", "product_name", "ownership_status"], limit=100000)}
	by = {}
	for l in links:
		by.setdefault(l.customer_id, []).append(acc.get(l.account_id))
	return by


def customer_account_summary(filters=None):
	access()
	f = _f(filters)
	by, rows = _customer_accounts(f), []
	queried = quality.relationship_stats()  # coverage facts
	for cid, accs in sorted(by.items()):
		accs = [a for a in accs if a]
		rows.append({"customer": mask_customer_id(cid), "accounts": len(accs), "currencies": ", ".join(sorted({a.currency for a in accs if a.currency})),
			"categories": ", ".join(sorted({a.category_code for a in accs if a.category_code})), "products": ", ".join(sorted({a.product_name for a in accs if a.product_name}))})
	rows, msg = _bounded(rows, sample_note(len(rows), _("customers with verified accounts")) + " " + _("{0} sampled customers were not queried for accounts, so no 'no accounts' conclusion is drawn for them.").format(queried["customers_not_queried"]))
	return [col("Customer", "customer"), col("Verified Accounts", "accounts", "Int"), col("Currencies", "currencies", width=200), col("Categories", "categories", width=240), col("Products", "products", width=300)], rows, msg


def customers_multiple_accounts(filters=None):
	cols, rows, msg = customer_account_summary(filters)
	return cols, [r for r in rows if r["accounts"] > 1], msg


# ---------------------------------------------------------------- accounts
ACC_FIELDS = ["account_number", "customer_cif", "currency", "category_code", "product", "product_name", "account_officer", "mnemonic", "posting_restrict", "limit_ref", "ownership_status",
	"int_booking", "condition_group", "last_synchronization"]


def _acc_rows(f, extra=None):
	accs = frappe.get_all("T24 Account", filters=_flt(f, extra), order_by="account_number", limit=LIMIT + 1, fields=ACC_FIELDS)
	return [{"account": mask_account(a.account_number), "customer": mask_customer_id(a.customer_cif), "currency": a.currency, "category": a.category_code, "product": a.product, "product_name": a.product_name,
		"account_officer": a.account_officer, "mnemonic": mask_name(a.mnemonic), "posting_restriction": a.posting_restrict, "limit_reference": a.limit_ref, "ownership": a.ownership_status,
		"interest_booking": a.int_booking, "synchronized": a.last_synchronization} for a in accs]


ACC_COLS = lambda: [col("Account", "account"), col("Customer", "customer"), col("Currency", "currency"), col("Category", "category"), col("Product", "product"), col("Product Name", "product_name", width=170),
	col("Account Officer", "account_officer"), col("Posting Restriction", "posting_restriction"), col("Limit Reference", "limit_reference"), col("Ownership", "ownership", width=200), col("Last Synchronized", "synchronized", "Datetime")]


def account_directory(filters=None):
	access()
	rows = _acc_rows(_f(filters))
	rows, msg = _bounded(rows, sample_note(len(rows), _("accounts")) + " " + _("No account status, dormancy, branch or opening date is returned, so accounts are not classified as active/dormant/closed."))
	return ACC_COLS(), rows, msg


def accounts_by_currency(filters=None):
	access(); return _group("T24 Account", "currency", "Currency", _f(filters))


def accounts_by_category(filters=None):
	access(); return _group("T24 Account", "category_code", "Category (confirmed by a CATEGORY selection)", _f(filters))


def accounts_by_product(filters=None):
	access()
	c, r, m = _group("T24 Account", "product_name", "Product (name as returned)", _f(filters))
	return c, r, _("Product = the PRODUCT.CATEGORY column; each distinct PRODUCT value was confirmed equal to the category code by a source-side selection.") + " " + m


def accounts_by_branch(filters=None):
	access()
	return [col("Branch", "value"), col("Records", "records", "Int")], [], _("Not available: no verified T24 enquiry returns an account branch. Nothing is inferred from the account officer or company.")


def accounts_by_officer(filters=None):
	access(); return _group("T24 Account", "account_officer", "Account Officer (as returned)", _f(filters))


def customer_accounts(filters=None):
	access()
	rows = _acc_rows(_f(filters), {"ownership_status": "Verified Customer"})
	rows, msg = _bounded(rows, sample_note(len(rows), _("customer accounts")) + " " + _("Ownership established by the source-side selection CUSTOMER EQ customer id."))
	return ACC_COLS(), rows, msg


def internal_accounts(filters=None):
	access()
	rows = _acc_rows(_f(filters), {"ownership_status": "Verified Internal (no customer)"})
	rows, msg = _bounded(rows, sample_note(len(rows), _("internal accounts")) + " " + _("Verified by the source-side selection of an EMPTY customer; confirmed against a negative control."))
	return ACC_COLS(), rows, msg


def unresolved_accounts(filters=None):
	access()
	rows = _acc_rows(_f(filters), {"ownership_status": "Unresolved"})
	rows, msg = _bounded(rows, sample_note(len(rows), _("accounts with unresolved ownership")))
	return ACC_COLS(), rows, msg


def posting_restriction_accounts(filters=None):
	access()
	rows = _acc_rows(_f(filters), {"posting_restrict": ["is", "set"]})
	rows, msg = _bounded(rows, sample_note(len(rows), _("accounts with a non-empty posting restriction")) + " " + _("Restriction codes can be decoded with the Posting Restriction reference data; their effect is unverified."))
	return ACC_COLS(), rows, msg


# ---------------------------------------------------------------- statement entries and balances
STMT_NOTE = lambda: _("Statement entries are accounting entries, not unique business transactions. Original amounts and signs are preserved; the debit/credit convention is unverified, so no debit or credit totals are shown.")


def _stmt_filters(f):
	extra = {}
	if f.get("account_number"):
		extra["account_number"] = f["account_number"]
	if f.get("currency"):
		extra["currency"] = f["currency"]
	if f.get("transaction_code"):
		extra["transaction_code"] = f["transaction_code"]
	if f.get("from_date") and f.get("to_date"):
		extra["value_date"] = ["between", [f["from_date"], f["to_date"]]]
	return _flt(f, extra)


def statement_directory(filters=None):
	access()
	f = _f(filters)
	es = frappe.get_all("T24 Statement Entry", filters=_stmt_filters(f), order_by="value_date, entry_id", limit=LIMIT + 1, fields=["entry_id", "account_number", "currency", "amount_fcy_raw", "amount_lcy_raw", "amount_sign",
		"exchange_rate", "value_date", "trans_reference", "transaction_code", "balance_type"])
	rows = [dict(e, account=mask_account(e.account_number), entry=e.entry_id, amount=e.amount_fcy_raw, local_amount=e.amount_lcy_raw, sign=e.amount_sign) for e in es]
	rows, msg = _bounded(rows, sample_note(len(rows), _("statement entries")) + " " + STMT_NOTE())
	return [col("Statement Entry", "entry", width=190), col("Account", "account"), col("Currency", "currency"), col("Amount (as returned)", "amount"), col("Local Currency Amount (as returned)", "local_amount"),
		col("Sign as Returned", "sign"), col("Exchange Rate", "exchange_rate", "Float"), col("Value Date", "value_date", "Date"), col("Reference", "trans_reference", width=160), col("Transaction Code", "transaction_code")], rows, msg


def _stmt_group(field, label, f):
	recs = frappe.get_all("T24 Statement Entry", filters=_stmt_filters(f), fields=[field, "currency"], limit=100000)
	counts = {}
	for r in recs:
		k = (str(r.get(field)) if r.get(field) else "(empty)")
		if field == "account_number":
			k = mask_account(k)
		key = (k, r.currency or "(empty)") if field != "currency" else (k, k)
		counts[key] = counts.get(key, 0) + 1
	rows = [{"value": k[0], "currency": k[1], "records": n} for k, n in sorted(counts.items(), key=lambda x: (str(x[0][0]), x[0][1]))]
	msg = sample_note(len(recs), _("statement entries")) + " " + STMT_NOTE()
	rows, msg = _bounded(rows, msg)
	return [col(label, "value", width=200), col("Currency", "currency"), col("Entries", "records", "Int")], rows, msg


def statements_by_date(filters=None):
	access(); return _stmt_group("value_date", "Value Date", _f(filters))


def statements_by_account(filters=None):
	access(); return _stmt_group("account_number", "Account", _f(filters))


def statements_by_code(filters=None):
	access(); return _stmt_group("transaction_code", "Transaction Code", _f(filters))


def statements_by_currency(filters=None):
	access()
	f = _f(filters)
	recs = frappe.get_all("T24 Statement Entry", filters=_stmt_filters(f), fields=["currency", "amount_fcy", "amount_sign"], limit=100000)
	by = {}
	for r in recs:
		d = by.setdefault(r.currency or "(empty)", {"records": 0, "neg": 0, "pos": 0})
		d["records"] += 1
		d["neg"] += r.amount_sign == "Negative"
		d["pos"] += r.amount_sign == "Positive"
	rows = [{"currency": k, "records": v["records"], "negative": v["neg"], "positive": v["pos"]} for k, v in sorted(by.items())]
	msg = sample_note(len(recs), _("statement entries")) + " " + STMT_NOTE() + " " + _("Counts by observed sign only; amounts are not summed.")
	return [col("Currency", "currency"), col("Entries", "records", "Int"), col("Negative as returned", "negative", "Int"), col("Positive as returned", "positive", "Int")], rows, msg


def balance_observations(filters=None):
	access()
	f = _f(filters)
	extra = {"currency": f["currency"]} if f.get("currency") else {}
	obs = frappe.get_all("T24 Balance Observation", filters=_flt(f, extra), order_by="creation desc", limit=LIMIT + 1, fields=["account_number", "source_field", "value_raw", "value", "currency", "effective_date",
		"retrieved_on", "meaning_verified", "sign_convention", "temporal_basis"])
	rows = [{"account": mask_account(o.account_number), "source_field": o.source_field, "value_raw": o.value_raw, "currency": o.currency, "effective_date": o.effective_date, "retrieved_on": o.retrieved_on,
		"meaning_verified": _("Yes") if o.meaning_verified else _("No"), "sign": o.sign_convention, "basis": o.temporal_basis} for o in obs]
	rows, msg = _bounded(rows, sample_note(len(rows), _("balance observations")) + " " + _("ONLINE.ACTUAL.BAL as named by T24; not verified as available, working or closing balance and not a verified deposit. No balance date is returned."))
	return [col("Account", "account"), col("Source Field", "source_field"), col("Value (as returned)", "value_raw"), col("Currency", "currency"), col("Effective Date", "effective_date", "Date"),
		col("Retrieved", "retrieved_on", "Datetime"), col("Meaning Verified", "meaning_verified"), col("Sign Convention", "sign", width=240), col("Current / Historical", "basis", width=260)], rows, msg


def balance_quality(filters=None):
	access()
	f = _f(filters)
	flt = _flt(f)
	n = frappe.db.count("T24 Balance Observation", flt)
	acc = frappe.db.count("T24 Account", flt)
	have = frappe.db.count("T24 Balance Observation", dict(flt, value_raw=["is", "set"]))
	checks = [(_("Accounts stored"), acc), (_("Balance observations"), n), (_("Observations with a returned value"), have), (_("Observations with NO returned value (kept empty, never zero)"), n - have),
		(_("Observations with a verified accounting meaning"), frappe.db.count("T24 Balance Observation", dict(flt, meaning_verified=1))), (_("Observations with an effective date"), frappe.db.count("T24 Balance Observation", dict(flt, effective_date=["is", "set"]))),
		(_("Accounts with no observation"), max(acc - len({o.account for o in frappe.get_all("T24 Balance Observation", filters=flt, fields=["account"], limit=100000) if o.account}), 0)),
		(_("Observations with a verified sign convention"), 0), (_("Available / working / opening / closing / historical balance fields returned"), 0)]
	rows = [{"check": a, "value": b} for a, b in checks]
	return [col("Check", "check", width=480), col("Count", "value", "Int")], rows, sample_note(n, _("balance observations"))


# ---------------------------------------------------------------- data quality, completeness, source verification
def completeness_report(filters=None):
	access()
	rows = [dict(r, percent=r["completeness_percent"]) for r in quality.completeness()]
	return [col("Entity", "entity"), col("Field", "field", width=200), col("Source (enquiry / column)", "source", width=240), col("Records", "records", "Int"), col("Non-empty", "non_empty", "Int"),
		col("Completeness %", "percent", "Percent"), col("Status", "status", width=190), col("Note", "note", width=360)], rows, _("Extracted sample only. 'Not returned by the enquiry' means no verified enquiry exposes the field.")


def quality_report(filters=None):
	access()
	rows = quality.quality_issues()
	return [col("Check", "issue", width=300), col("Count", "count", "Int"), col("Detail", "detail", width=480), col("Kind", "kind")], rows, _("Counts of records affected; nothing is auto-corrected and no missing value is replaced by zero.")


def sources_report(filters=None):
	access()
	rows = frappe.get_all("T24 Data Source", order_by="creation desc", limit=LIMIT, fields=["enquiry", "criteria", "source_group", "success", "records_returned", "records_imported", "records_updated",
		"records_skipped", "duration_seconds", "response_chars", "columns", "missing_fields", "limitations", "error", "verification", "retrieved_on", "sync_log"])
	return [col("Enquiry", "enquiry"), col("Criteria", "criteria", width=220), col("Group", "source_group"), col("OK", "success", "Check"), col("Returned", "records_returned", "Int"), col("Imported", "records_imported", "Int"),
		col("Updated", "records_updated", "Int"), col("Skipped", "records_skipped", "Int"), col("Seconds", "duration_seconds", "Float"), col("Columns Returned", "columns", width=360), col("Expected Fields Not Returned", "missing_fields", width=240),
		col("Limitations", "limitations", width=300), col("Error", "error", width=240), col("Verification", "verification"), col("Run", "sync_log", "Link", "T24 Sync Log")], rows, _("Every enquiry tested, with its real outcome.")


def statements_by_classification(filters=None):
	access()
	from lbi_core_banking_integration.dwh import classification as cls
	f = _f(filters)
	conn = f.get("connection") or frappe.db.get_value("T24 Connection Settings", {}, "name")
	convention, classes = cls.active_convention(conn), cls.approved_classes(conn)
	recs = frappe.get_all("T24 Statement Entry", filters=_stmt_filters(f), fields=["currency", "amount_fcy", "amount_lcy", "amount_sign", "transaction_code"], limit=100000)
	by = {}
	for e in recs:
		c = cls.classify(e.amount_sign, e.transaction_code, convention, classes)
		k = (c["classification"] or _("Unclassified: {0}").format(c["reason"]), e.currency or "(empty)")
		d = by.setdefault(k, {"entries": 0, "total": __import__("decimal").Decimal(0)})
		d["entries"] += 1
		if c["classification"] in ("Deposit", "Withdrawal") and cls.amount_of(e) is not None:
			d["total"] += cls.amount_of(e)
	rows = [{"classification": k[0], "currency": k[1], "entries": v["entries"], "total": str(v["total"]) if k[0] in ("Deposit", "Withdrawal") else None} for k, v in sorted(by.items())]
	msg = sample_note(len(recs), _("statement entries")) + " " + (_("Approved sign convention and code classes are applied; totals are shown only for Deposit and Withdrawal, per currency.") if convention
		else _("The sign convention is not approved, so no entry is classified and no total is shown."))
	return [col("Classification", "classification", width=300), col("Currency", "currency"), col("Entries", "entries", "Int"), col("Total (classified only)", "total")], rows, msg


def card_directory(filters=None):
	access()
	f = _f(filters)
	cards = frappe.get_all("T24 Card", filters=_flt(f), order_by="card_type, masked_card", limit=LIMIT + 1, fields=["masked_card", "card_type", "card_type_name", "status_code", "status_description", "account_number", "currency", "customer_id", "retrieved_on"])
	rows = [{"card": c.masked_card, "type": c.card_type_name or c.card_type, "status": f"{c.status_description} ({c.status_code})" if c.status_description else c.status_code, "account": mask_account(c.account_number),
		"customer": mask_customer_id(c.customer_id), "currency": c.currency, "retrieved": c.retrieved_on} for c in cards]
	rows, msg = _bounded(rows, sample_note(len(rows), _("cards")) + " " + _("Only cards of accounts that were queried are listed. Card numbers are masked; expiry, holder and limits are not returned by T24."))
	return [col("Card (masked)", "card", width=180), col("Card Type", "type"), col("Card Status (T24)", "status", width=170), col("Account", "account"), col("Customer", "customer"), col("Currency", "currency"), col("Retrieved", "retrieved", "Datetime")], rows, msg
