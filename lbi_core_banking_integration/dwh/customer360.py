"""Customer 360 banking tabs: accounts and balances, financial movements (stored + on-demand read-only fetch), data quality and coverage.

All data comes from the verified read-only extraction. Movements are shown with their original signs: no entry is called a deposit or a
withdrawal and no debit/credit totals are produced until the sign convention and the transaction-code classes are verified. Account numbers
and customer ids are masked for roles without full access. Nothing here writes to T24."""
import re
from datetime import date, datetime

import frappe
from frappe import _

from lbi_core_banking_integration.dwh import extract as x
from lbi_core_banking_integration.dwh import classification as cls
from lbi_core_banking_integration.dwh import quality
from lbi_core_banking_integration.dwh.reports import FULL_ROLES, VIEW_ROLES, mask_account
from lbi_core_banking_integration import financial_queue as fq

FETCH_ROLES = ("System Manager", "T24 Integration Manager", "Accounts Manager")
MAX_WINDOW_DAYS = 366
MAX_ROWS = 500
MOVEMENT_NOTE = _("Movements are shown as T24 returned them. The debit/credit convention and the meaning of transaction codes are not verified, so entries are not classified as deposits or withdrawals and no totals are calculated.")


def _check(t24_customer):
	frappe.only_for(VIEW_ROLES)
	cust = frappe.get_doc("T24 Customer", t24_customer)
	allowed = set()
	for c in fq.allowed_companies():
		t = frappe.db.get_value("Company", c, "t24_company_id")
		if t:
			allowed.add(t)
	if cust.t24_company not in allowed:
		frappe.throw(_("You are not allowed to access this customer's banking data."), frappe.PermissionError)
	frappe.logger("lbi_t24_dwh").info(f"Customer 360 banking tab for {cust.customer_id} by {frappe.session.user}")
	return cust


def _full():
	return bool(set(frappe.get_roles()) & set(FULL_ROLES))


def _linked_accounts(cust):
	links = frappe.get_all("T24 Customer Account Link", filters={"customer_id": cust.customer_id, "connection": cust.connection}, fields=["account_id", "account"])
	names = [l.account for l in links if l.account]
	return frappe.get_all("T24 Account", filters={"name": ["in", names or ["__none__"]]}, order_by="account_number",
		fields=["name", "account_number", "currency", "category_code", "product", "product_name", "posting_restrict", "limit_ref", "mnemonic", "last_synchronization", "ownership_status"])


@frappe.whitelist()
def get_accounts_tab(t24_customer: str):
	cust = _check(t24_customer)
	full = _full()
	accts = _linked_accounts(cust)
	rows, ccy = [], {}
	for i, a in enumerate(accts):
		obs = frappe.get_all("T24 Balance Observation", filters={"account": a.name}, order_by="creation desc", limit=1,
			fields=["value_raw", "currency", "retrieved_on", "meaning_verified", "effective_date"])
		cnt = frappe.db.count("T24 Statement Entry", {"account": a.name})
		o = obs[0] if obs else None
		rows.append({"ref": a.name if full else f"#{i + 1}", "account": mask_account(a.account_number), "category": a.category_code, "product": a.product_name or a.product, "currency": a.currency,
			"balance": o.value_raw if o else None, "balance_retrieved": o.retrieved_on if o else None, "balance_verified": bool(o and o.meaning_verified),
			"posting_restriction": a.posting_restrict, "stored_movements": cnt, "can_fetch": full})
		ccy[a.currency or "(empty)"] = ccy.get(a.currency or "(empty)", 0) + 1
	acc_numbers = [a.account_number for a in accts]
	cards = frappe.get_all("T24 Card", filters={"account_number": ["in", acc_numbers or ["__none__"]], "connection": cust.connection}, order_by="creation",
		fields=["masked_card", "card_type", "card_type_name", "status_code", "status_description", "account_number", "currency", "retrieved_on"])
	checked = {m.group(1) for r in frappe.get_all("T24 Data Source", filters={"connection": cust.connection, "t24_company": cust.t24_company, "enquiry": "%CARD.ISSUE", "success": 1, "criteria": ["like", "ACCOUNT:EQ=%"]}, fields=["criteria"])
		if (m := re.fullmatch(r"ACCOUNT:EQ=(\w+)", r.criteria or ""))}
	card_rows = [{"card": c.masked_card, "type": c.card_type_name or c.card_type, "status": (f"{c.status_description} ({c.status_code})" if c.status_description else c.status_code),
		"account": mask_account(c.account_number), "currency": c.currency, "retrieved": c.retrieved_on} for c in cards]
	queried = frappe.db.exists("T24 Data Source", {"connection": cust.connection, "t24_company": cust.t24_company, "enquiry": "%ACCOUNT", "criteria": f"CUSTOMER:EQ={cust.customer_id}", "success": 1})
	return {"cards": card_rows, "cards_checked_accounts": len(checked & set(acc_numbers)), "cards_total_accounts": len(acc_numbers), "can_fetch_cards": set(frappe.get_roles()) & set(FETCH_ROLES) != set(),
		"card_note": _("Cards come from the T24 card issue records selected by account. T24 returns only the card id, status, account and currency: expiry date, holder name, issue date and limits are not available. Card numbers are masked and never stored in full."),
		"accounts": rows, "by_currency": ccy, "total": len(rows), "accounts_masked": not full,
		"coverage": _("Account list complete for this customer (T24 was queried by customer).") if queried else _("This customer has not been queried for accounts: the list may be incomplete."),
		"balance_note": _("ONLINE.ACTUAL.BAL as returned by T24, with no balance date. Its meaning (available, working or closing) and sign convention are unverified; it is not a verified deposit or loan amount."),
		"customer_queried": bool(queried)}


