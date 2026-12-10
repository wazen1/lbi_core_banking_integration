from lbi_core_banking_integration.dwh import reports


def execute(filters=None):
	return reports.accounts_by_currency(filters)
