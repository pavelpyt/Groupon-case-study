import os
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app import Store, create_app
from api_client import Sandbox
from detector import Gateway
from connection import api_key, base_url, DEFAULT_BASE_URL
from test_app import FakeAPI

class ConnectionTests(unittest.TestCase):
    def test_local_live_without_password(self):
        demo = Store('demo')
        client = TestClient(create_app(Store('live', FakeAPI(demo.demo))))
        self.assertEqual(client.get('/').status_code, 200)
        self.assertIn('Live sandbox', client.get('/').text)

    def test_both_clients_use_configured_base(self):
        url = 'https://example.test/api/v1'
        with patch.dict(os.environ, {'GROUPON_BASE_URL': url, 'GROUPON_API_KEY': 'test-key'}):
            self.assertEqual(Sandbox().base, url)
            self.assertEqual(Gateway().base, url)
            self.assertEqual(Sandbox().key, 'test-key')
            self.assertEqual(base_url(DEFAULT_BASE_URL), DEFAULT_BASE_URL)

    def test_masked_key_rejected(self):
        with self.assertRaises(ValueError): api_key('gsk_test••••')

    def test_invalid_base_rejected(self):
        for url in ('http://example.test', 'https://user:pass@example.test', 'https://example.test?key=x'):
            with self.subTest(url=url), self.assertRaises(ValueError): base_url(url)