def _window(from_date, to_date):
	try:
		f, t = datetime.strptime(str(from_date), "%Y-%m-%d").date(), datetime.strptime(str(to_date), "%Y-%m-%d").date()
	except (ValueError, TypeError):
		frappe.throw(_("Enter valid from and to dates."))
	if f > t:
		frappe.throw(_("The start date is after the end date."))
	if (t - f).days > MAX_WINDOW_DAYS:
		frappe.throw(_("The window can be at most {0} days.").format(MAX_WINDOW_DAYS))
	return f, t


@frappe.whitelist()
def get_movements_tab(t24_customer: str, account: str | None = None, from_date: str | None = None, to_date: str | None = None):
	"""Stored statement entries of the customer's verified accounts (no T24 call)."""
	cust = _check(t24_customer)
	full = _full()
	accts = _linked_accounts(cust)
	idx = {a.name: i + 1 for i, a in enumerate(accts)}
	names = [a.name for a in accts if not account or a.name == account or (not full and f"#{idx[a.name]}" == account)]
	flt = {"account": ["in", names or ["__none__"]]}
	if from_date and to_date:
		_window(from_date, to_date)
		flt["value_date"] = ["between", [from_date, to_date]]
	es = frappe.get_all("T24 Statement Entry", filters=flt, order_by="value_date desc, entry_id", limit=MAX_ROWS + 1,
		fields=["entry_id", "account", "account_number", "currency", "amount_fcy_raw", "amount_lcy_raw", "amount_fcy", "amount_lcy", "amount_sign", "exchange_rate", "value_date", "trans_reference", "transaction_code", "retrieved_on"])
	convention, classes = cls.active_convention(cust.connection), cls.approved_classes(cust.connection)
	cl = {e.entry_id: cls.classify(e.amount_sign, e.transaction_code, convention, classes) for e in es[:MAX_ROWS]}
	rows = [{"entry": e.entry_id, "classification": cl[e.entry_id]["classification"], "direction": cl[e.entry_id]["direction"], "class_reason": cl[e.entry_id]["reason"], "account": mask_account(e.account_number), "value_date": e.value_date, "transaction_code": e.transaction_code, "reference": e.trans_reference,
		"amount": e.amount_fcy_raw, "currency": e.currency, "sign": e.amount_sign or None, "local_amount": e.amount_lcy_raw, "exchange_rate": e.exchange_rate} for e in es[:MAX_ROWS]]
	by = {}
	for e in es[:MAX_ROWS]:
		d = by.setdefault(e.currency or "(empty)", {"entries": 0, "negative": 0, "positive": 0, "no_amount": 0})
		d["entries"] += 1
		d["negative"] += e.amount_sign == "Negative"
		d["positive"] += e.amount_sign == "Positive"
		d["no_amount"] += not e.amount_sign
	bounds = frappe.db.sql("select min(value_date), max(value_date) from `tabT24 Statement Entry` where account in %s", (tuple(names or ["__none__"]),))[0]
	status = (_("Classification active: sign convention and transaction-code classes are approved.") if convention else _("Classification is off: the sign convention has not been verified and approved."))
	gb = frappe.db.sql("select min(value_date), max(value_date) from `tabT24 Statement Entry` where connection=%s", (cust.connection,))[0]
	dflt_to = bounds[1] or gb[1]
	dflt_from = bounds[0] or (max(gb[0], frappe.utils.add_days(gb[1], -MAX_WINDOW_DAYS)) if gb[0] and gb[1] else None)
	return {"default_from": dflt_from, "default_to": dflt_to, "classification_summary": cls.summarize([e for e in es[:MAX_ROWS]], convention, classes), "classification_active": bool(convention), "classification_status": status,
		"approved_code_classes": len(classes), "entries": rows, "summary_by_currency": by, "truncated": len(es) > MAX_ROWS, "stored_min_date": bounds[0], "stored_max_date": bounds[1],
		"can_fetch": set(frappe.get_roles()) & set(FETCH_ROLES) != set(), "note": MOVEMENT_NOTE, "max_window_days": MAX_WINDOW_DAYS}


