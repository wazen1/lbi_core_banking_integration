from frappe.model.document import Document


class T24CustomerKYCProfile(Document):
	"""Restricted personal KYC data written only by the read-only extraction, only for authorized groups. Never exported."""
