"""Read-only extraction of T24 branches, financial reports, GL / balance sheet (RE.STAT.LINE.CONTENT), and branch accounts.

Every call uses T24Client.enquiry (ENQUIRY.SELECT, read-only), is throttled, size-guarded, and logged in
T24 Data Source and T24 Sync Log. Nothing here writes to T24 or creates ERPNext GL / Journal Entries.
"""
import re
import time

import frappe
from frappe.utils import now_datetime

from lbi_core_banking_integration.dwh import extract as dwh_extract
from lbi_core_banking_integration.t24 import parsers, sync
from lbi_core_banking_integration.t24.client import T24Client, T24Error

REPORT_TYPES = {
	"MBGL": "Balance Sheet / GL",
	"GLSHORT": "GL Summary",
	"IFRS9GL": "IFRS9 GL",
	"MBPL": "Profit and Loss",
	"IFRS9PL": "IFRS9 P&L",
}
DEFAULT_REPORTS = ("GLSHORT", "MBGL", "IFRS9GL", "MBPL", "IFRS9PL")
CONSOL_COMPANY_RE = re.compile(r"([A-Z]{2}\d{7})$")
CCY_RE = re.compile(r"^[A-Z]{3}$")
CAT_RE = re.compile(r"^\d{4,5}$")


def parse_t24_amount(value) -> str | None:
	"""Convert T24 formatted numbers including trailing minus (e.g. '86,037.69-') to canonical decimal text."""
	from decimal import Decimal, InvalidOperation

	s = (value or "").strip().replace(",", "")
	if not s:
		return None
	if s.endswith("-"):
		s = "-" + s[:-1].strip()
	elif s.endswith("+"):
		s = s[:-1].strip()
	try:
		return str(Decimal(s))
	except InvalidOperation:
		return None


def parse_consol_key(key: str | None) -> dict:
	"""Extract module prefix, currency, category code, and trailing T24 company/branch from a CRF consol key."""
	k = (key or "").strip()
	if not k:
		return {"prefix": None, "currency": None, "category": None, "company": None}
	m_co = CONSOL_COMPANY_RE.search(k)
	company = m_co.group(1) if m_co else None
	parts = [p for p in k.split(".") if p]
	prefix = parts[0] if parts else None
	ccy = next((p for p in parts[1:5] if CCY_RE.fullmatch(p)), None)
	cat = next((p for p in parts[1:6] if CAT_RE.fullmatch(p)), None)
	return {"prefix": prefix, "currency": ccy, "category": cat, "company": company}


