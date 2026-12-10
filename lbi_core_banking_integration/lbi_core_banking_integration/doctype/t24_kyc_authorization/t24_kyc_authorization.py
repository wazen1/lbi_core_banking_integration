import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime


class T24KYCAuthorization(Document):
	"""Explicit, recorded authorization to extract personal KYC groups. Without it nothing personal is fetched."""

	def validate(self):
		if not self.authorized_on:
			self.authorized_on = now_datetime()
