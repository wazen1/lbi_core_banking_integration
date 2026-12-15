"""Run without a site or database: python -m unittest ...test_bank_crm_unit."""
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

import frappe

from lbi_core_banking_integration import bank_crm as crm


class TestBankCRM(unittest.TestCase):
	def setUp(self):
		self.profile = frappe._dict(name="BCL-TEST", customer_name="Test Customer", cif="TEST-CIF", disabled=0)
		self.profile.check_permission = Mock()
		self.doc = frappe._dict(customer=self.profile.name, subject="Issue", description="Details", status="جديدة",
			due_date=datetime.now() + timedelta(days=2))
		self.doc.get_doc_before_save = Mock(return_value=None)
		self.patches = [
			patch.object(crm, "now_datetime", return_value=datetime.now()),
			patch.object(crm.frappe, "get_doc", return_value=self.profile),
			patch.object(crm.frappe, "throw", side_effect=frappe.ValidationError),
		]
		for p in self.patches:
			p.start()
			self.addCleanup(p.stop)

	def previous(self, status="جديدة"):
		old = frappe._dict(customer=self.profile.name, status=status, resolved_on=None, closed_on=None)
		self.doc.get_doc_before_save.return_value = old
		return old

	def test_phone_formats_and_arabic_digits(self):
		for phone in ("0912345678", "+218 91 234 5678", "00218912345678", "٠٩١٢٣٤٥٦٧٨"):
			self.assertEqual(crm.normalize_phone(phone), "+218912345678")
		for phone in ("", "123", "0912345678 / 0923456789", "extension 1234"):
			self.assertEqual(crm.normalize_phone(phone), "")

	def test_new_complaint_uses_profile_and_discards_forged_timestamps(self):
		self.doc.resolved_on = self.doc.closed_on = "2000-01-01"
		crm.validate_complaint(self.doc)
		self.assertEqual(self.doc.cif, "TEST-CIF")
		self.assertIsNone(self.doc.closed_on)
		self.assertIsNone(self.doc.resolved_on)
		self.profile.check_permission.assert_called_once_with("read")

	def test_cannot_move_complaint_to_other_customer(self):
		self.previous().customer = "OTHER"
		with self.assertRaises(frappe.ValidationError):
			crm.validate_complaint(self.doc)

	def test_disabled_profile_rejects_new_complaint(self):
		self.profile.disabled = 1
		with self.assertRaises(frappe.ValidationError):
			crm.validate_complaint(self.doc)

	def test_processing_requires_assignee(self):
		self.previous()
		self.doc.status = "قيد المعالجة"
		with self.assertRaises(frappe.ValidationError):
			crm.validate_complaint(self.doc)

	def test_new_complaint_cannot_start_resolved(self):
		self.doc.status = "تم الحل"
		with self.assertRaises(frappe.ValidationError):
			crm.validate_complaint(self.doc)

	def test_rejects_past_due_date(self):
		self.doc.due_date = datetime.now() - timedelta(days=1)
		with self.assertRaises(frappe.ValidationError):
			crm.validate_complaint(self.doc)

	def test_resolve_close_reopen(self):
		self.previous("قيد المعالجة")
		self.doc.status, self.doc.assigned_to = "تم الحل", "agent@example.invalid"
		with patch.object(crm.frappe, "db", new=Mock()) as db, patch.object(crm.frappe, "get_roles", return_value=[crm.AGENT]):
			db.get_value.return_value = frappe._dict(enabled=1, user_type="System User")
			with self.assertRaises(frappe.ValidationError):
				crm.validate_complaint(self.doc)
			self.doc.resolution = "Corrected"
			crm.validate_complaint(self.doc)
			self.assertIsNotNone(self.doc.resolved_on)
			self.previous("تم الحل").resolved_on = self.doc.resolved_on
			self.doc.status = "مغلقة"
			crm.validate_complaint(self.doc)
			self.assertIsNotNone(self.doc.closed_on)
			self.previous("مغلقة")
			self.doc.status = "قيد المعالجة"
			with self.assertRaises(frappe.ValidationError):
				crm.validate_complaint(self.doc)
			self.doc.reopen_reason = "Customer followed up"
			with patch.object(crm, "_manager", side_effect=frappe.PermissionError):
				with self.assertRaises(frappe.PermissionError):
					crm.validate_complaint(self.doc)
			with patch.object(crm, "_manager"):
				crm.validate_complaint(self.doc)
			self.assertIsNone(self.doc.resolved_on)

	def test_import_requires_manager(self):
		with patch.object(crm, "_manager", side_effect=frappe.PermissionError):
			with self.assertRaises(frappe.PermissionError):
				crm.import_customer(t24_customer="SOURCE")

	def test_profile_source_cannot_be_replaced(self):
		doc = frappe._dict(t24_customer="NEW")
		doc.get_doc_before_save = Mock(return_value=frappe._dict(t24_customer="OLD"))
		with self.assertRaises(frappe.ValidationError):
			crm.validate_customer(doc)

	def test_snapshot_excludes_financial_data(self):
		source = frappe._dict(customer_id="TEST", full_name="Test", mobile_number="0912345678", account_number="SECRET", balance=1000)
		values = crm._snapshot(source)
		self.assertNotIn("balance", values)
		self.assertNotIn("account_number", values)


if __name__ == "__main__":
	unittest.main()
