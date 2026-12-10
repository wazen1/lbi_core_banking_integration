"""Chart of Accounts Mapping: read helpers for the visual page plus thin wrappers around the existing
T24 Account Mapping DocType. All validation (currency, uniqueness, ambiguity, maker/checker) lives in the DocType;
nothing here creates ERPNext accounts or writes to T24."""
import re

import frappe
from frappe import _

VIEW_ROLES = ("System Manager", "T24 Integration Manager", "Accounts Manager", "Accounts User")
EXCLUDED_TYPES = ("Temporary", "Round Off")  # not mappable accounting accounts
MAPPING_FIELDS = ["name", "erpnext_company", "erpnext_account", "asset_category", "t24_target_type", "t24_account",
	"t24_category", "t24_company", "currency", "transaction_code", "direction", "position_type", "mapping_status",
	"validation_message", "verification_status", "approval_status", "owner", "last_changed_by", "modified"]
EDITABLE = ["asset_category", "t24_target_type", "t24_account", "t24_category", "t24_company", "currency",
	"transaction_code", "direction", "position_type", "notes"]


def _view():
	frappe.only_for(VIEW_ROLES)


def _mappings(company):
	rows = frappe.get_all("T24 Account Mapping", filters={"erpnext_company": company}, fields=MAPPING_FIELDS)
	for r in rows:
		r["t24_account_ref"] = frappe.db.get_value("T24 Account", r.t24_account, "t24_record_id") if r.t24_account else None
		r["t24_category_code"] = frappe.db.get_value("T24 Category", r.t24_category, "category_code") if r.t24_category else None
	return rows


def account_status(maps: list[dict]) -> str:
	"""One badge per account. Pending/Verified mappings are never reported as Approved."""
	if not maps:
		return "Unmapped"
	if any(m["mapping_status"] == "Invalid" for m in maps):
		return "Invalid"
	if all(m["approval_status"] == "Approved" for m in maps):
		return "Approved"
	if all(m["approval_status"] == "Rejected" for m in maps):
		return "Rejected"
	if any(m["verification_status"] == "Verified" for m in maps):
		return "Verified"
	return "Pending"


def _is_ambiguous(maps):
	by_dir = {}
	for m in maps:
		by_dir.setdefault(m["direction"] or "", set()).add(bool(m["asset_category"]))
	return any(len(v) > 1 for v in by_dir.values())


def _status(maps):
	if _is_ambiguous(maps):
		return "Ambiguous"
	return account_status(maps) if maps else "Unmapped"


def _currency_mismatch(m, acc_currency):
	return bool(m["currency"] and acc_currency and m["currency"] != acc_currency)


@frappe.whitelist()
def get_account_tree(company: str, account_type: str | None = None, classification: str | None = None,
		currency: str | None = None, mapping_status: str | None = None, asset_category: str | None = None):
	"""Flat list of the company's native chart (JS builds the tree). Filters apply to leaf accounts; their
	ancestors stay visible so the hierarchy is preserved."""
	_view()
	accounts = frappe.get_all("Account", filters={"company": company}, order_by="lft",
		fields=["name", "account_name", "account_number", "parent_account", "is_group", "root_type", "account_type",
			"account_currency", "disabled", "freeze_account"])
	maps = {}
	for m in _mappings(company):
		maps.setdefault(m.erpnext_account, []).append(m)
	by_name = {a.name: a for a in accounts}
	out, keep = [], set()
	for a in accounts:
		ms = maps.get(a.name, [])
		a["eligible"] = bool(not a.is_group and not a.disabled and a.account_type not in EXCLUDED_TYPES)
		a["mapping_status"] = _status(ms) if not a.is_group else None
		a["mappings"] = [dict(m, currency_mismatch=_currency_mismatch(m, a.account_currency)) for m in ms]
		if a.is_group:
			continue
		ok = ((not account_type or a.account_type == account_type) and (not classification or a.root_type == classification)
			and (not currency or a.account_currency == currency) and (not mapping_status or a.mapping_status == mapping_status)
			and (not asset_category or any(m["asset_category"] == asset_category for m in ms)))
		if ok:
			p = a.name
			while p and p not in keep:
				keep.add(p)
				p = by_name[p].parent_account if p in by_name else None
	filtered = any([account_type, classification, currency, mapping_status, asset_category])
	return [a for a in accounts if not filtered or a.name in keep]


