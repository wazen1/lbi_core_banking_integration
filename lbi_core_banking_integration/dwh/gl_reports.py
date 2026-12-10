"""GL, Financial Position (Balance Sheet / P&L), and Branches & Balances reports.

Read-only, permission-checked, company-isolated, bounded to REPORT_LIMIT rows.
"""
from decimal import Decimal, InvalidOperation

import frappe
from frappe import _

from lbi_core_banking_integration import financial_queue as fq
from lbi_core_banking_integration.dwh import reports as dwh_reports

REPORT_LIMIT = 2000


def _dec(val) -> Decimal | None:
	if val in (None, ""):
		return None
	try:
		return Decimal(str(val).strip())
	except InvalidOperation:
		return None


def _fmt_num(val: Decimal | None) -> float | None:
	return float(val) if val is not None else None


def _allowed_connections(f) -> list[str]:
	"""Connections linked to ERPNext companies the user is allowed to access."""
	conns = []
	for comp in fq.allowed_companies():
		conn = frappe.db.get_value("Company", comp, "t24_connection")
		if conn and conn not in conns:
			conns.append(conn)
	if f.get("connection"):
		return [c for c in conns if c == f["connection"]]
	return conns


def _branch_names(conns: list[str]) -> dict[str, str]:
	if not conns:
		return {}
	rows = frappe.get_all(
		"T24 Reference Data",
		filters={"connection": ["in", conns], "ref_type": ["in", ["Company", "Branch"]]},
		fields=["ref_id", "description"],
	)
	return {r.ref_id: r.description for r in rows if r.ref_id and r.description}


def _col(label, fieldname, fieldtype="Data", options=None, width=130):
	return {"label": _(label), "fieldname": fieldname, "fieldtype": fieldtype, "options": options, "width": width}


def _gl_filters(f, conns: list[str]) -> dict:
	flt = {"connection": ["in", conns or ["__none__"]]}
	if f.get("t24_company"):
		flt["t24_company"] = f["t24_company"].strip()
	if f.get("report_head"):
		flt["report_head"] = f["report_head"].strip()
	if f.get("currency"):
		flt["currency"] = f["currency"].strip()
	return flt


def _gl_summary_cards(conns: list[str], branch_filter: str | None = None) -> list[dict]:
	if not conns:
		return []
	flt = {"connection": ["in", conns], "is_line_total": 1, "report_head": "GLSHORT"}
	if branch_filter:
		flt["t24_company"] = branch_filter
	rows = frappe.get_all(
		"T24 GL Balance",
		filters=flt,
		fields=["t24_company", "branch_name", "line_no", "line_total"],
		order_by="t24_company, line_no",
	)
	cards = []
	for r in rows:
		if r.line_no not in ("0100", "1100"):
			continue
		val = _dec(r.line_total)
		if val is None:
			continue
		title = _("Net Assets / Liabilities") if r.line_no == "0100" else _("YTD P&L")
		cards.append({
			"label": f"{r.t24_company} ({r.branch_name or r.t24_company}) — {title}",
			"value": float(val),
			"indicator": "Blue" if r.line_no == "0100" else "Green",
			"datatype": "Float",
		})
	return cards


