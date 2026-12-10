"""Field completeness, relationship statistics, data-quality checks and the overview indicators for the extracted banking sample.
All figures are computed from stored records; nothing is estimated and no missing value is replaced by zero. Everything describes the
EXTRACTED SAMPLE, never the whole bank."""
import re

import frappe
from frappe import _

# field -> (DocType field, enquiry that could return it, returned column label or None, note)
CUSTOMER_FIELDS = [
	("Customer Number", "customer_id", "%CUSTOMER", "@ID", None), ("Mnemonic", "mnemonic", "%CUSTOMER", "MNEMONIC", None), ("Short Name", "short_name", "%CUSTOMER", "SHORT.NAME", None),
	("Full Name", "full_name", "CUST.BASIC.SCV.PVT", "Full Name", None), ("Customer Type", None, None, None, "No verified enquiry returns it"),
	("Customer Status", None, None, None, "%CUSTOMER.STATUS is a reference table; no customer column returns a status code"),
	("Client Status", "client_status", "CUST.BASIC.SCV.PVT", "Client Status", None), ("Target Group", "target_group", "CUST.BASIC.SCV.PVT", "Target", None),
	("Sector", "sector", "%CUSTOMER", "SECTOR", "Returned as a (truncated) description, not an ID"), ("Industry", "industry", "%CUSTOMER", "INDUSTRY", "Returned as a (truncated) description, not an ID"),
	("Nationality", "nationality", "%CUSTOMER", "NATIONALITY", "Returned as a (truncated) description"), ("Country of Residence", "residence", "%CUSTOMER", "RESIDENCE", "Returned as a (truncated) description"),
	("Branch", None, None, None, "No customer branch column; the account officer is a department"), ("Account Officer", "account_officer", "%CUSTOMER", "ACCOUNT.OFFICER", "Returned as a (truncated) description"),
	("Customer Since Date", "customer_since", "CUST.BASIC.SCV.PVT", "Client Since", None), ("Customer Opening Date", None, None, None, "Not returned"),
	("Language", None, None, None, "Not returned by the non-contact enquiries"), ("Customer Risk Classification", None, None, None, "Restricted: not requested"),
	("Last Modification Date", None, None, None, "Not returned"),
	("KYC Documents (inventory)", "__docs", "%CUST.DOCUMENT", "@ID", "Document types only; no numbers, dates or review status"),
	("Identity Document Number / Expiry", None, None, None, "Not returned by any verified enquiry"), ("KYC Review Date / Risk Rating / PEP and Sanctions Flags", None, None, None, "Not returned by any verified enquiry")]
ACCOUNT_FIELDS = [
	("Account Reference", "account_number", "%ACCOUNT", "@ID", None), ("Customer Number", "customer_cif", None, None, "Not a column: known only from the CUSTOMER selection"),
	("Account Description", "description", "%ACCOUNT", "PRODUCT.CATEGORY", "Same value as the product name"), ("Mnemonic", "mnemonic", "%ACCOUNT", "MNEMONIC", None),
	("Account Category", "category_code", None, None, "Not a column: known only where a CATEGORY selection confirmed it"), ("Account Product", "product", "%ACCOUNT", "PRODUCT", None),
	("Currency", "currency", "%ACCOUNT", "CURRENCY", None), ("Branch", None, None, None, "Not returned"), ("Company", "t24_company", None, None, "Implicit filter of the connection, not a column"),
	("Account Officer", "account_officer", "%ACCOUNT", "ACCOUNT.OFFICER", None), ("Account Opening Date", None, None, None, "Not returned"), ("Account Status", None, None, None, "Not returned"),
	("Dormancy Status", None, None, None, "Not returned"), ("Posting Restriction", "posting_restrict", "%ACCOUNT", "POSTING.RESTRICT", "Meaning of codes unverified"),
	("Limit Reference", "limit_ref", "%ACCOUNT", "LIMIT.REF", None), ("Interest Booking", "int_booking", "%ACCOUNT", "INT.NO.BOOKING", "Meaning unverified"),
	("Position Type", None, None, None, "Not returned"), ("Online Actual Balance", "__balance", "%ACCOUNT", "ONLINE.ACTUAL.BAL", "Column returned; accounting meaning, sign and date unverified"),
	("Available Balance", None, None, None, "Not returned"), ("Working Balance", None, None, None, "Not returned"), ("Last Transaction Date", None, None, None, "Not returned")]
