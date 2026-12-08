"""Server-side sandbox connection settings; never persist credentials."""
import getpass
import os
import sys
from urllib.parse import urlsplit

DEFAULT_BASE_URL = 'https://desk-production-6adc.up.railway.app/api/sandbox/v1'


def base_url(value=None):
    url = (value or os.getenv('GROUPON_BASE_URL') or DEFAULT_BASE_URL).strip().rstrip('/')
    parts = urlsplit(url)
    if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError('GROUPON_BASE_URL must be an HTTPS API base URL without credentials, query or fragment.')
    return url


def api_key(value=None, *, prompt=False):
    key = (value or os.getenv('GROUPON_API_KEY') or '').strip()
    if not key and prompt and sys.stdin.isatty():
        key = getpass.getpass('Groupon API key (hidden): ').strip()
    if not key or '•' in key or any(c.isspace() for c in key):
        raise ValueError('Provide the full unmasked Groupon API key locally via GROUPON_API_KEY or the hidden prompt.')
    return key
