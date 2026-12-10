import frappe
from frappe import _
from frappe.model.document import Document


class T24ConnectionSettings(Document):
	def validate(self):
		kind = self.get("connector_type") or "T24"
		if kind not in ("T24", "REST Gateway", "Mock"):
			frappe.throw(_("Unknown connector type."))
		if kind == "Mock" and self.environment not in ("Development", "Test"):
			frappe.throw(_("Mock connector is allowed only in Development or Test."))
		if kind == "REST Gateway":
			from lbi_core_banking_integration.connectors import relative_path
			if self.integration_method != "REST":
				frappe.throw(_("REST Gateway requires the REST integration method."))
			relative_path(self.rest_service_path)
			for source in self.sync_sources:
				relative_path(source.rest_path)
		if not 1 <= int(self.timeout or 30) <= 300:
			frappe.throw(_("Connection timeout must be between 1 and 300 seconds."))
		host = (self.hostname or "").strip()
		if "://" in host or "/" in host or " " in host:
			frappe.throw(_("Hostname must be a bare host name or IP address (no scheme, path or spaces)."))
		self.hostname = host
		if host.lower().startswith(("169.254.", "0.")) or host.lower() in ("metadata.google.internal", "0.0.0.0"):
			frappe.throw(_("This address is not an authorized T24 destination."))
		if host.lower() in ("localhost", "127.0.0.1", "::1") and self.environment != "Development":
			frappe.throw(_("Loopback addresses are allowed only for the Development environment."))
		if not 1 <= int(self.port or 0) <= 65535:
			frappe.throw(_("Port must be between 1 and 65535."))
		if self.protocol == "HTTP" and (not self.approved_isolated_test_environment or self.environment == "Production"):
			frappe.throw(_("HTTP is permitted only for an approved isolated non-production test environment."))
		if self.integration_method == "REST" and not self.rest_service_path:
			frappe.throw(_("REST Service Path is required for the REST method."))
		if self.integration_method == "SOAP/OFS" and not (self.soap_service_path or self.wsdl_url):
			frappe.throw(_("SOAP Service Path or WSDL URL is required for the SOAP/OFS method."))
		seen = set()
		for r in self.sync_sources:
			if r.entity in seen:
				frappe.throw(_("Duplicate sync source for {0}").format(r.entity))
			seen.add(r.entity)
			if r.column_map:
				try:
					frappe.parse_json(r.column_map)
				except Exception:
					frappe.throw(_("Column Mapping for {0} is not valid JSON.").format(r.entity))
		if not self.is_new() and any(self.has_value_changed(field) for field in (
			"hostname", "port", "connector_type", "integration_method", "rest_service_path",
			"gateway_auth", "gateway_token", "username", "password", "protocol", "verify_ssl",
			"gateway_rows_path", "gateway_criteria_parameter", "mock_response_json",
		)):
			self.connection_status = "Not Tested"
