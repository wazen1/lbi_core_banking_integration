from lbi_core_banking_integration.dwh import reports


def execute(filters=None):
	return reports.posting_restriction_accounts(filters)
