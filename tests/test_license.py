import unittest
from unittest.mock import patch

from providers import indicator_client
from providers.ai import AnalysisError


class LocalIndicatorAccessTests(unittest.TestCase):
    def test_balance_is_checked_before_decrypting_package(self):
        balance = patch.object(indicator_client, "require_positive_balance",
                               side_effect=AnalysisError("balance unavailable", 402))
        decrypt_patch = patch.object(indicator_client, "AESGCM")
        with balance, decrypt_patch as decrypt:
            with self.assertRaises(AnalysisError):
                indicator_client.indicator_access("text-model", "key")
            decrypt.assert_not_called()

    def test_package_requires_python_version(self):
        version = patch.object(indicator_client.sys, "implementation",
                               type("I", (), {"cache_tag": "cpython-312"}))
        with patch.object(indicator_client, "require_positive_balance"), version:
            with self.assertRaisesRegex(AnalysisError, "Python 3.11"):
                indicator_client.indicator_access("text-model", "key")