def parse_re_stat_line_content(raw_text: str, default_report: str | None = None, default_company: str | None = None) -> list[dict]:
	"""Parse T24 RE.STAT.LINE.CONTENT OFS response into structured line total and consol-key entries."""
	text = (raw_text or "").strip()
	if not text or "No records were found" in text[:600]:
		return []
	m = parsers.COLHDR.search(text)
	rest = text[m.end():] if m else text
	groups = [[v.strip() for v in re.findall(r'"([^"]*)"', g)] for g in re.findall(r'"[^"]*"(?:\t"[^"]*")*', rest)]
	lines: list[dict] = []
	current = None

	for g in groups:
		if len(g) == 7 and g[0]:
			raw_id = g[0]
			report_head = raw_id.split(".")[0].strip() or default_report or ""
			desc_raw = g[1]
			m_line = re.match(r"^(\d{3,6})\s*(.*)$", desc_raw)
			if m_line:
				line_no = m_line.group(1)
				line_desc = m_line.group(2).strip() or desc_raw
			else:
				parts = raw_id.split(".")
				line_no = parts[1].strip() if len(parts) > 1 else raw_id
				line_desc = desc_raw
			current = {
				"report_head": report_head,
				"line_no": line_no,
				"line_code": f"{report_head}.{line_no}" if report_head else line_no,
				"line_description": line_desc,
				"entries": [],
				"total_raw": None,
				"total": None,
			}
			lines.append(current)
			if g[2]:
				current["entries"].append(_entry_dict(g))
		elif len(g) == 7 and not g[0] and current is not None and g[2]:
			current["entries"].append(_entry_dict(g))
		elif len(g) == 2 and g[0] == "Total Balance" and current is not None:
			current["total_raw"] = g[1] or None
			current["total"] = parse_t24_amount(g[1])

	out: list[dict] = []
	for ln in lines:
		branch = default_company
		for e in ln["entries"]:
			if e["company"]:
				branch = e["company"]
				break
		out.append({
			"report_head": ln["report_head"],
			"line_no": ln["line_no"],
			"line_code": ln["line_code"],
			"line_description": ln["line_description"],
			"t24_company": branch,
			"is_line_total": 1,
			"seq": 0,
			"consol_key": None,
			"consol_prefix": None,
			"category_code": None,
			"balance_type": None,
			"currency": None,
			"foreign_balance_raw": None,
			"foreign_balance": None,
			"local_balance_raw": None,
			"local_balance": None,
			"line_total_raw": ln["total_raw"],
			"line_total": ln["total"],
		})
		for idx, e in enumerate(ln["entries"], start=1):
			out.append({
				"report_head": ln["report_head"],
				"line_no": ln["line_no"],
				"line_code": ln["line_code"],
				"line_description": ln["line_description"],
				"t24_company": e["company"] or branch,
				"is_line_total": 0,
				"seq": idx,
				"consol_key": e["consol_key"],
				"consol_prefix": e["prefix"],
				"category_code": e["category"],
				"balance_type": e["balance_type"],
				"currency": e["currency"],
				"foreign_balance_raw": e["ccy_bal_raw"],
				"foreign_balance": e["ccy_bal"],
				"local_balance_raw": e["local_bal_raw"],
				"local_balance": e["local_bal"],
				"line_total_raw": ln["total_raw"],
				"line_total": ln["total"],
			})
	return out


def _entry_dict(g: list[str]) -> dict:
	ck = parse_consol_key(g[2])
	return {
		"consol_key": g[2],
		"balance_type": g[3] or None,
		"ccy_bal_raw": g[4] or None,
		"ccy_bal": parse_t24_amount(g[4]),
		"currency": g[5] or ck["currency"],
		"local_bal_raw": g[6] or None,
		"local_bal": parse_t24_amount(g[6]),
		"prefix": ck["prefix"],
		"category": ck["category"],
		"company": ck["company"],
	}


def _branch_client(connection: str, branch_code: str) -> T24Client:
	"""Return a read-only client scoped to a specific T24 branch coCode without mutating saved settings."""
	settings = frappe.get_doc("T24 Connection Settings", connection)
	copy_s = frappe._dict(settings.as_dict())
	copy_s.password = settings.get_password("password", raise_exception=False)
	copy_s.get_password = settings.get_password
	copy_s.company_id = branch_code
	from lbi_core_banking_integration.connectors import create_client

	return create_client(copy_s)


