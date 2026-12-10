from lbi_core_banking_integration import reporting


def execute(filters=None):
	return reporting.events_report(filters)
