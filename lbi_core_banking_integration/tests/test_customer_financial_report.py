"""Pure report tests: no writes and no live banking calls."""
import unittest
from unittest.mock import patch

import frappe
from lbi_core_banking_integration.dwh import customer_financial_report as report
from lbi_core_banking_integration.dwh import classification as cls


class TestCustomerFinancialReport(unittest.TestCase):
    def setUp(self):
        for module in (report, report.r, cls):
            translator = patch.object(module, '_', side_effect=lambda text: text)
            translator.start()
            self.addCleanup(translator.stop)

    def entry(self, **values):
        return frappe._dict(dict(account='A', connection='C', t24_company='BANK', entry_id='E', currency='USD',
            amount_fcy='10.25', amount_lcy='10.25', amount_sign='Positive', transaction_code='D',
            value_date=None, trans_reference='REF', retrieved_on=None, **values))

    def account(self):
        return frappe._dict(customer_ref='CIF', customer_id='123456789', customer_name='Company',
            customer_type='Corporate', connection='C', t24_company='BANK', account_ref='A', account_number='1234567890', currency='USD')

    def run_report(self, view='Accounts', entries=None, cards=None, truncated=False, full=True):
        with patch.object(report.r, 'access'), patch.object(report.r, 'full_access', return_value=full), \
             patch.object(report, 'load_accounts', return_value=[self.account()]), \
             patch.object(report, 'load_details', return_value=({}, entries or [], cards or [], truncated)), \
             patch.object(report.cls, 'active_convention', return_value='credit_positive'), \
             patch.object(report.cls, 'approved_classes', return_value={'D':cls.CUST}):
            return report.execute({'view':view})

    def test_no_unapproved_or_mixed_currency_totals(self):
        e=self.entry()
        self.assertIsNone(report.flows([e], 'USD', None, {'D':cls.CUST})['deposits'])
        self.assertIsNone(report.flows([e], 'USD', 'credit_positive', {})['net_flow'])
        self.assertIsNone(report.flows([e], 'EUR', 'credit_positive', {'D':cls.CUST})['net_flow'])
        self.assertIsNone(report.flows([], 'USD', 'credit_positive', {'D':cls.CUST})['net_flow'])

    def test_decimal_totals_and_transfer_not_deposit(self):
        incoming=self.entry()
        outgoing=self.entry(); outgoing.update(amount_sign='Negative',amount_fcy='-2.10')
        transfer=self.entry(); transfer.update(transaction_code='T',amount_fcy='5.00')
        result=report.flows([incoming,outgoing,transfer], 'USD', 'credit_positive', {'D':cls.CUST,'T':'Transfer'})
        self.assertEqual((result['deposits'],result['withdrawals'],result['net_flow']), ('10.25','2.10','13.15'))
        self.assertEqual(result['unclassified'],0)

    def test_missing_and_invalid_amounts_not_zero(self):
        for value in (None,'','NaN','bad','Infinity'):
            self.assertIsNone(report.number(value))
        e=self.entry(); e.update(amount_fcy='',amount_lcy=None)
        self.assertIsNone(report.flows([e],'USD','credit_positive',{'D':cls.CUST})['deposits'])

    def test_scoped_details_and_truncation(self):
        other=self.entry(); other.connection='OTHER'
        row=self.run_report(entries=[other])[1][0]
        self.assertEqual(row['movements'],0)
        self.assertIsNone(row['balance'])
        row=self.run_report(entries=[self.entry()],truncated=True)[1][0]
        self.assertIsNone(row['deposits'])

    def test_cards_do_not_inherit_account_balance_as_card_balance(self):
        card=frappe._dict(account='A',connection='C',t24_company='BANK',masked_card='123456******1234',currency='USD')
        result=self.run_report('Cards',cards=[card])[1][0]
        self.assertEqual(result['card'],card.masked_card)
        self.assertEqual(result['card_balance'],'غير متاح من المصدر')
        self.assertIsNone(result['balance'])

    def test_card_balance_from_source_when_stored(self):
        card=frappe._dict(account='A',connection='C',t24_company='BANK',masked_card='123456******1234',currency='USD',
            card_balance='150.00',card_balance_retrieved_on='2026-01-01 12:00:00')
        result=self.run_report('Cards',cards=[card])[1][0]
        self.assertEqual(result['card_balance'],'150.00')

    def test_movements_detail_and_validation(self):
        result=self.run_report('Movements',entries=[self.entry()])[1][0]
        self.assertEqual(result['deposit'],'10.25')
        self.assertIsNone(result['withdrawal'])
        with patch.object(report.r,'access'), patch.object(report.frappe,'throw',side_effect=ValueError):
            for f in ({'view':'invalid'},{'from_date':'2026-01-01'}, {'from_date':'2026-02-01','to_date':'2026-01-01'}):
                with self.assertRaises(ValueError):
                    report.execute(f)

    def test_restricted_view_masks_customer_account_and_reference(self):
        result=self.run_report('Movements',entries=[self.entry()],full=False)[1][0]
        self.assertEqual(result['customer_name'],'Restricted')
        self.assertNotEqual(result['customer'],'123456789')
        self.assertNotEqual(result['account'],'1234567890')
        self.assertEqual(result['reference'],'Restricted')
