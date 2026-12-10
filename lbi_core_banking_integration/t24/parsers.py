"""Parsing of T24 responses. No network, no frappe: unit-testable.

NOTE: the enquiry response layout handled here follows the documented OFS
ENQUIRY.SELECT output (quoted values, optional header line with ``label::...``
tokens). It has NOT been validated against a live T24 instance in this
environment; use "Preview Source" on the connection to confirm and adjust the
column mapping if needed.
"""
import json
import re

COLHDR = re.compile(r'(?:^|,)([^",]*::[^",]*(?:/[^",]*)*),')

KNOWN_LABELS = [
	"Client", "Customer", "Full Name", "Gender", "No of Dependents", "Date of Birth", "Age", "Target",
	"Maritial Status", "Residence", "Nationality", "Sector", "Client Status", "Client Since", "Account Officer",
	"Address Country", "Address Type", "Address Purpose", "Building Name", "Building No", "Street", "Flat No",
	"Address", "Town/City", "Post Code", "POBox No", "Country Subdivision", "Country", "Address Validated",
	"Secure Message", "Name", "Residence Phone No", "Office Phone No", "Mobile Number", "Fax", "Email",
	"Communication Type", "Preferred Channel", "Confidential Y/N ?", "Internet Banking ?", "Mobile Banking ?",
]

ERROR_MARKERS = ("SECURITY VIOLATION", "/-1/", "INVALID", "NO FILE", "MISSING", "UNKNOWN ENQUIRY")


def normalize(key: str) -> str:
	return re.sub(r"[^a-z0-9]+", "_", str(key).strip().lower()).strip("_")


def looks_like_error(text: str) -> bool:
	head = (text or "").strip()[:400].upper()
	return head.startswith("-1") or any(m in head for m in ERROR_MARKERS)


def parse_enquiry_response(text: str, known_labels=None) -> list[dict]:
	"""Return a list of dict rows. Keys are header names when a header is present, else column indexes (int)."""
	text = (text or "").strip()
	if not text:
		return []
	if "No records were found" in text[:600]:
		return []
	if text[0] in "[{":
		return parse_json_rows(json.loads(text))

	m = COLHDR.search(text)
	if m:
		return parse_ofs_enquiry(text, m)
	if '"\t"' in text:
		return parse_label_value(text, known_labels)

	lines = [ln for ln in re.split(r"\r?\n", text) if ln.strip()]
	rows_tokens = []
	for ln in lines:
		toks = re.findall(r'"((?:[^"]|"")*)"', ln)
		if not toks:
			toks = [t.strip() for t in re.split(r"\t|,", ln)]
		rows_tokens.append([t.replace('""', '"') for t in toks])
	if not rows_tokens:
		return []

	header = None
	first = rows_tokens[0]
	if any("::" in t for t in first):
		header = [[normalize(x) for x in t.split("::") if normalize(x)] or [str(i)] for i, t in enumerate(first)]
		rows_tokens = rows_tokens[1:]
	out = []
	for toks in rows_tokens:
		row = {i: v.strip() for i, v in enumerate(toks)}
		if header:
			for i, v in enumerate(toks):
				for h in header[i] if i < len(header) else []:
					row[h] = v.strip()
		out.append(row)
	return out


def parse_json_rows(data) -> list[dict]:
	if isinstance(data, dict):
		for key in ("body", "data", "records", "rows", "result", "results"):
			if isinstance(data.get(key), list):
				data = data[key]
				break
		else:
			data = [data]
	rows = []
	for item in data:
		if isinstance(item, dict):
			rows.append({normalize(k): v for k, v in item.items()} | {"__raw_keys": list(item)})
	return rows


def pick(row: dict, spec) -> str | None:
	"""Look up a value by header name (normalized) or integer index."""
	if spec is None:
		return None
	if isinstance(spec, int) or (isinstance(spec, str) and spec.isdigit()):
		v = row.get(int(spec))
	else:
		v = row.get(normalize(spec))
	return None if v is None else str(v).strip()