STATEMENT_FIELDS = [("Statement Entry ID", "entry_id", "%STMT.ENTRY", "@ID", None), ("Account Number", "account_number", "%STMT.ENTRY", "ACCOUNT.NUMBER", None),
	("Customer Number", None, None, None, "Not returned"), ("Transaction Reference", "trans_reference", "%STMT.ENTRY", "TRANS.REFERENCE", None),
	("Transaction Code", "transaction_code", "%STMT.ENTRY", "TRANSACTION.CODE", None), ("Currency", "currency", "%STMT.ENTRY", "CURRENCY", None),
	("Amount", "amount_fcy_raw", "%STMT.ENTRY", "AMOUNT.FCY", "Sign convention unverified"), ("Local Currency Amount", "amount_lcy_raw", "%STMT.ENTRY", "AMOUNT.LCY", "Sign convention unverified"),
	("Debit/Credit Direction", None, None, None, "Not returned (only the sign of the amount)"), ("Booking Date", None, None, None, "Not returned"), ("Value Date", "value_date_raw", "%STMT.ENTRY", "VALUE.DATE", None),
	("Processing Date", None, None, None, "Not returned"), ("Company", "t24_company", None, None, "Implicit filter"), ("Branch", None, None, None, "Not returned"),
	("Narrative", None, None, None, "Not returned / not requested"), ("Reversal Reference", None, None, None, "Not returned")]
CARD_FIELDS = [("Card Number (masked)", "masked_card", "%CARD.ISSUE", "@ID", "The id is the card number: stored only masked and hashed"), ("Card Type", "card_type", "%CARD.ISSUE", "@ID", "Prefix of the card id, checked against the card types"),
	("Card Status", "status_code", "%CARD.ISSUE", "CARD.STATUS", None), ("Account", "account_number", "%CARD.ISSUE", "ACCOUNT", None), ("Currency", "currency", "%CARD.ISSUE", "CURRENCY", None),
	("Card Holder Name", None, None, None, "Not returned"), ("Expiry Date", None, None, None, "Not returned"), ("Issue Date", None, None, None, "Not returned"), ("Card Limits", None, None, None, "Not returned")]
KYC_FIELDS = [("Date of birth", "date_of_birth", "CUST.BASIC.SCV.PVT", "Date of Birth", None), ("Age", "age", "CUST.BASIC.SCV.PVT", "Age", None), ("Gender", "gender", "CUST.BASIC.SCV.PVT", "Gender", None),
	("Marital status", "marital_status", "CUST.BASIC.SCV.PVT", "Maritial Status", None), ("Number of dependents", "dependents", "CUST.BASIC.SCV.PVT", "No of Dependents", None),
	("Street", "street", "CUSTOMER.ADDRESS.SCV", "Street", None), ("Building name", "building_name", "CUSTOMER.ADDRESS.SCV", "Building Name", None), ("Building number", "building_number", "CUSTOMER.ADDRESS.SCV", "Building No", None),
	("Town / city", "city", "CUSTOMER.ADDRESS.SCV", "Town/City", None), ("Post code", "post_code", "CUSTOMER.ADDRESS.SCV", "Post Code", None), ("PO box", "po_box", "CUSTOMER.ADDRESS.SCV", "POBox No", None),
	("Country", "country", "CUSTOMER.ADDRESS.SCV", "Country", None), ("Residence phone", "residence_phone", "CUSTOMER.ADDRESS.SCV", "Residence Phone No", None), ("Office phone", "office_phone", "CUSTOMER.ADDRESS.SCV", "Office Phone No", None),
	("Mobile", "mobile", "CUSTOMER.ADDRESS.SCV", "Mobile Number", None), ("Email", "email", "CUSTOMER.ADDRESS.SCV", "Email", None), ("Preferred channel", "preferred_channel", "CUSTOMER.ADDRESS.SCV", "Preferred Channel", None),
	("Communication type", "communication_type", "CUSTOMER.ADDRESS.SCV", "Communication Type", None)]
UNVERIFIED_MEANING = {"Sector", "Industry", "Nationality", "Country of Residence", "Account Officer", "Posting Restriction", "Interest Booking", "Online Actual Balance", "Amount", "Local Currency Amount"}


def _norm(s):
	return re.sub(r"[^a-z0-9]+", "_", (s or "").lower()).strip("_")


def returned_columns():
	"""Normalised column names actually returned, per enquiry, from the stored data-source verification records."""
	out = {}
	for r in frappe.get_all("T24 Data Source", filters={"success": 1}, fields=["enquiry", "columns"]):
		for c in (r.columns or "").split(", "):
			if c:
				name = c.split(" ")[0]
				label = c[c.find("(") + 1:-1] if "(" in c else ""
				out.setdefault(r.enquiry, set()).update({_norm(name), _norm(label)} - {""})
	return out