def _call_raw(run: dwh_extract.Run, enquiry: str, criteria: str | None = None, group: str = "Balance", limitations: str | None = None, client=None) -> str:
	"""Execute a single read-only enquiry call, guard its size, and record a T24 Data Source row."""
	if run.calls and run.throttle:
		time.sleep(run.throttle)
	run.calls += 1
	t0 = time.time()
	cl = client or run.client
	rec = {"enquiry": enquiry, "criteria": criteria, "source_group": group, "success": 0, "records_returned": 0, "limitations": limitations or ""}
	try:
		text = cl.enquiry(enquiry, criteria)
		rec["response_chars"] = len(text)
		if len(text) > dwh_extract.MAX_RESPONSE_CHARS:
			rec.update(verification="Failed", error=f"Response larger than {dwh_extract.MAX_RESPONSE_CHARS} characters.")
			raise dwh_extract.StopExtraction(rec["error"])
		rec.update(success=1, verification="Verified with limits" if limitations else "Verified")
		run.failures = 0
		return text
	except dwh_extract.StopExtraction:
		raise
	except T24Error as e:
		msg = str(e)[:300]
		if "MISSING ENQUIRY" in msg.upper():
			rec.update(error=msg, verification="Not available")
			return ""
		rec.update(error=msg, verification="Failed")
		run.failures += 1
		run.errors.append(f"{enquiry} ({criteria}): {msg}")
		if re.search(r"authent|password|security|sign.?on|violation|user", msg, re.I) or run.failures >= dwh_extract.MAX_CONSECUTIVE_FAILURES:
			raise dwh_extract.StopExtraction(msg)
		return ""
	finally:
		rec["duration_seconds"] = round(time.time() - t0, 2)
		run.sources.append(rec)


def extract_branches(run: dwh_extract.Run) -> tuple[list[str], dict[str, str]]:
	"""Discover active T24 branches via COMPANY.BRANCH.LIST and %COMPANY reference data."""
	dwh_extract.extract_reference(run, types=("Company",))
	names = {
		r.ref_id: r.description
		for r in frappe.get_all("T24 Reference Data", filters={"connection": run.connection, "ref_type": "Company"}, fields=["ref_id", "description"])
		if r.ref_id
	}
	rows = run.call("COMPANY.BRANCH.LIST", None, "Reference Data", limitations="Lists active Model Bank accounting books/branches.")
	src = run.sources[-1]
	branches = []
	for r in rows:
		bid = dwh_extract._first(r, "id")
		if bid and bid not in branches:
			branches.append(bid)
			key = f"{run.connection}::{run.company}::Branch::{bid}"
			dwh_extract._upsert_doc("T24 Reference Data", "ref_key", key, {
				"ref_key": key, "ref_type": "Branch", "ref_id": bid,
				"description": names.get(bid) or bid,
				**{k: v for k, v in run.lineage("COMPANY.BRANCH.LIST", None, "Verified").items() if k != "retrieved_on"},
			})
	run.record_source(src, len(branches), 0, 0)
	if not branches:
		branches = [run.company]
	return branches, names


def extract_financial_reports(run: dwh_extract.Run, report_heads=DEFAULT_REPORTS) -> dict[str, str]:
	"""Populate T24 Financial Report (%RE.STAT.REPORT.HEAD) and T24 Report Line (%RE.STAT.REP.LINE)."""
	rows = run.call("%RE.STAT.REPORT.HEAD", None, "Reference Data", limitations="Financial report definitions; multi-value column rows share the preceding report id.")
	src = run.sources[-1]
	imp = upd = skp = 0
	cur_id = None
	for r in rows:
		rid = dwh_extract._first(r, "id")
		if not rid:
			skp += 1
			continue
		cur_id = rid
		key = sync.make_key(run.connection, run.company, cur_id)
		desc = " / ".join(x for x in (dwh_extract._first(r, "split"), dwh_extract._first(r, "profit"), dwh_extract._first(r, "column_type")) if x)
		vals = {
			"t24_key": key, "connection": run.connection, "t24_company": run.company,
			"t24_record_id": cur_id, "report_code": cur_id, "description": desc or cur_id,
			"status": "Active", "last_synchronization": now_datetime(),
		}
		_, how = dwh_extract._upsert_doc("T24 Financial Report", "t24_key", key, vals)
		imp += how == "created"
		upd += how == "updated"
		skp += how == "unchanged"
		run.counts["retrieved"] += 1
	run.record_source(src, imp, upd, skp)

	line_types: dict[str, str] = {}
	for rh in report_heads:
		crit = f"@ID:LK={rh}..."
		lrows = run.call("%RE.STAT.REP.LINE", crit, "Reference Data", limitations="Report line schema; line descriptions are often populated on RE.STAT.LINE.CONTENT rather than DESC1.")
		lsrc = run.sources[-1]
		limp = lupd = lskp = 0
		for r in lrows:
			lid = dwh_extract._first(r, "id")
			if not lid:
				lskp += 1
				continue
			ktype = dwh_extract._first(r, "k_type", "type") or ""
			line_types[lid] = ktype
			key = sync.make_key(run.connection, run.company, lid)
			vals = {
				"t24_key": key, "connection": run.connection, "t24_company": run.company,
				"t24_record_id": lid, "line_code": dwh_extract._first(r, "line") or lid,
				"report_code": lid.split(".")[0], "description": dwh_extract._first(r, "desc1", "description") or lid,
				"status": ktype or None, "last_synchronization": now_datetime(),
			}
			_, how = dwh_extract._upsert_doc("T24 Report Line", "t24_key", key, vals)
			limp += how == "created"
			lupd += how == "updated"
			lskp += how == "unchanged"
			run.counts["retrieved"] += 1
		run.record_source(lsrc, limp, lupd, lskp)
	return line_types


