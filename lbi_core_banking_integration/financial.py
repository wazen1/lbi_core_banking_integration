"""Read-only financial preview endpoints (statement entries, category entries, batch state)."""
import frappe

from lbi_core_banking_integration.t24 import reconcile
from lbi_core_banking_integration.t24.client import get_client

ROLES = ("System Manager", "T24 Integration Manager", "Accounts Manager")


def _client(connection):
	frappe.only_for(ROLES)
	return get_client(connection)


@frappe.whitelist()
def preview_statement_entries(connection: str, account: str):
	return reconcile.statement_entries(_client(connection), (account or "").strip().upper())


@frappe.whitelist()
def preview_category_entries(connection: str, entry_id: str):
	"""A known entry ID is required: the category alone can match thousands of entries."""
	return reconcile.category_entries(_client(connection), entry_id=(entry_id or "").strip())


@frappe.whitelist()
def check_batch(connection: str, batch_id: str):
	return reconcile.batch_state(_client(connection), (batch_id or "").strip().upper())
