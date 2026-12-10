"""Configurable accounting terminology normalisation (English + Arabic).

Pipeline: split compound words (ProvDepr -> prov depr) -> lower-case / strip punctuation / normalise Arabic ->
apply the enabled `T24 Accounting Term` entries (longest phrase first) -> drop filler words -> light singularisation.
The dictionary is data (a DocType); no relationship between a specific ERPNext account and a T24 category is encoded here.
"""
import re

import frappe

DEFAULT_TERMS = [
	# (term, meaning, language)
	("Depr", "depreciation", "English"), ("Prov", "provision", "English"), ("Furn", "furniture", "English"),
	("Equip", "equipment", "English"), ("Accum", "accumulated", "English"), ("Exp", "expense", "English"),
	("Inc", "income", "English"), ("FA", "fixed assets", "English"), ("Fur/Eq", "furniture and equipment", "English"),
	("ProvDepr", "depreciation provision", "English"),
	("Bldg", "building", "English"), ("Sware", "software", "English"), ("Hwre", "hardware", "English"),
	("Veh", "vehicle", "English"), ("Vehs", "vehicles", "English"), ("Acct", "account", "English"),
	("Gen", "general", "English"), ("Genl", "general", "English"), ("Spc", "specific", "English"),
	("Oth", "other", "English"), ("Oths", "others", "English"), ("Mov", "movable", "English"), ("Asst", "asset", "English"),
	("Fur", "furniture", "English"), ("Eq", "equipment", "English"),
	("accumulated depreciation", "depreciation provision", "English"),
	("provision for depreciation", "depreciation provision", "English"),
	("allowance for depreciation", "depreciation provision", "English"),
	("depreciation expense", "depreciation", "English"),
	# Arabic accounting wording -> the same English wording
	("إهلاك", "depreciation", "Arabic"), ("اهلاك", "depreciation", "Arabic"), ("استهلاك", "depreciation", "Arabic"),
	("مجمع", "accumulated", "Arabic"), ("مخصص", "provision", "Arabic"), ("أثاث", "furniture", "Arabic"),
	("معدات", "equipment", "Arabic"), ("مباني", "building", "Arabic"), ("مبنى", "building", "Arabic"),
	("سيارات", "vehicles", "Arabic"), ("برمجيات", "software", "Arabic"), ("مصروف", "expense", "Arabic"),
	("مصاريف", "expense", "Arabic"), ("إيراد", "income", "Arabic"), ("ايرادات", "income", "Arabic"),
	("أصول ثابتة", "fixed assets", "Arabic"), ("اصول ثابتة", "fixed assets", "Arabic"), ("أراضي", "land", "Arabic"),
	("مجمع الإهلاك", "depreciation provision", "Arabic"), ("مجمع اهلاك", "depreciation provision", "Arabic"),
]
FILLER = {"and", "for", "of", "the", "a", "an", "to", "in", "on", "و"}
_AR = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})
_TASHKEEL = re.compile("[ً-ْـ]")


def ensure_default_terms():
	"""Insert missing defaults only; never overwrite or re-enable what an administrator changed."""
	for term, meaning, lang in DEFAULT_TERMS:
		if not frappe.db.exists("T24 Accounting Term", term):
			frappe.get_doc({"doctype": "T24 Accounting Term", "term": term, "expansion": meaning, "language": lang,
				"enabled": 1}).insert(ignore_permissions=True)


def _split(text: str) -> list[str]:
	text = text or ""
	text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)       # ProvDepr -> Prov Depr
	text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text)  # ITHwre -> IT Hwre
	text = re.sub(r"[0-9]+", " ", text)
	text = _TASHKEEL.sub("", text).translate(_AR).lower()
	out = []
	for t in re.split(r"[^\w]+", text, flags=re.UNICODE):
		if not t or t == "_":
			continue
		if "\u0600" <= t[0] <= "\u06ff":  # Arabic: drop the definite article / conjunction prefix (والمعدات -> معدات)
			for pre in ("وال", "ال"):
				if t.startswith(pre) and len(t) - len(pre) >= 3:
					t = t[len(pre):]
					break
		out.append(t)
	return out


def load_terms() -> list[tuple[list[str], list[str]]]:
	cached = frappe.cache.get_value("t24_accounting_terms")
	if cached is None:
		rows = frappe.get_all("T24 Accounting Term", filters={"enabled": 1}, fields=["term", "expansion"])
		cached = [[_split(r.term), _split(r.expansion)] for r in rows if _split(r.term)]
		cached.sort(key=lambda x: -len(x[0]))  # longest phrase first
		frappe.cache.set_value("t24_accounting_terms", cached)
	return cached


def _singular(t: str) -> str:
	return t[:-1] if len(t) > 4 and t.endswith("s") and not t.endswith("ss") else t


def tokens(text: str, terms=None) -> list[str]:
	toks = _split(text)
	terms = load_terms() if terms is None else terms
	for _round in range(3):  # an expansion may itself form another phrase (accum depr -> accumulated depreciation)
		changed, out, i = False, [], 0
		while i < len(toks):
			for key, val in terms:
				if toks[i:i + len(key)] == key:
					if key != val:
						changed = True
					out.extend(val)
					i += len(key)
					break
			else:
				out.append(toks[i])
				i += 1
		toks = out
		if not changed:
			break
	return [_singular(t) for t in toks if t not in FILLER]


def token_set(text: str, terms=None) -> set[str]:
	return set(tokens(text, terms))