def financial_position_and_gl(filters=None):
	"""Script Report: T24 Financial Position and GL (MBGL, GLSHORT, IFRS9GL, MBPL, IFRS9PL)."""
	dwh_reports.access()
	f = dwh_reports._f(filters)
	conns = _allowed_connections(f)
	flt = _gl_filters(f, conns)
	detail_level = f.get("detail_level") or "All Rows"
	if detail_level == "Line Totals Only":
		flt["is_line_total"] = 1
	elif detail_level == "Consol Details Only":
		flt["is_line_total"] = 0

	recs = frappe.get_all(
		"T24 GL Balance",
		filters=flt,
		fields=[
			"t24_company", "branch_name", "report_head", "report_type", "line_no", "line_description",
			"line_type", "is_line_total", "consol_key", "consol_prefix", "category_code",
			"balance_type", "currency", "foreign_balance", "local_balance", "line_total", "retrieved_on",
		],
		order_by="t24_company, report_head, line_no, is_line_total desc, consol_key",
		limit=REPORT_LIMIT * 2,
	)

	non_zero = bool(int(f.get("non_zero_only"))) if f.get("non_zero_only") is not None else False
	rows = []
	for r in recs:
		fb = _dec(r.foreign_balance)
		lb = _dec(r.local_balance)
		lt = _dec(r.line_total)
		if non_zero:
			vals = [v for v in (fb, lb, lt) if v is not None]
			if not vals or all(v == 0 for v in vals):
				continue
		rows.append({
			"t24_company": r.t24_company,
			"branch_name": r.branch_name,
			"report_head": r.report_head,
			"report_type": r.report_type,
			"line_no": r.line_no,
			"line_description": r.line_description,
			"line_type": r.line_type,
			"row_kind": _("Line Total") if r.is_line_total else _("Consol Detail"),
			"consol_key": r.consol_key,
			"consol_prefix": r.consol_prefix,
			"category_code": r.category_code,
			"balance_type": r.balance_type,
			"currency": r.currency,
			"foreign_balance": _fmt_num(fb),
			"local_balance": _fmt_num(lb),
			"line_total": _fmt_num(lt) if r.is_line_total else None,
			"retrieved_on": r.retrieved_on,
		})

	truncated = len(rows) > REPORT_LIMIT
	rows = rows[:REPORT_LIMIT]
	msg = _("Live T24 GL & Financial Position from RE.STAT.LINE.CONTENT (T24 Model Bank convention: negative = debit/asset, positive = credit/liability). Showing {0} rows.").format(len(rows))
	if truncated:
		msg += " " + _("Truncated to {0} rows; narrow the filters to see more.").format(REPORT_LIMIT)

	cols = [
		_col("Branch Code", "t24_company", width=110),
		_col("Branch Name", "branch_name", width=160),
		_col("Report Head", "report_head", width=105),
		_col("Report Type", "report_type", width=140),
		_col("Line No", "line_no", width=80),
		_col("Line Description", "line_description", width=240),
		_col("Line Type", "line_type", width=80),
		_col("Row Kind", "row_kind", width=110),
		_col("Consol Key", "consol_key", width=270),
		_col("Module", "consol_prefix", width=75),
		_col("Category", "category_code", width=90),
		_col("Balance Type", "balance_type", width=100),
		_col("Currency", "currency", width=80),
		_col("Foreign Balance", "foreign_balance", "Float", width=140),
		_col("Local Balance", "local_balance", "Float", width=140),
		_col("Line Total (Local)", "line_total", "Float", width=145),
		_col("Retrieved On", "retrieved_on", "Datetime", width=150),
	]
	cards = _gl_summary_cards(conns, f.get("t24_company"))
	return cols, rows, msg, None, cards


def _latest_account_balances(conns: list[str], branch_filter: str | None = None, currency_filter: str | None = None) -> list[dict]:
	acc_flt = {"connection": ["in", conns or ["__none__"]]}
	if branch_filter:
		acc_flt["t24_company"] = branch_filter
	if currency_filter:
		acc_flt["currency"] = currency_filter
	accounts = frappe.get_all(
		"T24 Account",
		filters=acc_flt,
		fields=[
			"name", "t24_company", "account_number", "customer_cif", "ownership_status",
			"category_code", "product_name", "account_officer", "currency", "last_synchronization",
		],
		order_by="t24_company, currency, account_number",
		limit=REPORT_LIMIT * 2,
	)
	obs = frappe.get_all(
		"T24 Balance Observation",
		filters={"connection": ["in", conns or ["__none__"]]},
		fields=["account", "value", "value_raw", "retrieved_on"],
		order_by="retrieved_on desc, creation desc",
		limit=20000,
	)
	latest = {}
	for o in obs:
		if o.account and o.account not in latest:
			latest[o.account] = o
	bnames = _branch_names(conns)
	out = []
	for a in accounts:
		o = latest.get(a.name)
		val = _dec(o.value) if o else None
		out.append({
			"t24_company": a.t24_company,
			"branch_name": bnames.get(a.t24_company) or a.t24_company,
			"account_number": dwh_reports.mask_account(a.account_number),
			"customer_cif": dwh_reports.mask_customer_id(a.customer_cif),
			"ownership_status": a.ownership_status,
			"category_code": a.category_code,
			"product_name": a.product_name,
			"account_officer": a.account_officer,
			"currency": a.currency,
			"online_actual_bal": _fmt_num(val),
			"bal_raw": o.value_raw if o else None,
			"retrieved_on": o.retrieved_on if o else a.last_synchronization,
			"_bal_dec": val,
		})
	return out