@frappe.whitelist()
def fetch_movements(t24_customer: str, account: str, from_date: str, to_date: str):
	"""READ-ONLY T24 enquiry (%STMT.ENTRY by account and value-date window) for one verified account of the customer; bounded and logged."""
	cust = _check(t24_customer)
	frappe.only_for(FETCH_ROLES)
	f, t = _window(from_date, to_date)
	acc = frappe.get_doc("T24 Account", account)
	linked = frappe.db.exists("T24 Customer Account Link", {"customer_id": cust.customer_id, "connection": cust.connection, "account": acc.name})
	if not linked:
		frappe.throw(_("This account has no verified relationship with the customer."), frappe.PermissionError)
	run = x.Run(cust.connection, "DWH Statements", limits={"statement_accounts": 1, "statement_entries": MAX_ROWS})
	fatal, stored = None, 0
	try:
		stored = x.extract_statements(run, [acc.account_number], f.strftime("%Y%m%d"), t.strftime("%Y%m%d"))
	except x.StopExtraction as e:
		fatal = e
	src = run.sources[-1] if run.sources else {}
	log = run.finish(fatal)
	frappe.db.commit()
	succeeded = bool(src.get("success")) and not fatal
	msg = None
	if fatal:
		msg = _("The extraction was stopped: {0}").format(str(fatal)[:200])
	elif run.errors:
		msg = run.errors[0]
	elif not succeeded:
		msg = _("The enquiry did not succeed; nothing was stored.")
	return {"ok": succeeded, "returned": src.get("records_returned", 0), "stored_new": stored, "skipped_existing": src.get("records_skipped", 0), "message": msg, "log": log}


@frappe.whitelist()
def get_quality_tab(t24_customer: str):
	cust = _check(t24_customer)
	comp = quality.completeness(cust.connection)
	accts = _linked_accounts(cust)
	cust_fields = {c["field"]: c for c in comp if c["entity"] == "Customer"}
	flds = []
	for label, field, enq, col, note in quality.CUSTOMER_FIELDS:
		status = cust_fields[label]["status"]
		have = bool(field and (cust.get(field) or "").strip()) if field else False
		flds.append({"field": label, "status": status, "has_value": have, "note": note or ""})
	windows = []
	for a in accts:
		for s in frappe.get_all("T24 Data Source", filters={"enquiry": "%STMT.ENTRY", "criteria": ["like", f"ACCOUNT.NUMBER:EQ={a.account_number},%"]}, order_by="creation desc", fields=["criteria", "records_returned", "records_imported", "retrieved_on", "success"], limit=10):
			m = re.search(r"GE=(\d{8}),VALUE.DATE:LE=(\d{8})", s.criteria or "")
			windows.append({"account": mask_account(a.account_number), "window": f"{m.group(1)} - {m.group(2)}" if m else "-", "returned": s.records_returned, "imported": s.records_imported, "retrieved_on": s.retrieved_on, "ok": bool(s.success)})
	acct_cov = frappe.get_all("T24 Data Source", filters={"enquiry": "%ACCOUNT", "criteria": f"CUSTOMER:EQ={cust.customer_id}"}, order_by="creation desc", limit=1, fields=["retrieved_on", "records_returned", "success"])
	missing = [c for c in comp if c["entity"] in ("Account", "Statement Entry") and c["status"] == "Not returned by the enquiry"]
	return {"customer_fields": flds, "account_query": acct_cov[0] if acct_cov else None, "movement_windows": windows, "not_available": [{"entity": m["entity"], "field": m["field"]} for m in missing],
		"warnings": [_("Balance values and statement signs are unverified."), _("Sector, nationality, residence and officer are truncated descriptions, not codes."),
			_("Movements are stored only for the windows listed here; other periods have not been retrieved.")],
		"last_synchronization": cust.last_synchronization, "source": cust.source_enquiry}


