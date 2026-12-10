from frappe.model.document import Document


class T24Card(Document):
	"""Written only by the read-only extraction. Stores the masked card number, never the full number."""