def has_column(cols, enq, spec):
	s = _norm(spec)
	return any(k == s or k.startswith(s + "_") for k in cols.get(enq, set()))


def _count(doctype, field, connection=None):
	flt = {"connection": connection} if connection else {}
	total = frappe.db.count(doctype, flt)
	if field == "__docs":
		return total, len({d.customer_id for d in frappe.get_all("T24 Customer Document", filters=flt, fields=["customer_id"])})
	if field == "__balance":
		return total, frappe.db.count("T24 Balance Observation", dict(flt, value_raw=["is", "set"]))
	filled = frappe.db.count(doctype, dict(flt, **{field: ["is", "set"]}))
	return total, filled


def completeness(connection=None):
	cols = returned_columns()
	out = []
	for entity, doctype, spec in (("Customer", "T24 Customer", CUSTOMER_FIELDS), ("Account", "T24 Account", ACCOUNT_FIELDS), ("Statement Entry", "T24 Statement Entry", STATEMENT_FIELDS), ("Card", "T24 Card", CARD_FIELDS), ("KYC Profile", "T24 Customer KYC Profile", KYC_FIELDS)):
		for label, field, enq, col, note in spec:
			total, filled = _count(doctype, field, connection) if field else (frappe.db.count(doctype, {"connection": connection} if connection else {}), 0)
			if not enq:
				status = "Restricted" if note and note.startswith("Restricted") else ("Verified and available" if field and filled else "Not returned by the enquiry")
				if field and not filled:
					status = "Not returned by the enquiry"
			elif enq not in cols:
				status = "Not yet extracted"
			elif not has_column(cols, enq, col):
				status = "Not returned by the enquiry"
			elif filled == 0:
				status = "Returned but empty"
			else:
				status = "Unverified meaning" if label in UNVERIFIED_MEANING else "Verified and available"
			out.append({"entity": entity, "field": label, "source": f"{enq or '-'}{' / ' + col if col else ''}", "records": total, "non_empty": filled,
				"completeness_percent": round(100.0 * filled / total, 1) if total and field else None, "status": status, "note": note or ""})
	return out


def relationship_stats(connection=None):
	flt = {"connection": connection} if connection else {}
	links = frappe.get_all("T24 Customer Account Link", filters=flt, fields=["customer_id", "account_id"])
	by_cust = {}
	for l in links:
		by_cust.setdefault(l.customer_id, set()).add(l.account_id)
	accounts = frappe.get_all("T24 Account", filters=flt, fields=["ownership_status"])
	queried = set()
	for s in frappe.get_all("T24 Data Source", filters={"enquiry": "%ACCOUNT", "success": 1, "criteria": ["like", "CUSTOMER:EQ=%"]}, fields=["criteria"]):
		m = re.fullmatch(r"CUSTOMER:EQ=(\w+)", s.criteria or "")
		if m:
			queried.add(m.group(1))
	customers = {c.customer_id for c in frappe.get_all("T24 Customer", filters=flt, fields=["customer_id"])}
	return {"customers_with_verified_accounts": len(by_cust), "customer_accounts": len({a for v in by_cust.values() for a in v}),
		"internal_accounts": sum(1 for a in accounts if a.ownership_status == "Verified Internal (no customer)"),
		"unresolved_ownership": sum(1 for a in accounts if a.ownership_status == "Unresolved"),
		"customers_with_multiple_accounts": sum(1 for v in by_cust.values() if len(v) > 1),
		"customers_queried_for_accounts": len(queried & customers),
		"customers_without_accounts_verified": len((queried & customers) - set(by_cust)),
		"customers_not_queried": len(customers - queried)}