@frappe.whitelist()
def fetch_cards(t24_customer: str):
	"""READ-ONLY T24 enquiry %CARD.ISSUE (selected by ACCOUNT) for the customer's verified accounts."""
	cust = _check(t24_customer)
	frappe.only_for(FETCH_ROLES)
	accts = _linked_accounts(cust)[:20]
	if not accts:
		frappe.throw(_("This customer has no verified accounts to look up cards for."))
	run = x.Run(cust.connection, "DWH Cards", limits={})
	fatal, new = None, 0
	try:
		new = x.extract_cards(run, [a.account_number for a in accts])
	except x.StopExtraction as e:
		fatal = e
	log = run.finish(fatal)
	frappe.db.commit()
	ok = [s for s in run.sources if s.get("success")]
	return {"ok": not fatal and len(ok) == len(run.sources), "accounts_queried": len(run.sources), "cards_returned": sum(s.get("records_returned", 0) for s in run.sources), "new": new,
		"message": (str(fatal)[:200] if fatal else (run.errors[0] if run.errors else None)), "log": log}


# ---------------------------------------------------------------- dashboard summary (the first tab) and KYC
def _status_of(value, available_in_t24=True):
	if not available_in_t24:
		return "Not returned by T24"
	return "Available" if (value or "").strip() else "Returned but empty"