def balances_and_branches(filters=None):
	"""Script Report: T24 Balances and Branches Report (Summary / Accounts / GL per branch)."""
	dwh_reports.access()
	f = dwh_reports._f(filters)
	conns = _allowed_connections(f)
	mode = f.get("view_mode") or "Summary by Branch & Currency"
	branch_flt = (f.get("t24_company") or "").strip() or None
	ccy_flt = (f.get("currency") or "").strip() or None
	cards = _gl_summary_cards(conns, branch_flt)

	if mode == "Account Balances by Branch":
		acc_rows = _latest_account_balances(conns, branch_flt, ccy_flt)[:REPORT_LIMIT]
		for r in acc_rows:
			r.pop("_bal_dec", None)
		cols = [
			_col("Branch Code", "t24_company", width=110),
			_col("Branch Name", "branch_name", width=165),
			_col("Account", "account_number", width=155),
			_col("Customer CIF", "customer_cif", width=115),
			_col("Ownership", "ownership_status", width=180),
			_col("Category", "category_code", width=90),
			_col("Product", "product_name", width=160),
			_col("Account Officer", "account_officer", width=135),
			_col("Currency", "currency", width=80),
			_col("Online Actual Balance", "online_actual_bal", "Float", width=160),
			_col("Retrieved On", "retrieved_on", "Datetime", width=150),
		]
		msg = _("Account balances per branch from %ACCOUNT (ONLINE.ACTUAL.BAL). Showing {0} accounts.").format(len(acc_rows))
		return cols, acc_rows, msg, None, cards

	if mode == "GL Balances by Branch":
		return financial_position_and_gl(f)

	# Default: Summary by Branch & Currency (combines Account Balances + GL Consol Balances)
	bnames = _branch_names(conns)
	acc_rows = _latest_account_balances(conns, branch_flt, ccy_flt)
	gl_report = (f.get("report_head") or "MBGL").strip()
	gl_flt = {"connection": ["in", conns or ["__none__"]], "is_line_total": 0, "report_head": gl_report}
	if branch_flt:
		gl_flt["t24_company"] = branch_flt
	if ccy_flt:
		gl_flt["currency"] = ccy_flt
	gl_rows = frappe.get_all(
		"T24 GL Balance",
		filters=gl_flt,
		fields=["t24_company", "branch_name", "currency", "foreign_balance", "local_balance"],
		limit=50000,
	)

	agg: dict[tuple[str, str], dict] = {}

	def bucket(co: str, ccy: str) -> dict:
		key = (co or "-", ccy or "-")
		if key not in agg:
			agg[key] = {
				"t24_company": key[0],
				"branch_name": bnames.get(key[0]) or key[0],
				"currency": key[1],
				"accounts_count": 0,
				"customer_accounts": 0,
				"internal_accounts": 0,
				"acct_bal_sum": Decimal(0),
				"acct_bal_seen": False,
				"gl_entries": 0,
				"gl_foreign_sum": Decimal(0),
				"gl_local_sum": Decimal(0),
				"gl_seen": False,
			}
		return agg[key]

	for a in acc_rows:
		b = bucket(a["t24_company"], a["currency"])
		b["accounts_count"] += 1
		if a["ownership_status"] == "Verified Customer":
			b["customer_accounts"] += 1
		elif "Internal" in (a["ownership_status"] or ""):
			b["internal_accounts"] += 1
		if a["_bal_dec"] is not None:
			b["acct_bal_sum"] += a["_bal_dec"]
			b["acct_bal_seen"] = True

	for g in gl_rows:
		b = bucket(g.t24_company, g.currency)
		b["gl_entries"] += 1
		fb = _dec(g.foreign_balance)
		lb = _dec(g.local_balance)
		if fb is not None:
			b["gl_foreign_sum"] += fb
			b["gl_seen"] = True
		if lb is not None:
			b["gl_local_sum"] += lb
			b["gl_seen"] = True

	rows = []
	for _k, v in sorted(agg.items(), key=lambda kv: (kv[0][0], -kv[1]["accounts_count"], kv[0][1])):
		rows.append({
			"t24_company": v["t24_company"],
			"branch_name": v["branch_name"],
			"currency": v["currency"],
			"accounts_count": v["accounts_count"],
			"customer_accounts": v["customer_accounts"],
			"internal_accounts": v["internal_accounts"],
			"account_net_balance": float(v["acct_bal_sum"]) if v["acct_bal_seen"] else None,
			"gl_consol_entries": v["gl_entries"],
			"gl_net_foreign": float(v["gl_foreign_sum"]) if v["gl_seen"] else None,
			"gl_net_local": float(v["gl_local_sum"]) if v["gl_seen"] else None,
		})

	cols = [
		_col("Branch Code", "t24_company", width=110),
		_col("Branch Name", "branch_name", width=170),
		_col("Currency", "currency", width=85),
		_col("Accounts", "accounts_count", "Int", width=95),
		_col("Customer Accounts", "customer_accounts", "Int", width=135),
		_col("Internal Accounts", "internal_accounts", "Int", width=130),
		_col("Accounts Net Balance (Online)", "account_net_balance", "Float", width=190),
		_col("GL Consol Entries", "gl_consol_entries", "Int", width=135),
		_col(f"GL Net Foreign ({gl_report})", "gl_net_foreign", "Float", width=180),
		_col(f"GL Net Local ({gl_report})", "gl_net_local", "Float", width=180),
	]
	msg = _("Combined branch summary across extracted T24 accounts (%ACCOUNT) and GL consol balances ({0} via RE.STAT.LINE.CONTENT).").format(gl_report)
	return cols, rows[:REPORT_LIMIT], msg, None, cards