@frappe.whitelist()
def get_stats(company: str, account_type: str | None = None, classification: str | None = None,
		currency: str | None = None, asset_category: str | None = None):
	_view()
	accounts = frappe.get_all("Account", filters={"company": company}, fields=["name", "is_group", "disabled", "account_type",
		"root_type", "account_currency"])
	maps = {}
	for m in _mappings(company):
		maps.setdefault(m.erpnext_account, []).append(m)
	leaves = [a for a in accounts if not a.is_group]
	elig = [a for a in leaves if not a.disabled and a.account_type not in EXCLUDED_TYPES
		and (not account_type or a.account_type == account_type) and (not classification or a.root_type == classification)
		and (not currency or a.account_currency == currency)
		and (not asset_category or any(m["asset_category"] == asset_category for m in maps.get(a.name, [])))]
	names = {a.name for a in elig}
	allm = [m for n in names for m in maps.get(n, [])]
	mapped = [a for a in elig if maps.get(a.name)]
	approved = [a for a in elig if maps.get(a.name) and _status(maps[a.name]) == "Approved"]
	n = len(elig)
	pct = lambda x: round(100.0 * x / n, 1) if n else 0.0
	return {"total_leaf_accounts": len(leaves), "eligible_accounts": n, "mapped_accounts": len(mapped),
		"unmapped_accounts": n - len(mapped), "verified_mappings": sum(m["verification_status"] == "Verified" for m in allm),
		"approved_mappings": sum(m["approval_status"] == "Approved" for m in allm),
		"pending_mappings": sum(m["approval_status"] == "Pending" for m in allm),
		"currency_mismatches": sum(_currency_mismatch(m, next((a.account_currency for a in elig if a.name == m.erpnext_account), None)) for m in allm),
		"ambiguous_accounts": sum(_is_ambiguous(maps[a.name]) for a in elig if maps.get(a.name)),
		"completion_percent": pct(len(approved)), "mapped_percent": pct(len(mapped))}


def _group_label(code):
	return (code or "")[:2] + "xxx"


VIEWS = ("all", "with_accounts", "with_mappings", "unmapped", "no_accounts")


def classify(cat, has_accounts: bool):
	"""Classification comes only from stored, verified evidence. Never from the numeric range."""
	if cat.get("classification") in ("Balance Sheet", "Profit and Loss"):
		return cat["classification"], cat.get("classification_source")
	if has_accounts:
		return "Internal Account category", _("T24 ACCOUNT records exist for this category")
	return "Unknown", _("No verified metadata")


def accounts_state(cat, n_local: int):
	"""Locally synchronised vs confirmed-none vs never asked."""
	if n_local:
		return "synchronized"
	if cat.get("accounts_checked_on"):
		return "confirmed_none" if not cat.get("accounts_found") else "not_synchronized"
	return "not_checked"