def kyc_block(cust, full):
	"""KYC information grouped for display. Personal groups appear only when authorized on the connection AND fetched; they are masked ("Restricted")
	for roles without full access. Everything T24 does not return is shown with its honest status."""
	docs = frappe.get_all("T24 Customer Document", filters={"customer_id": cust.customer_id, "connection": cust.connection}, order_by="document_type", fields=["document_type", "type_description", "has_reference", "retrieved_on"])
	checked = bool(frappe.db.exists("T24 Data Source", {"enquiry": "%CUST.DOCUMENT", "criteria": f"@ID:LK={cust.customer_id}...", "success": 1}))
	auth = x.kyc_authorization(cust.connection)
	prof = frappe.db.get_value("T24 Customer KYC Profile", {"customer_id": cust.customer_id, "connection": cust.connection}, "*", as_dict=True)
	items = []

	def add(group, label, value, status, note=""):
		items.append({"group": group, "item": label, "value": value if status == "Available" else None, "status": status, "note": note})

	G1, G2, G3, G4, G5 = "Customer attributes", "Identity and social", "Address", "Contact channels", "Documents and review"
	add(G1, "Customer number", mask_cust(cust.customer_id, full), "Available")
	has_full = bool((cust.full_name or "").strip())
	add(G1, "Full name", cust.full_name if (full and has_full) else None, ("Available" if has_full else "Returned but empty") if full else ("Restricted" if has_full else "Returned but empty"), "" if full else _("Masked for your role"))
	for label, field, note in (("Nationality", "nationality", _("Truncated description")), ("Country of residence", "residence", _("Truncated description")), ("Sector", "sector", _("Truncated description")),
			("Industry", "industry", _("Truncated description")), ("Client status", "client_status", ""), ("Target group", "target_group", ""), ("Customer since", "customer_since", ""),
			("Account officer", "account_officer", _("Truncated description"))):
		add(G1, label, cust.get(field), _status_of(cust.get(field)), note)
	add(G1, "Customer type", None, "Not returned by T24", _("No verified enquiry returns it"))
	add(G1, "Branch", None, "Not returned by T24", _("No verified enquiry returns it"))

	def personal(group, key, label, field):
		if not auth[key]:
			return add(group, label, None, "Excluded by policy", _("Not authorized for extraction"))
		if not prof or key not in (prof.groups_fetched or ""):
			return add(group, label, None, "Not yet fetched", _("Use Fetch KYC data"))
		v = (prof.get(field) or "").strip()
		if not v:
			return add(group, label, None, "Returned but empty")
		if not full:
			return add(group, label, None, "Restricted", _("Masked for your role"))
		add(group, label, v, "Available")

	for label, field in (("Date of birth", "date_of_birth"), ("Age", "age"), ("Gender", "gender"), ("Marital status", "marital_status"), ("Number of dependents", "dependents")):
		personal(G2, "identity", label, field)
	for label, field in (("Street", "street"), ("Building name", "building_name"), ("Building number", "building_number"), ("Flat number", "flat_number"), ("Town / city", "city"),
			("Post code", "post_code"), ("PO box", "po_box"), ("Country", "country"), ("Address type", "address_type")):
		personal(G3, "address", label, field)
	for label, field in (("Residence phone", "residence_phone"), ("Office phone", "office_phone"), ("Mobile", "mobile"), ("Email", "email"), ("Fax", "fax"), ("Preferred channel", "preferred_channel"),
			("Communication type", "communication_type"), ("Internet banking", "internet_banking"), ("Mobile banking", "mobile_banking")):
		personal(G4, "contact", label, field)
	if docs:
		add(G5, "KYC documents on file", f"{len(docs)}", "Available", _("Inventory of document types only"))
	else:
		add(G5, "KYC documents on file", None, "Returned but empty" if checked else "Not returned by T24", _("T24 returned no document records for this customer") if checked else _("Not yet queried: use Fetch KYC data"))
	for label in ("Identity document number and expiry", "KYC review date and next review", "PEP and sanctions flags"):
		add(G5, label, None, "Not returned by T24", _("No verified enquiry returns it"))
	add(G5, "Risk rating", None, "Restricted", _("Not requested"))
	core = [i for i in items if i["status"] in ("Available", "Returned but empty", "Restricted")]
	order = [G1, G2, G3, G4, G5]
	return {"items": items, "groups": [{"title": g, "items": [i for i in items if i["group"] == g]} for g in order], "documents": [dict(d) for d in docs], "documents_checked": checked,
		"available": sum(1 for i in core if i["status"] in ("Available", "Restricted")), "with_source": len(core), "authorized": auth,
		"profile_fetched": prof.groups_fetched if prof else None, "profile_retrieved_on": prof.retrieved_on if prof else None,
		"note": _("Personal groups are fetched only where authorized on the connection, stored in a restricted record that is never exported, and masked for roles without full access.")}


def mask_cust(v, full):
	return v if full or not v else f"***{v[-3:]}"