def _gl_criteria_for(report_head: str, branch: str) -> list[str]:
	"""Split large reports (MBGL on GB0010001) by first digit so every response stays under MAX_RESPONSE_CHARS."""
	if report_head == "MBGL" and branch == "GB0010001":
		return [f"@ID:LK={report_head}.{d}...{branch}" for d in "0123456789"]
	return [f"@ID:LK={report_head}...{branch}"]


def extract_gl_balances(run: dwh_extract.Run, branches: list[str], branch_names: dict[str, str],
		report_heads=DEFAULT_REPORTS, line_types: dict[str, str] | None = None) -> dict[str, int]:
	"""Extract live GL, Balance Sheet, and P&L line totals and consol-key entries into T24 GL Balance."""
	line_types = line_types or {}
	stats = {"created": 0, "updated": 0, "unchanged": 0, "lines": 0}
	for branch in branches:
		bname = branch_names.get(branch) or branch
		for rh in report_heads:
			for crit in _gl_criteria_for(rh, branch):
				raw = _call_raw(
					run, "RE.STAT.LINE.CONTENT", crit, group="Balance",
					limitations="T24 CRF reporting lines (RE.STAT.LINE.CONTENT); negative indicates debit/asset convention in Model Bank.",
				)
				src = run.sources[-1]
				if not raw:
					continue
				parsed = parse_re_stat_line_content(raw, default_report=rh, default_company=branch)
				src["records_returned"] = len(parsed)
				imp = upd = skp = 0
				for row in parsed:
					co = row["t24_company"] or branch
					gl_key = f"{run.connection}::{co}::{row['report_head']}::{row['line_no']}::{row['seq']}"
					vals = {
						**run.lineage("RE.STAT.LINE.CONTENT", crit, "Verified"),
						"gl_key": gl_key,
						"connection": run.connection,
						"t24_company": co,
						"branch_name": branch_names.get(co) or bname,
						"report_head": row["report_head"],
						"report_type": REPORT_TYPES.get(row["report_head"], "Other"),
						"line_no": row["line_no"],
						"line_code": row["line_code"],
						"line_description": row["line_description"],
						"line_type": line_types.get(row["line_code"]),
						"is_line_total": row["is_line_total"],
						"consol_key": row["consol_key"],
						"consol_prefix": row["consol_prefix"],
						"category_code": row["category_code"],
						"balance_type": row["balance_type"],
						"currency": row["currency"],
						"foreign_balance_raw": row["foreign_balance_raw"],
						"foreign_balance": row["foreign_balance"],
						"local_balance_raw": row["local_balance_raw"],
						"local_balance": row["local_balance"],
						"line_total_raw": row["line_total_raw"],
						"line_total": row["line_total"],
					}
					_, how = dwh_extract._upsert_doc("T24 GL Balance", "gl_key", gl_key, {k: v for k, v in vals.items() if k != "retrieved_on"})
					frappe.db.set_value("T24 GL Balance", gl_key, "retrieved_on", now_datetime(), update_modified=False)
					# Also enrich T24 Report Line description/content when available
					if row["is_line_total"]:
						stats["lines"] += 1
						rl_key = sync.make_key(run.connection, run.company, row["line_code"])
						if frappe.db.exists("T24 Report Line", rl_key):
							frappe.db.set_value("T24 Report Line", rl_key, {
								"description": row["line_description"],
								"line_content": f"{co}: {row['line_total_raw'] or ''}".strip(),
							}, update_modified=False)
					run.counts["retrieved"] += 1
					imp += how == "created"
					upd += how == "updated"
					skp += how == "unchanged"
				stats["created"] += imp
				stats["updated"] += upd
				stats["unchanged"] += skp
				run.counts["created"] += imp
				run.counts["updated"] += upd
				run.record_source(src, imp, upd, skp)
	return stats


