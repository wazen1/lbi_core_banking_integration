"""Thin, read-only T24 client driven entirely by T24 Connection Settings.

Nothing here is hardcoded: host, port, paths, credentials, company, timeouts
all come from the settings document. Only inquiries (ENQUIRY.SELECT / GET) are
issued; there is no code path that writes to T24.
"""
import re
import socket
import xml.etree.ElementTree as ET

import frappe
import requests
from frappe import _
from requests.auth import HTTPBasicAuth

from lbi_core_banking_integration.t24 import parsers
from lbi_core_banking_integration.t24.utils import base_url, join_path, redact

NS_WSDL = "http://schemas.xmlsoap.org/wsdl/"
NS_XSD = "http://www.w3.org/2001/XMLSchema"
SOAP_ENV = "http://schemas.xmlsoap.org/soap/envelope/"


class T24Error(Exception):
	"""Error with an already-sanitized message."""


class T24Client:
	def __init__(self, settings):
		self.s = settings
		self.password = settings.get_password("password", raise_exception=False)
		self.timeout = int(settings.timeout or 30)
		self.base = base_url(settings)
		self.verify = bool(settings.verify_ssl) if settings.protocol == "HTTPS" else False

	# ---- helpers
	def _safe(self, msg) -> str:
		return redact(msg, secrets=(self.password, self.s.username))

	def _request(self, method, url, **kw):
		kw.setdefault("timeout", self.timeout)
		kw.setdefault("verify", self.verify)
		kw.setdefault("allow_redirects", False)
		try:
			return requests.request(method, url, **kw)
		except requests.exceptions.SSLError as e:
			raise T24Error(_("SSL error: {0}").format(self._safe(e))) from None
		except requests.exceptions.ConnectTimeout:
			raise T24Error(_("Connection timed out after {0}s").format(self.timeout)) from None
		except requests.exceptions.ConnectionError as e:
			raise T24Error(_("Cannot connect to {0}: {1}").format(self.base, self._safe(e))) from None
		except requests.exceptions.RequestException as e:
			raise T24Error(self._safe(e)) from None

	# ---- connectivity
	def tcp_check(self):
		try:
			with socket.create_connection((self.s.hostname.strip(), int(self.s.port)), timeout=self.timeout):
				return True
		except OSError as e:
			raise T24Error(
				_("TCP connection to {0}:{1} failed: {2}").format(self.s.hostname, self.s.port, self._safe(e))
			) from None

	def http_probe(self, path=None):
		r = self._request("GET", join_path(self.base, path))
		return r.status_code

	# ---- SOAP / WSDL
	def wsdl_url(self):
		if self.s.wsdl_url:
			return join_path(self.base, self.s.wsdl_url)
		if self.s.soap_service_path:
			return join_path(self.base, self.s.soap_service_path) + "?wsdl"
		raise T24Error(_("Set either WSDL URL or SOAP Service Path."))

	def fetch_wsdl(self) -> str:
		r = self._request("GET", self.wsdl_url())
		if r.status_code != 200 or "definitions" not in r.text[:2000]:
			raise T24Error(_("WSDL not available (HTTP {0}).").format(r.status_code))
		return r.text

	@staticmethod
	def parse_wsdl(xml_text: str) -> dict:
		"""Return {'operations': [...], 'processOFS': {...} | None}."""
		nsmap = {}
		for _ev, (pfx, uri) in ET.iterparse(_bytes_io(xml_text), events=["start-ns"]):
			nsmap[pfx] = uri
		root = ET.fromstring(xml_text)
		ops = sorted({o.get("name") for o in root.iter(f"{{{NS_WSDL}}}operation") if o.get("name")})
		info = {"operations": ops, "processOFS": None}
		target = root.get("targetNamespace")
		op_name = next((o for o in ops if o.lower() == "processofs"), None)
		info["namespace"] = target
		for ct in root.iter(f"{{{NS_XSD}}}complexType"):
			if ct.get("name") == "T24UserDetails":
				for sch in root.iter(f"{{{NS_XSD}}}schema"):
					if ct in list(sch):
						info["user_namespace"] = sch.get("targetNamespace")
		if not op_name:
			return info
		# soapAction from binding
		action = ""
		for o in root.iter(f"{{{NS_WSDL}}}operation"):
			if o.get("name") == op_name:
				for child in o:
					if child.tag.endswith("}operation") and child.get("soapAction") is not None:
						action = child.get("soapAction")
		# input message -> element
		messages = {m.get("name"): m for m in root.iter(f"{{{NS_WSDL}}}message")}
		element_ns, element_name = target, None
		for pt in root.iter(f"{{{NS_WSDL}}}portType"):
			for o in pt.findall(f"{{{NS_WSDL}}}operation"):
				if o.get("name") == op_name:
					inp = o.find(f"{{{NS_WSDL}}}input")
					msg = messages.get((inp.get("message") or "").split(":")[-1])
					part = msg.find(f"{{{NS_WSDL}}}part") if msg is not None else None
					if part is not None and part.get("element"):
						pfx, _s, nm = part.get("element").rpartition(":")
						element_name, element_ns = nm, nsmap.get(pfx, target)
		params = []
		if element_name:
			for el in root.iter(f"{{{NS_XSD}}}element"):
				if el.get("name") == element_name:
					params = [
						c.get("name") for c in el.iter(f"{{{NS_XSD}}}element") if c is not el and c.get("name")
					]
					break
		info["namespace"] = target
		for ct in root.iter(f"{{{NS_XSD}}}complexType"):
			if ct.get("name") == "T24UserDetails":
				for sch in root.iter(f"{{{NS_XSD}}}schema"):
					if ct in list(sch):
						info["user_namespace"] = sch.get("targetNamespace")
		info["processOFS"] = {
			"operation": op_name,
			"soap_action": action,
			"element": element_name,
			"namespace": element_ns,
			"params": params,
		}
		return info

	@staticmethod
	def _esc(v):
		return str(v or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

	def ofs_soap(self, ofs_message: str, wsdl_info: dict | None = None, with_credentials: bool = True) -> dict:
		"""Call processOFS (or processOFSwithOFSSourceId when an OFS Source is configured).

		Contract (from the real WSDL): <op><userDetails>{user,password,coCode,...}</userDetails>
		<ofsRequest/>[<ofsSourceId/>]</op>, all elements namespace-qualified; user fields use the
		T24UserDetails type namespace. Returns {"ofs": str, "return_code": str, "messages": [str]}.
		"""
		if wsdl_info is None:
			wsdl_info = self.parse_wsdl(self.fetch_wsdl())
		ops = {o.lower(): o for o in wsdl_info["operations"]}
		use_source = bool(self.s.ofs_source) and "processofswithofssourceid" in ops
		op = ops.get("processofswithofssourceid" if use_source else "processofs")
		if not op:
			raise T24Error(_("The WSDL does not expose {0}. Operations: {1}").format("processOFS", ", ".join(wsdl_info["operations"])))
		ns = wsdl_info.get("namespace") or "http://OFSConnectorServiceWS"
		uns = wsdl_info.get("user_namespace") or "http://data.services.soa.temenos.com/xsd"
		e = self._esc
		user = ""
		if with_credentials:
			user = f"<q:user>{e(self.s.username)}</q:user><q:password>{e(self.password)}</q:password>"
			if self.s.company_id:
				user += f"<q:coCode>{e(self.s.company_id)}</q:coCode>"
		body = f"<n:userDetails xmlns:q=\"{uns}\">{user}</n:userDetails><n:ofsRequest>{e(ofs_message)}</n:ofsRequest>"
		if use_source:
			body += f"<n:ofsSourceId>{e(self.s.ofs_source)}</n:ofsSourceId>"
		env = (f'<soapenv:Envelope xmlns:soapenv="{SOAP_ENV}" xmlns:n="{ns}"><soapenv:Body>'
			f"<n:{op}>{body}</n:{op}></soapenv:Body></soapenv:Envelope>")
		r = self._request("POST", join_path(self.base, self.s.soap_service_path), data=env.encode("utf-8"),
			headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"urn:{op}"'})
		try:
			root = ET.fromstring(r.content)
		except ET.ParseError:
			raise T24Error(_("Non-XML response from SOAP endpoint (HTTP {0}).").format(r.status_code)) from None
		fault = next(root.iter(f"{{{SOAP_ENV}}}Fault"), None)
		if fault is not None:
			fs = fault.find("faultstring")
			raise T24Error(_("SOAP fault: {0}").format(self._safe(fs.text if fs is not None else "unknown")))

		def local(el):
			return el.tag.rsplit("}", 1)[-1]

		out = {"ofs": "", "return_code": "", "messages": []}
		for el in root.iter():
			t = (el.text or "").strip()
			if local(el) == "ofsResponse" and t:
				out["ofs"] = t
			elif local(el) == "returnCode":
				out["return_code"] = t
			elif local(el) in ("responseText", "responseInfo") and t:
				out["messages"].append(self._safe(t))
		return out

	# ---- OFS enquiry (read-only)
	def ofs_enquiry_message(self, enquiry: str, with_credentials_in_string: bool = False, criteria: str | None = None) -> str:
		if not re.fullmatch(r"[A-Za-z0-9.%$_-]+", enquiry or ""):
			raise T24Error(_("Invalid enquiry name."))
		cred = ""
		if with_credentials_in_string:
			cred = f"{self.s.username}/{self.password}" + (f"/{self.s.company_id}" if self.s.company_id else "")
		msg = f"ENQUIRY.SELECT,,{cred},{enquiry}"
		if criteria:
			# one or more source-side criteria separated by a comma (each validated); never free text
			parts = [c.strip() for c in criteria.split(",")]
			if len(parts) > 3 or not all(re.fullmatch(r"[A-Za-z0-9._@%-]+:(EQ|NE|LK|UL|GT|LT|GE|LE)=[A-Za-z0-9._ @%*-]*", c) for c in parts):
				raise T24Error(_("Invalid selection criteria. Use FIELD:EQ=value (operators EQ NE LK UL GT LT GE LE), at most three, separated by commas."))
			msg += "," + ",".join(parts)
		return msg

	def enquiry(self, enquiry: str, criteria: str | None = None) -> str:
		"""Read-only ENQUIRY.SELECT. Credentials go in userDetails."""
		if not self.s.username or not self.password:
			raise T24Error(_("Username and Password are not configured; enter them in T24 Connection Settings."))
		info = self.parse_wsdl(self.fetch_wsdl())
		# One attempt only: a failed authentication is never retried automatically.
		res = self.ofs_soap(self.ofs_enquiry_message(enquiry, True, criteria), info)
		text = res["ofs"]
		if not text or parsers.looks_like_error(text):
			detail = text or "; ".join(res["messages"]) or f"returnCode={res['return_code']}"
			raise T24Error(_("T24 returned an error: {0}").format(self._safe(detail)))
		return text

	# ---- REST (read-only GET)
	def rest_get(self, resource_path: str):
		if not self.s.username or not self.password:
			raise T24Error(_("Username and Password are not configured; enter them in T24 Connection Settings."))
		if not self.s.rest_service_path:
			raise T24Error(_("REST Service Path is not configured."))
		url = join_path(join_path(self.base, self.s.rest_service_path), resource_path)
		r = self._request("GET", url, auth=HTTPBasicAuth(self.s.username, self.password or ""), headers={"Accept": "application/json"})
		if r.status_code in (401, 403):
			raise T24Error(_("REST authentication failed (HTTP {0}).").format(r.status_code))
		if r.status_code != 200:
			raise T24Error(_("REST request failed (HTTP {0}).").format(r.status_code))
		try:
			return r.json()
		except ValueError:
			raise T24Error(_("REST response is not JSON.")) from None

	# ---- fetch rows for a sync source
	def fetch_rows(self, source) -> list[dict]:
		if self.s.integration_method == "SOAP/OFS":
			if not source.enquiry_name:
				raise T24Error(_("No enquiry configured for {0}.").format(source.entity))
			return parsers.parse_enquiry_response(self.enquiry(source.enquiry_name, source.selection_criteria))
		if not source.rest_path:
			raise T24Error(_("No REST path configured for {0}.").format(source.entity))
		return parsers.parse_json_rows(self.rest_get(source.rest_path))


def _bytes_io(text):
	import io

	return io.BytesIO(text.encode("utf-8"))


def get_client(connection: str):
	from lbi_core_banking_integration.connectors import create_client

	return create_client(frappe.get_doc("T24 Connection Settings", connection))
