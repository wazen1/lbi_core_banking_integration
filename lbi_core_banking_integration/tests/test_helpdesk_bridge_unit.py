"""Bridge identity and permission boundaries, without touching a site database."""
import unittest
from unittest.mock import Mock, patch

import frappe

from lbi_core_banking_integration import helpdesk_bridge as bridge


class TestHelpdeskBridge(unittest.TestCase):
	def setUp(self):
		self.profile = frappe._dict(name="BCL-TEST", customer_name="Test", cif="TEST-CIF", t24_customer="CONN::CIF",
			branch="Branch", customer_type="Individual", disabled=0, mobile_number="0912345678", service_notes="PRIVATE NOTE")
		self.ticket = frappe._dict(customer="HD-TEST", custom_bank_cif="FORGED", flags=frappe._dict())
		self.ticket.get_doc_before_save = Mock(return_value=None)
		self.ticket.is_new = Mock(return_value=True)
		self.db = Mock()
		self.db.get_value.return_value = self.profile.name
		for p in (
			patch.object(bridge, "available", return_value=True),
			patch.object(bridge.frappe, "db", new=self.db),
			patch.object(bridge.frappe, "get_doc", return_value=self.profile),
			patch.object(bridge.frappe, "throw", side_effect=frappe.ValidationError),
		):
			p.start()
			self.addCleanup(p.stop)

	def test_projection_has_stable_identity_without_memberships_or_notes(self):
		values = bridge.customer_values(self.profile)
		self.assertEqual(values[bridge.PROFILE], "BCL-TEST")
		self.assertIn("BCL-TEST", values["customer_name"])
		for field in ("contacts", "primary_contact", "service_notes", "user", "email_id"):
			self.assertNotIn(field, values)

	def test_ticket_uses_server_identity_not_submitted_cif(self):
		bridge.validate_ticket(self.ticket)
		self.assertEqual(self.ticket.custom_bank_cif, "TEST-CIF")
		self.assertEqual(self.ticket.get(bridge.PROFILE), "BCL-TEST")

	def test_disabled_customer_cannot_get_new_ticket(self):
		self.profile.disabled = 1
		with self.assertRaises(frappe.ValidationError):
			bridge.validate_ticket(self.ticket)

	def test_existing_ticket_can_be_processed_after_customer_is_disabled(self):
		self.profile.disabled = 1
		self.ticket.is_new.return_value = False
		self.ticket.get_doc_before_save.return_value = frappe._dict({bridge.PROFILE: self.profile.name})
		bridge.validate_ticket(self.ticket)

	def test_cannot_move_existing_bank_ticket_to_another_customer(self):
		self.ticket.get_doc_before_save.return_value = frappe._dict({bridge.PROFILE: "OTHER"})
		with self.assertRaises(frappe.ValidationError):
			bridge.validate_ticket(self.ticket)

	def test_cannot_forge_original_complaint(self):
		self.ticket[bridge.LEGACY] = "BCS-OTHER"
		with self.assertRaises(frappe.ValidationError):
			bridge.validate_ticket(self.ticket)

	def test_cannot_remove_original_complaint_reference(self):
		self.ticket.get_doc_before_save.return_value = frappe._dict({bridge.PROFILE: self.profile.name, bridge.LEGACY: "BCS-OLD"})
		with self.assertRaises(frappe.ValidationError):
			bridge.validate_ticket(self.ticket)

	def test_unlinked_ticket_does_not_keep_forged_banking_data(self):
		self.db.get_value.return_value = None
		bridge.validate_ticket(self.ticket)
		self.assertIsNone(self.ticket.custom_bank_cif)
		self.assertIsNone(self.ticket.get(bridge.PROFILE))

	def test_hd_customer_relink_is_rejected(self):
		doc = frappe._dict({bridge.PROFILE: "OTHER", "flags": frappe._dict()})
		doc.get_doc_before_save = Mock(return_value=frappe._dict({bridge.PROFILE: "BCL-TEST"}))
		with self.assertRaises(frappe.ValidationError):
			bridge.validate_hd_customer(doc)