def map_row(row: dict, fields: list[str], colmap: dict | None, id_field: str = "t24_record_id") -> dict:
	"""Map a raw row to doctype fields.

	Per field: explicit mapping > header whose normalized name equals the field name.
	The record id falls back to header id/@id or the first column.
	"""
	colmap = colmap or {}
	out = {}
	for f in fields:
		if f in colmap and colmap[f] is None:
			continue  # explicitly not mapped
		v = pick(row, colmap[f]) if f in colmap else row.get(normalize(f))
		if v not in (None, ""):
			out[f] = str(v).strip()
	if id_field not in out:
		for cand in ("id", "record_id", "t24_record_id"):
			if row.get(cand) not in (None, ""):
				out[id_field] = str(row[cand]).strip()
				break
		else:
			if row.get(0) not in (None, ""):
				out[id_field] = str(row[0]).strip()
	return out


def parse_ofs_enquiry(text: str, m=None) -> list[dict]:
	"""Tabular OFS enquiry layout observed on T24 R22:

	``[HEADER="..."/...,]@ID::Label/FIELD::Label,...,"  1000"<TAB>"Desc",...``
	A column-header segment (``KEY::Label`` items joined by "/"), then quoted values. Normally each
	record is one TAB-joined group; HEADER= variants add title tokens and put the id in its own group,
	in which case the record is the first token plus the last (ncols-1) tokens (single record only).
	"""
	m = m or COLHDR.search(text)
	if not m:
		return []
	cols = [c for c in m.group(1).split("/") if c.strip()]
	header = []
	for i, c in enumerate(cols):
		keys = [normalize(x) for x in c.split("::") if normalize(x)]
		if c.strip().startswith("@ID"):
			keys = ["id"] + [k for k in keys if k != "id"]
		header.append(keys or [str(i)])
	rest = text[m.end():]
	groups = [[v.strip() for v in re.findall(r'"([^"]*)"', g)] for g in re.findall(r'"[^"]*"(?:\t"[^"]*")*', rest)]
	n = len(cols)
	if groups and all(len(g) == n for g in groups):
		records = groups
	else:
		flat = [v for g in groups for v in g]
		records = [[flat[0]] + flat[-(n - 1):]] if len(flat) >= n and n > 1 else []
	rows = []
	for vals in records:
		row = dict(enumerate(vals))
		for i, v in enumerate(vals):
			for h in header[i] if i < len(header) else []:
				row[h] = v
		rows.append(row)
	return rows


def parse_label_value(text: str, known_labels=None) -> list[dict]:
	"""Form-style (SCV) enquiries: a flat run of "Label"<TAB>"value" tokens, no column header.

	Normal case: the value is the token right after its label (TAB-joined). If that token is itself a
	known label the value is empty. One layout quirk is handled from the observed structure: a label
	that is *not* TAB-joined to anything (a standalone, comma-delimited label such as "Target") has its
	value displaced to the next standalone non-label token, after the neighbouring TAB pair. If no such
	token exists within a short window the value stays empty (nothing is guessed).
	"""
	known = {normalize(x) for x in (list(known_labels or []) + KNOWN_LABELS)}
	items = [(m.group(1).strip(), m.group(2)) for m in re.finditer(r'"([^"]*)"([\t,]?)', text)]
	row = {}
	for i, (t, sep) in enumerate(items):
		n = normalize(t)
		if n not in known or n in row:
			continue
		nxt = items[i + 1][0] if i + 1 < len(items) else ""
		if normalize(nxt) not in known:
			row[n] = nxt
			continue
		row[n] = ""
		if sep == ",":  # standalone label: look for its displaced value
			for j in range(i + 2, min(i + 7, len(items))):
				tok, prev_sep = items[j][0], items[j - 1][1]
				if normalize(tok) not in known and prev_sep == "," and tok:
					row[n] = tok
					break
	if not row:
		return []
	row["id"] = row.get("client") or row.get("customer") or ""
	return [row]
