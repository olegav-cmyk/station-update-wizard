"""Provider cancellation must reject stale API requests before device access."""
import unittest
from unittest.mock import Mock, patch

import api_install
import app_install
import app_updates
import inventory
from core import WizardError


class ProviderSelectionTests(unittest.TestCase):
    def test_cancelled_provider_rejected_before_install_or_update(self):
        for name in ('claude', 'claude-code'):
            with self.subTest(name=name), patch.object(api_install, 'Device') as device:
                with self.assertRaises(WizardError):
                    api_install.install(Mock(), '192.168.1.20', name, 'fixture-key-123456', 'fixture')
                with self.assertRaises(WizardError):
                    api_install.update(Mock(), '192.168.1.20', name)
                with self.assertRaises(WizardError):
                    app_install.install_application(Mock(), '192.168.1.20', name, {})
                with self.assertRaises(WizardError):
                    app_updates.update_application(Mock(), '192.168.1.20', name)
                device.assert_not_called()

    def test_retained_providers_remain_available(self):
        self.assertEqual(set(api_install.NAMES), {'deepseek', 'gemini'})
        for name in api_install.NAMES:
            self.assertIn(name, app_updates.NAMES)
            api_install.validate_options(name, 'fixture-key-123456', api_install.DEFAULT_MODELS[name])

    def test_inventory_only_exposes_retained_providers(self):
        result = inventory.credentials_summary({}, {}, {}, {}, {
            'claude': {'api_key': 'old-private-key'},
            'deepseek': {'api_key': 'fixture-secret', 'model': 'fixture-model'},
        })
        indexed = {item['id']: item for item in result}
        self.assertNotIn('claude', indexed)
        self.assertTrue(indexed['deepseek']['authorized'])
        self.assertIn('gemini', indexed)
        self.assertNotIn('fixture-secret', str(result))


if __name__ == '__main__':
    unittest.main()
