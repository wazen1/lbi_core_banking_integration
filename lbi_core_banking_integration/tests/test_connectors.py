"""Offline contract tests: no site, bank traffic, or database writes."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

import frappe
import requests

from lbi_core_banking_integration.connectors import create_client, relative_path
from lbi_core_banking_integration.t24.client import T24Client, T24Error, get_client


def settings(**overrides):
	s = frappe._dict(enabled=1, connector_type='T24', hostname='bank.invalid', port=443,
		protocol='HTTPS', verify_ssl=1, timeout=3, username='reader', environment='Test',
		integration_method='REST', rest_service_path='/api', gateway_auth='Bearer')
	s.update(overrides)
	s.get_password = lambda field, raise_exception=False: {'password': 'secret', 'gateway_token': 'private-token'}.get(field)
	return s


class TestConnectors(TestCase):
	def test_legacy_default_and_public_factory(self):
		s = settings(connector_type=None)
		self.assertIs(type(create_client(s)), T24Client)
		with patch('frappe.get_doc', return_value=s):
			self.assertIs(type(get_client('legacy')), T24Client)

	def test_unknown_and_disabled_fail_closed(self):
		for s in (settings(enabled=0), settings(connector_type='typo')):
			with self.assertRaises(T24Error):
				create_client(s)

	def test_gateway_filter_auth_and_nested_rows(self):
		c = create_client(settings(connector_type='REST Gateway', gateway_rows_path='data.accounts', gateway_criteria_parameter='filter'))
		src = frappe._dict(rest_path='accounts', selection_criteria='@ID:EQ=DEMO')
		response = Mock(status_code=200)
		response.json.return_value = {'data': {'accounts': [{'ID': 'DEMO'}]}}
		with patch('requests.request', return_value=response) as request:
			self.assertEqual(c.fetch_rows(src)[0]['id'], 'DEMO')
			args, kw = request.call_args
			self.assertEqual(args, ('GET', 'https://bank.invalid:443/api/accounts'))
			self.assertEqual(kw['params'], {'filter': '@ID:EQ=DEMO'})
			self.assertEqual(kw['headers']['Authorization'], 'Bearer private-token')
			self.assertFalse(kw['allow_redirects'])
			self.assertTrue(kw['verify'])
			self.assertEqual(kw['timeout'], 3)

	def test_gateway_does_not_drop_filters(self):
		c = create_client(settings(connector_type='REST Gateway'))
		with patch('requests.request') as request, self.assertRaises(T24Error):
			c.fetch_rows(frappe._dict(rest_path='accounts', selection_criteria='@ID:EQ=DEMO'))
		request.assert_not_called()

	def test_gateway_paths_and_unsupported_operations(self):
		for path in ('https://evil.invalid/a', '//evil.invalid/a', '../secret', '%2e%2e/secret', '/a?token=x', '/a#x', 'a\\b', '%252e%252e/a'):
			with self.subTest(path=path), self.assertRaises(T24Error):
				relative_path(path)
		c = create_client(settings(connector_type='REST Gateway'))
		with patch('requests.request') as request:
			for call in (lambda: c.enquiry('X'), lambda: c.rest_get('https://evil.invalid'), lambda: c._request('POST', c.base)):
				with self.assertRaises(T24Error):
					call()
		request.assert_not_called()

	def test_gateway_rejects_error_envelopes_redirects_and_bad_json(self):
		c = create_client(settings(connector_type='REST Gateway'))
		src = frappe._dict(rest_path='accounts')
		for response in (Mock(status_code=302), Mock(status_code=401), Mock(status_code=200)):
			response.json.return_value = {'error': 'private data'}
			with patch('requests.request', return_value=response), self.assertRaises(T24Error):
				c.fetch_rows(src)
		response = Mock(status_code=200)
		response.json.side_effect = ValueError('private data')
		with patch('requests.request', return_value=response), self.assertRaises(T24Error):
			c.fetch_rows(src)

	def test_timeout_sanitized_and_not_retried(self):
		c = create_client(settings(connector_type='REST Gateway'))
		with patch('requests.request', side_effect=requests.Timeout('private-token')) as request:
			with self.assertRaises(T24Error) as error:
				c.rest_get('accounts')
			self.assertNotIn('private-token', str(error.exception))
			self.assertEqual(request.call_count, 1)

	def test_mock_offline_filters_and_environment(self):
		fixtures = json.dumps({'Category': [{'id': 'DEMO', 'description': 'Synthetic'}, {'id': 'OTHER'}]})
		with patch('requests.request', side_effect=AssertionError('Network prohibited')):
			c = create_client(settings(connector_type='Mock', mock_response_json=fixtures))
			rows = c.fetch_rows(frappe._dict(entity='Category', selection_criteria='@ID:EQ=DEMO'))
			self.assertEqual(len(rows), 1)
			self.assertEqual(rows[0]['id'], 'DEMO')
			for call in (c.tcp_check, lambda: c.enquiry('X'), lambda: c.fetch_rows(frappe._dict(entity='Account'))):
				with self.assertRaises(T24Error):
					call()
		for environment in ('UAT', 'Production'):
			with self.assertRaises(T24Error):
				create_client(settings(connector_type='Mock', environment=environment))

	def test_basic_auth_and_missing_credentials(self):
		c = create_client(settings(connector_type='REST Gateway', gateway_auth='Basic'))
		response = Mock(status_code=200)
		response.json.return_value = []
		with patch('requests.request', return_value=response) as request:
			self.assertEqual(c.rest_get('accounts'), [])
			self.assertEqual(request.call_args.kwargs['auth'], ('reader', 'secret'))
			self.assertNotIn('Authorization', request.call_args.kwargs['headers'])
		c.password = None
		with patch('requests.request') as request, self.assertRaises(T24Error):
			c.rest_get('accounts')
		request.assert_not_called()

	def test_runtime_entrypoints_use_factory(self):
		# Guard against adding a direct constructor that bypasses mock isolation.
		import ast
		from pathlib import Path
		root = Path(__file__).resolve().parents[1]
		for name in ('api.py', 'customers.py', 't24/sync.py', 'dwh/gl_extract.py'):
			tree = ast.parse((root / name).read_text())
			calls = [node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)]
			self.assertNotIn('T24Client', calls, name)
