import frappe
from frappe.model.document import Document


class T24GLBalance(Document):
	"""Read-only GL / financial position / P&L consol balance record from T24 RE.STAT.LINE.CONTENT."""