def quality_issues(connection=None):
	flt = {"connection": connection} if connection else {}
	ccy = {r.ref_id for r in frappe.get_all("T24 Reference Data", filters={"ref_type": "Currency"}, fields=["ref_id"])}
	conn_company = frappe.db.get_value("T24 Connection Settings", connection, "company_id") if connection else None
	issues = []
	add = lambda name, n, detail, kind="check": issues.append({"issue": name, "count": n, "detail": detail, "kind": kind})
	acc = frappe.get_all("T24 Account", filters=flt, fields=["name", "account_number", "currency", "category_code", "t24_company", "ownership_status"])
	cust = frappe.get_all("T24 Customer", filters=flt, fields=["name", "customer_id", "t24_company"])
	dup_a = len(acc) - len({a.account_number for a in acc if a.account_number})
	add("Duplicate account references", dup_a, _("Same account reference stored more than once"))
	add("Duplicate customer numbers", len(cust) - len({c.customer_id for c in cust if c.customer_id}), _("Same customer number stored more than once"))
	add("Missing identifiers", sum(1 for a in acc if not a.account_number) + sum(1 for c in cust if not c.customer_id), _("Records without an account reference or customer number"))
	add("Unresolved account ownership", sum(1 for a in acc if a.ownership_status == "Unresolved"), _("Accounts with no authoritative customer or internal evidence"))
	add("Accounts without a category code", sum(1 for a in acc if not a.category_code), _("Category known only where a CATEGORY selection confirmed it"))
	add("Invalid currencies", sum(1 for a in acc if a.currency and ccy and a.currency not in ccy), _("Account currency not found in the %CURRENCY reference table") if ccy else _("Currency reference not loaded"))
	if conn_company:
		add("Inconsistent company references", sum(1 for a in acc if a.t24_company and a.t24_company != conn_company) + sum(1 for c in cust if c.t24_company and c.t24_company != conn_company), _("Record company differs from the connection profile company"))
	add("Unknown field semantics (balance observations)", frappe.db.count("T24 Balance Observation", dict(flt, meaning_verified=0)), _("Observations whose accounting meaning/sign/date is not verified"), "semantics")
	add("Statement entries with unverified sign convention", frappe.db.count("T24 Statement Entry", flt), _("Debit/credit convention not verified; original signs preserved"), "semantics")
	add("Failed or partial DWH synchronizations", frappe.db.count("T24 Sync Log", {"sync_type": ["like", "DWH%"], "status": ["in", ["Failed", "Partial"]]}), _("Synchronization runs that did not complete cleanly"))
	add("Truncated or stopped extractions", frappe.db.count("T24 Data Source", {"verification": "Failed"}) , _("Enquiries that failed or were stopped by a safety guard"))
	rels = relationship_stats(connection)
	add("Customers not queried for accounts", rels["customers_not_queried"], _("Customer account coverage incomplete: no 'no accounts' conclusion is possible"), "coverage")
	return issues


def overview(connection=None):
	flt = {"connection": connection} if connection else {}
	rels = relationship_stats(connection)
	ccy, cat, sector, nat = {}, {}, {}, {}
	for a in frappe.get_all("T24 Account", filters=flt, fields=["currency", "category_code", "product", "product_name"]):
		ccy[a.currency or "(empty)"] = ccy.get(a.currency or "(empty)", 0) + 1
		k = a.category_code or (f"{a.product} ({_('unverified as category')})" if a.product else "(empty)")
		cat[k] = cat.get(k, 0) + 1
	for c in frappe.get_all("T24 Customer", filters=flt, fields=["sector", "nationality"]):
		sector[c.sector or "(empty)"] = sector.get(c.sector or "(empty)", 0) + 1
		nat[c.nationality or "(empty)"] = nat.get(c.nationality or "(empty)", 0) + 1
	last = frappe.db.get_value("T24 Sync Log", {"sync_type": ["like", "DWH%"], "status": "Success"}, ["name", "sync_type", "end_time"], order_by="end_time desc", as_dict=True)
	comp = completeness(connection)
	missing = sum(1 for c in comp if c["status"] == "Not returned by the enquiry")
	return {"scope_note": _("All indicators describe the extracted sample, not the whole bank."),
		"customers": frappe.db.count("T24 Customer", flt), "accounts": frappe.db.count("T24 Account", flt), "categories": frappe.db.count("T24 Category", flt),
		"verified_relationships": frappe.db.count("T24 Customer Account Link", flt), "relationships": rels, "accounts_by_currency": ccy, "accounts_by_category": cat,
		"customers_by_sector": sector, "customers_by_nationality": nat, "statement_entries": frappe.db.count("T24 Statement Entry", flt),
		"balance_observations": frappe.db.count("T24 Balance Observation", flt), "balance_observations_with_value": frappe.db.count("T24 Balance Observation", dict(flt, value_raw=["is", "set"])),
		"reference_records": frappe.db.count("T24 Reference Data", flt), "fields_not_returned": missing, "fields_total": len(comp), "unresolved_relationships": rels["unresolved_ownership"],
		"last_successful_sync": last, "data_sources_tested": frappe.db.count("T24 Data Source"), "data_sources_verified": frappe.db.count("T24 Data Source", {"verification": ["in", ["Verified", "Verified with limits"]]})}