@frappe.whitelist()
def get_t24_directory(connection: str | None = None, search: str | None = None, view: str = "with_accounts",
		page: int = 1, page_size: int = 100):
	"""Paginated T24 category directory. The first-two-digit grouping is a LOCAL categorised view, not the T24 hierarchy."""
	_view()
	view = view if view in VIEWS else "with_accounts"
	page, page_size = max(int(page), 1), min(max(int(page_size), 10), 300)
	connection = connection or frappe.db.get_value("T24 Connection Settings", {}, "name")
	if not connection:
		return {"connection": None, "groups": [], "note": _("No connection profile."), "total_categories": 0}
	cats = frappe.get_all("T24 Category", filters={"connection": connection}, order_by="category_code",
		fields=["name", "category_code", "description", "t24_company", "currency", "last_synchronization", "classification",
			"classification_source", "accounts_checked_on", "accounts_found"])
	accs = frappe.get_all("T24 Account", filters={"connection": connection}, order_by="t24_record_id",
		fields=["name", "t24_record_id", "description", "currency", "t24_company", "category_code", "last_synchronization"])
	by_cat = {}
	for a in accs:
		by_cat.setdefault(a.category_code, []).append(a)
	by_acc, by_catmap = {}, {}
	for m in frappe.get_all("T24 Account Mapping", fields=["name", "t24_account", "t24_category", "approval_status"]):
		if m.t24_account:
			by_acc.setdefault(m.t24_account, []).append(m)
		if m.t24_category:
			by_catmap.setdefault(m.t24_category, []).append(m)
	q = (search or "").strip().lower()
	rows = []
	for c in cats:
		ca = by_cat.get(c.category_code, [])
		mapped = bool(by_catmap.get(c.name) or any(by_acc.get(a.name) for a in ca))
		ok = {"all": True, "with_accounts": bool(ca), "with_mappings": mapped, "unmapped": not mapped,
			"no_accounts": not ca}[view]
		if not ok:
			continue
		if q and not (q in (c.category_code or "").lower() or q in (c.description or "").lower()
				or any(q in (a.t24_record_id or "").lower() or q in (a.description or "").lower() for a in ca)):
			continue
		rows.append((c, ca))
	total = len(rows)
	part = rows[(page - 1) * page_size: page * page_size]
	groups = {}
	for c, ca in part:
		klass, src = classify(c, bool(ca))
		groups.setdefault(_group_label(c.category_code), []).append({
			"name": c.name, "category_code": c.category_code, "description": c.description, "t24_company": c.t24_company,
			"classification": klass, "classification_source": src, "accounts_state": accounts_state(c, len(ca)),
			"accounts_checked_on": c.accounts_checked_on,
			"mapping_status": _simple(by_catmap.get(c.name, [])),
			"accounts": [dict(a, mapping_status=_simple(by_acc.get(a.name, [])), mappings=[m.name for m in by_acc.get(a.name, [])]) for a in ca]})
	return {"connection": connection, "view": view, "page": page, "page_size": page_size, "total_matching": total,
		"pages": max((total + page_size - 1) // page_size, 1), "total_categories": len(cats), "total_accounts": len(accs),
		"shown": len(part),
		"note": _("Grouping by the first two digits of the category code is a local categorised view, not the official T24 reporting hierarchy."),
		"groups": [{"group": k, "categories": v} for k, v in groups.items()]}


def _simple(ms):
	if not ms:
		return "Unmapped"
	if all(m["approval_status"] == "Approved" for m in ms):
		return "Approved"
	return "Pending" if any(m["approval_status"] == "Pending" for m in ms) else ms[0]["approval_status"]


GENERIC = {"account", "asset", "expense", "income", "other", "general", "total"}
NATURE = {  # ERPNext account type -> (tokens the T24 wording must contain, tokens it must not contain)
	"Depreciation": ({"depreciation"}, {"provision"}),
	"Accumulated Depreciation": ({"depreciation", "provision"}, set()),
	"Fixed Asset": (set(), {"depreciation", "provision"}),
}


@frappe.whitelist()
def suggest_mappings(company: str, account: str, asset_category: str | None = None, connection: str | None = None):
	"""Explained suggestions after terminology normalisation (see t24.terminology). Never saved or approved.
	A suggestion needs >= 2 independent signals: name words, accounting nature, asset-category words, an approved mapping of a
	similar account elsewhere. Currency and numeric ranges are never evidence."""
	_view()
	from lbi_core_banking_integration.t24 import terminology as T

	a = frappe.db.get_value("Account", account, ["account_name", "account_type", "root_type", "account_currency", "is_group", "company"], as_dict=True)
	if not a or a.company != company or a.is_group:
		frappe.throw(_("Select a leaf account of the chosen company."))
	connection = connection or frappe.db.get_value("T24 Connection Settings", {}, "name")
	terms = T.load_terms()
	tk = lambda text: T.token_set(text, terms) - GENERIC
	name_t, cat_t = tk(a.account_name), tk(asset_category)
	need, forbid = NATURE.get(a.account_type, (set(), set()))
	pl = a.root_type in ("Income", "Expense")
	cats = frappe.get_all("T24 Category", filters={"connection": connection},
		fields=["name", "category_code", "description", "classification", "classification_source"])
	with_acc = {x for x in frappe.get_all("T24 Account", filters={"connection": connection}, pluck="category_code")}
	by_code = {c.category_code: c for c in cats}
	cands = []
	if pl:
		cands = [{"kind": "P&L Category", "cat": c, "ref": None, "currency": None} for c in cats
			if c.category_code not in with_acc and c.classification != "Balance Sheet"]
	else:
		for t in frappe.get_all("T24 Account", filters={"connection": connection}, fields=["name", "t24_record_id", "currency", "category_code"]):
			if by_code.get(t.category_code):
				cands.append({"kind": "Internal Account", "cat": by_code[t.category_code], "ref": t.t24_record_id, "currency": t.currency, "account": t.name})
	approved = frappe.get_all("T24 Account Mapping", filters={"approval_status": "Approved", "erpnext_company": ["!=", company]},
		fields=["t24_account", "t24_category", "erpnext_account"])
	ver_targets = {(v.t24_account or v.t24_category) for v in approved
		if tk(frappe.db.get_value("Account", v.erpnext_account, "account_name")) & name_t}
	out = []
	for c in cands:
		full = T.token_set(c["cat"].description, terms)
		d = full - GENERIC
		if forbid & full or (need and not need <= full):
			continue  # wrong accounting nature: dropped, not scored
		signals = []
		if name_t & d:
			signals.append(_("Account name matches the T24 description after normalisation ({0}).").format(", ".join(sorted(name_t & d))))
		if need:
			signals.append(_("Accounting nature ({0}) is expressed by the T24 description ({1}).").format(a.account_type, ", ".join(sorted(need))))
		if cat_t and cat_t & d:
			signals.append(_("Asset Category words match the T24 description ({0}).").format(", ".join(sorted(cat_t & d))))
		if (c.get("account") or c["cat"].name) in ver_targets:
			signals.append(_("A similar account in another company has an approved mapping to this target."))
		if len(signals) < 2:
			continue
		klass, src = classify(c["cat"], c["kind"] == "Internal Account")
		note = None
		if c["currency"] and a.account_currency and c["currency"] != a.account_currency:
			note = _("Currency differs: ERPNext {0} vs T24 {1}; the mapping would be Invalid.").format(a.account_currency, c["currency"])
		out.append({"t24_target_type": c["kind"], "t24_category": c["cat"].name, "category_code": c["cat"].category_code,
			"category_description": c["cat"].description, "t24_account": c.get("account"), "account_reference": c["ref"],
			"currency": c["currency"], "signals": signals, "score": len(signals), "overlap": len((name_t | cat_t) & d),
			"classification": klass, "currency_note": note,
			"classification_note": _("Classification unverified: confirm the category is a P&L category in T24.") if klass == "Unknown" else None,
			"status": "Suggested, unverified", "reason": " ".join(str(s) for s in signals)})
	out.sort(key=lambda r: (-r["score"], -r["overlap"], r["category_code"], r["account_reference"] or ""))
	return out[:20]


# ---- thin wrappers over the existing DocType (permissions and validation are enforced there) ----
@frappe.whitelist()
def save_mapping(values: str | dict, name: str | None = None):
	values = frappe.parse_json(values)
	vals = {k: v for k, v in values.items() if k in EDITABLE or k in ("erpnext_company", "erpnext_account")}
	if name:
		doc = frappe.get_doc("T24 Account Mapping", name)
		doc.update({k: v for k, v in vals.items() if k in EDITABLE})
		doc.save()
	else:
		doc = frappe.get_doc(dict(vals, doctype="T24 Account Mapping")).insert()
	return {k: doc.get(k) for k in ("name", "mapping_status", "validation_message", "verification_status", "approval_status")}


@frappe.whitelist()
def remove_mapping(name: str):
	frappe.delete_doc("T24 Account Mapping", name)
	return True


@frappe.whitelist()
def review_mapping(name: str, action: str):
	if action not in ("verify", "approve", "reject"):
		frappe.throw(_("Unknown action."))
	doc = frappe.get_doc("T24 Account Mapping", name)
	getattr(doc, action)()
	return {"verification_status": doc.verification_status, "approval_status": doc.approval_status}


@frappe.whitelist()
def get_account_summary(account: str):
	"""For the native Account form section."""
	_view()
	acc = frappe.db.get_value("Account", account, ["company", "account_currency"], as_dict=True)
	if not acc:
		return {"mappings": []}
	ms = frappe.get_all("T24 Account Mapping", filters={"erpnext_account": account}, fields=MAPPING_FIELDS)
	for m in ms:
		ta = frappe.db.get_value("T24 Account", m.t24_account, ["t24_record_id", "last_synchronization", "description", "currency"], as_dict=True) if m.t24_account else None
		m["t24_account_ref"] = ta and ta.t24_record_id
		m["t24_description"] = (ta and ta.description) or (frappe.db.get_value("T24 Category", m.t24_category, "description") if m.t24_category else None)
		m["t24_currency"] = (ta and ta.currency) or m.currency
		m["category_code"] = frappe.db.get_value("T24 Category", m.t24_category, "category_code") if m.t24_category else None
		m["last_synchronization"] = (ta and ta.last_synchronization) or (frappe.db.get_value("T24 Category", m.t24_category, "last_synchronization") if m.t24_category else None)
	return {"company": acc.company, "status": _status(ms), "mappings": ms}
