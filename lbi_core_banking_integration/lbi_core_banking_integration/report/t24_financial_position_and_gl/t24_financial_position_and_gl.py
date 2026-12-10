from lbi_core_banking_integration.dwh import gl_reports


def execute(filters=None):
	return gl_reports.financial_position_and_gl(filters)
