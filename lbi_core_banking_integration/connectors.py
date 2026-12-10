"""Read-only connector selection. Bank-specific adapters belong behind this factory.

REST Gateway is a configurable JSON GET contract, not a universal bank protocol.
The existing T24 client remains the default for profiles created before this layer.
"""
import json
from urllib.parse import unquote, urlsplit

import requests

from lbi_core_banking_integration.t24 import parsers
from lbi_core_banking_integration.t24.client import T24Client, T24Error


def create_client(settings):
	if not settings.enabled:
		raise T24Error("Connection is disabled.")
	kind = settings.get("connector_type") or "T24"
	adapters = {"T24": T24Client, "REST Gateway": RESTGatewayClient, "Mock": MockClient}
	if kind not in adapters:
		raise T24Error("Unknown connector type.")
	return adapters[kind](settings)


def relative_path(value):
	"""Keep credentials on the configured host and inside the configured service path."""
	value = (value or "").strip()
	decoded = unquote(value)
	parts = urlsplit(decoded)
	if (parts.scheme or parts.netloc or parts.query or parts.fragment or "\\" in decoded
		or any(p in (".", "..") for p in parts.path.split("/"))
		or any(ord(c) < 32 for c in decoded) or "%" in decoded):
		raise T24Error("Gateway paths must be local paths without URLs, query strings or traversal.")
	return value.strip("/")


class RESTGatewayClient(T24Client):
	def __init__(self, settings):
		super().__init__(settings)
		if settings.integration_method != "REST":
			raise T24Error("REST Gateway requires the REST integration method.")
		if not settings.rest_service_path:
			raise T24Error("Configure the gateway service path.")
		relative_path(settings.rest_service_path)
		self.token = settings.get_password("gateway_token", raise_exception=False)

	def _request(self, method, url, **kw):
		if method != "GET" or urlsplit(url).netloc != urlsplit(self.base).netloc or urlsplit(url).scheme != urlsplit(self.base).scheme:
			raise T24Error("Gateway supports same-origin read-only GET requests only.")
		try:
			return requests.request(method, url, timeout=self.timeout, verify=self.verify,
				allow_redirects=False, **kw)
		except requests.RequestException:
			# Do not persist URLs, response bodies, tokens or request exception details.
			raise T24Error("Gateway request failed or timed out; no automatic retry was attempted.") from None

	def fetch_wsdl(self):
		raise T24Error("SOAP discovery is unsupported by REST Gateway.")

	def enquiry(self, enquiry, criteria=None):
		raise T24Error("T24 OFS enquiries require a T24 connector; configure a REST sync source instead.")

	def rest_get(self, resource_path, params=None):
		path = relative_path(resource_path)
		if not path:
			raise T24Error("Configure a gateway resource path.")
		headers = {"Accept": "application/json"}
		auth = None
		mode = self.s.get("gateway_auth") or "Basic"
		if mode == "Bearer":
			if not self.token or "\r" in self.token or "\n" in self.token:
				raise T24Error("Configure a valid gateway bearer token.")
			headers["Authorization"] = "Bearer " + self.token
		elif mode == "Basic":
			if not self.s.username or not self.password:
				raise T24Error("Configure gateway username and password.")
			auth = (self.s.username, self.password)
		else:
			raise T24Error("Unsupported gateway authentication method.")
		url = self.base + "/" + relative_path(self.s.rest_service_path) + "/" + path
		response = self._request("GET", url, headers=headers, auth=auth, params=params)
		if response.status_code != 200:
			raise T24Error(f"Gateway request failed (HTTP {response.status_code}).")
		try:
			return response.json()
		except ValueError:
			raise T24Error("Gateway response is not JSON.") from None

	def fetch_rows(self, source):
		params = {}
		if source.selection_criteria:
			parameter = self.s.get("gateway_criteria_parameter")
			if not parameter:
				raise T24Error("Configure the gateway criteria parameter before using filtered synchronization.")
			params[parameter] = source.selection_criteria
		data = self.rest_get(source.rest_path, params=params)
		for key in (self.s.get("gateway_rows_path") or "").split("."):
			if key:
				if not isinstance(data, dict) or key not in data:
					raise T24Error("Gateway response does not contain the configured rows path.")
				data = data[key]
		if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
			raise T24Error("Gateway rows must be a JSON array of objects; configure the rows path.")
		return parsers.parse_json_rows(data)


class MockClient:
	"""Offline fixtures only. Diagnostics never pretend to authenticate with a bank."""
	def __init__(self, settings):
		if settings.environment not in ("Development", "Test"):
			raise T24Error("Mock connector is allowed only in Development or Test.")
		self.s = settings

	def _unsupported(self, *args, **kwargs):
		raise T24Error("Offline mock connector: network diagnostics and T24 enquiries are unavailable.")

	tcp_check = http_probe = fetch_wsdl = rest_get = enquiry = ofs_soap = _unsupported

	def fetch_rows(self, source):
		try:
			fixtures = json.loads(self.s.get("mock_response_json") or "{}")
		except (ValueError, TypeError):
			raise T24Error("Mock response must be valid JSON.") from None
		if not isinstance(fixtures, dict) or source.entity not in fixtures:
			raise T24Error("No mock fixture configured for this entity.")
		rows = fixtures[source.entity]
		if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
			raise T24Error("Mock entity fixtures must be arrays of objects.")
		rows = parsers.parse_json_rows(rows)
		if source.selection_criteria:
			field, sep, value = source.selection_criteria.partition(":EQ=")
			if not sep or not field or "," in value:
				raise T24Error("Mock filters support one FIELD:EQ=value criterion only.")
			rows = [row for row in rows if str(row.get(parsers.normalize(field), "")) == value]
		return rows