def extract_branch_accounts(run: dwh_extract.Run, branch: str) -> int:
	"""Fetch accounts and ONLINE.ACTUAL.BAL observations for a specific T24 branch (e.g. GB0010005)."""
	cl = run.client if branch == run.company else _branch_client(run.connection, branch)
	raw = _call_raw(run, "%ACCOUNT", "@ID:LK=...", group="Account",
		limitations=f"Scoped to T24 coCode={branch}; captures account balances for branch {branch}.", client=cl)
	src = run.sources[-1]
	if not raw:
		return 0
	rows = parsers.parse_enquiry_response(raw)
	src["records_returned"] = len(rows)
	imp = upd = skp = 0
	orig_company = run.company
	run.company = branch
	try:
		for r in rows:
			aid = dwh_extract._first(r, "id", "account_id")
			if not aid:
				skp += 1
				continue
			cat = dwh_extract._first(r, "product")
			# Internal accounts in T24 use CCY+CATEGORY+... ids (e.g. USD1280000010007)
			ownership = "Verified Internal (no customer)" if re.match(r"^[A-Z]{3}\d{4,5}", aid) else "Unresolved"
			name, how = dwh_extract._store_account(run, r, f"@ID:LK=... (coCode={branch})", ownership, category_code=cat)
			if not name:
				skp += 1
				continue
			dwh_extract._balance(run, name, aid, r, f"@ID:LK=... (coCode={branch})")
			run.counts["retrieved"] += 1
			imp += how == "created"
			upd += how == "updated"
			skp += how == "unchanged"
	finally:
		run.company = orig_company
	run.counts["created"] += imp
	run.counts["updated"] += upd
	run.record_source(src, imp, upd, skp)
	return imp + upd + skp


def sync_gl_and_branches(connection: str = "T24 Model Bank Test", include_branch_accounts: bool = True) -> dict:
	"""Run a full read-only sync of T24 branches, financial reports, GL/balance sheet lines, and branch accounts."""
	run = dwh_extract.Run(connection, "DWH GL & Balances")
	fatal = None
	summary = {}
	try:
		branches, branch_names = extract_branches(run)
		line_types = extract_financial_reports(run)
		gl_stats = extract_gl_balances(run, branches, branch_names, line_types=line_types)
		branch_acct_counts = {}
		if include_branch_accounts:
			for b in branches:
				if b != run.company:
					branch_acct_counts[b] = extract_branch_accounts(run, b)
		summary = {
			"branches": branches,
			"branch_names": {b: branch_names.get(b, b) for b in branches},
			"gl_stats": gl_stats,
			"branch_accounts_fetched": branch_acct_counts,
		}
	except Exception as e:
		fatal = e
		raise
	finally:
		log_name = run.finish(fatal=fatal)
		frappe.db.commit()
		summary["sync_log"] = log_name
	return summary