@frappe.whitelist()
def get_summary_tab(t24_customer: str):
	cust = _check(t24_customer)
	full = _full()
	accts = _linked_accounts(cust)
	bal = []
	for i, a in enumerate(accts):
		o = frappe.get_all("T24 Balance Observation", filters={"account": a.name}, order_by="creation desc", limit=1, fields=["value_raw", "retrieved_on"])
		bal.append({"account": mask_account(a.account_number), "currency": a.currency, "balance": o[0].value_raw if o else None, "retrieved": o[0].retrieved_on if o else None})
	names = [a.name for a in accts]
	es = frappe.get_all("T24 Statement Entry", filters={"account": ["in", names or ["__none__"]]}, order_by="value_date desc, entry_id", limit=500,
		fields=["entry_id", "account_number", "currency", "amount_fcy_raw", "amount_lcy_raw", "amount_fcy", "amount_lcy", "amount_sign", "value_date", "trans_reference", "transaction_code"])
	convention, classes = cls.active_convention(cust.connection), cls.approved_classes(cust.connection)
	narr = {r.ref_id: r.description for r in frappe.get_all("T24 Reference Data", filters={"connection": cust.connection, "ref_type": "Transaction Code", "ref_id": ["in", list({e.transaction_code for e in es if e.transaction_code}) or ["__none__"]]}, fields=["ref_id", "description"])}
	recent = []
	for e in es[:6]:
		cl = cls.classify(e.amount_sign, e.transaction_code, convention, classes)
		recent.append({"date": e.value_date, "code": e.transaction_code, "narrative": narr.get(e.transaction_code), "reference": e.trans_reference, "amount": e.amount_fcy_raw or e.amount_lcy_raw, "currency": e.currency,
			"sign": e.amount_sign, "classification": cl["classification"], "direction": cl["direction"]})
	monthly, dist = {}, {}
	for e in es:
		if e.value_date:
			k = e.value_date.strftime("%Y-%m")
			monthly[k] = monthly.get(k, 0) + 1
		cl = cls.classify(e.amount_sign, e.transaction_code, convention, classes)
		label = cl["classification"] or ({"Positive": _("Positive as returned"), "Negative": _("Negative as returned")}.get(e.amount_sign) or _("No amount returned"))
		dist[label] = dist.get(label, 0) + 1
	months = sorted(monthly)[-6:]
	cards = frappe.get_all("T24 Card", filters={"account_number": ["in", [a.account_number for a in accts] or ["__none__"]], "connection": cust.connection}, fields=["masked_card", "card_type_name", "card_type", "status_code", "status_description", "account_number", "currency"], limit=5)
	return {"profile": {"customer": mask_cust(cust.customer_id, full), "name": cust.full_name or cust.short_name if full else _("Restricted"), "mnemonic": cust.mnemonic, "nationality": cust.nationality, "residence": cust.residence,
		"sector": cust.sector, "industry": cust.industry, "client_status": cust.client_status, "target_group": cust.target_group, "account_officer": cust.account_officer, "customer_since": cust.customer_since},
		"kyc": kyc_block(cust, full), "balances": bal, "accounts_total": len(accts), "recent": recent, "stored_entries": len(es), "monthly": {"labels": months, "values": [monthly[m] for m in months]},
		"distribution": dist, "classification_active": bool(convention),
		"cards": [{"card": c.masked_card, "type": c.card_type_name or c.card_type, "status": f"{c.status_description} ({c.status_code})" if c.status_description else c.status_code, "account": mask_account(c.account_number), "currency": c.currency} for c in cards],
		"can_fetch": bool(set(frappe.get_roles()) & set(FETCH_ROLES)),
		"scope_note": _("Extracted sample from T24 (read-only). Balances are shown per account and never added together; amounts and classifications appear only as far as they are verified.")}


@frappe.whitelist()
def fetch_documents(t24_customer: str):
	"""READ-ONLY T24 enquiry %CUST.DOCUMENT (selected by customer id prefix): document inventory for KYC."""
	cust = _check(t24_customer)
	frappe.only_for(FETCH_ROLES)
	run = x.Run(cust.connection, "DWH Documents", limits={})
	fatal, new = None, 0
	try:
		new = x.extract_documents(run, [cust.customer_id])
	except x.StopExtraction as e:
		fatal = e
	log = run.finish(fatal)
	frappe.db.commit()
	ok = bool(run.sources) and all(s.get("success") for s in run.sources)
	return {"ok": ok and not fatal, "documents": sum(s.get("records_returned", 0) for s in run.sources), "new": new, "message": (str(fatal)[:200] if fatal else (run.errors[0] if run.errors else None)), "log": log}


@frappe.whitelist()
def fetch_kyc(t24_customer: str):
	"""READ-ONLY: personal KYC groups (only those authorized on the connection) and the document inventory."""
	cust = _check(t24_customer)
	frappe.only_for(FETCH_ROLES)
	out = {"profile": None, "documents": None}
	auth = x.kyc_authorization(cust.connection)
	if any(auth.values()):
		run = x.Run(cust.connection, "DWH KYC", limits={})
		fatal = None
		try:
			x.extract_kyc_profile(run, [cust.customer_id])
		except x.StopExtraction as e:
			fatal = e
		log = run.finish(fatal)
		frappe.db.commit()
		ok = bool(run.sources) and all(s.get("success") for s in run.sources)
		out["profile"] = {"ok": ok and not fatal, "groups": [g for g, v in auth.items() if v], "message": (str(fatal)[:200] if fatal else (run.errors[0] if run.errors else None)), "log": log}
	else:
		out["profile"] = {"ok": False, "groups": [], "message": _("No personal KYC group is authorized for this connection.")}
	out["documents"] = fetch_documents(t24_customer)
	return out
