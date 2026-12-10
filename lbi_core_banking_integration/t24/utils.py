"""Shared helpers: URL building, secret redaction."""
import re

import frappe
from frappe import _


def base_url(s) -> str:
	host = (s.hostname or "").strip()
	if "://" in host or "/" in host:
		frappe.throw(_("Hostname must not contain a scheme or path. Use the Protocol and path fields."))
	return f"{(s.protocol or 'HTTPS').lower()}://{host}:{int(s.port)}"


def join_path(base: str, path: str | None) -> str:
	path = (path or "").strip()
	if path.startswith(("http://", "https://")):
		return path
	return base + "/" + path.lstrip("/") if path else base


def redact(message, secrets=()) -> str:
	"""Remove credentials / contact data from a message and cap its length."""
	text = str(message or "")
	for sec in secrets:
		if sec and len(str(sec)) >= 3:
			text = re.sub(r"(?<![A-Za-z0-9])" + re.escape(str(sec)) + r"(?![A-Za-z0-9])", "***", text)
	text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "***@***", text)
	text = re.sub(r"\b\d{8,}\b", "********", text)
	text = re.sub(r"(?i)(password|passwd|pwd)\s*[=:]\s*\S+", r"\1=***", text)
	return text[:300]
