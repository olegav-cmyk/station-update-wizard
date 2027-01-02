import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app_batch import run_batch
from core import WizardError


def station(**overrides):
    info = {
        'programs_verified': True,
        'bridge': '',
        'programs': [{'id': 'chatgpt', 'installed': False}, {'id': 'expert', 'installed': False},
                     {'id': 'deepseek', 'installed': False}, {'id': 'gemini', 'installed': False}],
        'additional_programs': [],
    }
    info.update(overrides)
    app = SimpleNamespace(
        coordinator=SimpleNamespace(profiles={'192.168.1.30': {'host': '192.168.1.30'}}, devices={'192.168.1.30': info}),
        warning='',
    )
    app.event = Mock()
    app.refresh = Mock()
    return app


class ProgramsBatchTests(unittest.TestCase):
    def test_bulk_install_rebuilds_bridge_updates_installed_and_lists_pending(self):
        app = station(bridge='0.8.2', programs=[
            {'id': 'chatgpt', 'installed': True},
            {'id': 'deepseek', 'installed': False},
            {'id': 'expert', 'installed': False},
            {'id': 'gemini', 'installed': False},
        ])
        with patch('app_updates.update_application') as update, patch('app_install.install_application') as install:
            result = run_batch(app, '192.168.1.30', 'install', ['deepseek', 'chatgpt'])
        update.assert_any_call(app, '192.168.1.30', 'bridge')
        update.assert_any_call(app, '192.168.1.30', 'chatgpt')
        install.assert_not_called()
        self.assertIn('Quasar Bridge (пересобран)', result['done'])
        self.assertIn('ChatGPT', result['done'])
        self.assertTrue(any('DeepSeek' in item for item in result['pending']))
        self.assertIn('Требует настройки', result['warning'])
        self.assertEqual(app.event.call_count, 2)

    def test_bulk_install_installs_missing_bridge_for_selected_assistant(self):
        app = station(bridge='')
        with patch('app_updates.update_application') as update, patch('app_install.install_application') as install:
            result = run_batch(app, '192.168.1.30', 'install', ['gemini'])
        install.assert_called_once_with(app, '192.168.1.30', 'bridge', {})
        update.assert_not_called()
        self.assertEqual(result['done'], ['Quasar Bridge'])
        self.assertTrue(any('Google Gemini' in item for item in result['pending']))

    def test_bridge_only_rebuilds_without_other_apps(self):
        app = station(bridge='0.8.2')
        with patch('app_updates.update_application') as update, patch('app_install.install_application') as install:
            result = run_batch(app, '192.168.1.30', 'install', ['bridge'])
        update.assert_called_once_with(app, '192.168.1.30', 'bridge')
        install.assert_not_called()
        self.assertEqual(result['warning'], '')
        self.assertIn('Quasar Bridge (пересобран)', result['message'])

    def test_amnezia_alone_does_not_force_bridge(self):
        app = station(bridge='')
        with patch('app_updates.update_application') as update, patch('app_install.install_application') as install:
            result = run_batch(app, '192.168.1.30', 'install', ['amnezia'])
        update.assert_not_called()
        install.assert_not_called()
        self.assertTrue(any('AmneziaWG' in item for item in result['pending']))

    def test_install_failure_is_reported_without_hiding_other_results(self):
        app = station(bridge='0.8.2', programs=[{'id': 'chatgpt', 'installed': True}])
        def fail(target, host, name):
            if name == 'chatgpt':
                raise WizardError('нет ответа')
            return {}
        with patch('app_updates.update_application', side_effect=fail):
            result = run_batch(app, '192.168.1.30', 'install', ['chatgpt'])
        self.assertEqual(result['done'], ['Quasar Bridge (пересобран)'])
        self.assertTrue(any('ChatGPT' in item and 'нет ответа' in item for item in result['failed']))
        self.assertIn('Ошибки', result['warning'])

    def test_install_only_failure_raises(self):
        app = station(bridge='', programs=[{'id': 'chatgpt', 'installed': True}])
        with patch('app_updates.update_application', side_effect=[WizardError('bridge fail'), WizardError('chatgpt fail')]):
            with self.assertRaises(WizardError) as error:
                run_batch(app, '192.168.1.30', 'install', ['chatgpt'])
        self.assertIn('Quasar Bridge', str(error.exception))

    def test_bulk_remove_selected_programs_and_keeps_bridge(self):
        app = station(bridge='0.8.2', programs=[
            {'id': 'chatgpt', 'installed': True}, {'id': 'expert', 'installed': False},
            {'id': 'deepseek', 'installed': True}, {'id': 'gemini', 'installed': False},
        ])
        with patch('removal.remove') as remove:
            result = run_batch(app, '192.168.1.30', 'remove', ['chatgpt', 'deepseek', 'bridge'], 'bulk')
        remove.assert_any_call(app, '192.168.1.30', 'chatgpt', 'chatgpt')
        remove.assert_any_call(app, '192.168.1.30', 'deepseek', 'deepseek')
        self.assertEqual(remove.call_count, 2)
        self.assertEqual(result['removed'], ['ChatGPT', 'DeepSeek'])
        self.assertTrue(any('Quasar Bridge' in item for item in result['skipped']))
        self.assertIn('Quasar Bridge (не удаляется)', result['warning'])

    def test_bulk_remove_requires_confirmation_and_removable_app(self):
        app = station(bridge='0.8.2')
        with self.assertRaises(WizardError):
            run_batch(app, '192.168.1.30', 'remove', ['chatgpt'], '')
        with self.assertRaises(WizardError):
            run_batch(app, '192.168.1.30', 'remove', ['bridge'], 'bulk')

    def test_validation_of_selection_and_verified_station(self):
        app = station()
        with self.assertRaises(WizardError):
            run_batch(app, '192.168.1.30', 'install', [])
        with self.assertRaises(WizardError):
            run_batch(app, '192.168.1.30', 'install', ['ssh'])
        with self.assertRaises(WizardError):
            run_batch(app, '192.168.1.30', 'delete', ['chatgpt'])
        app.coordinator.devices['192.168.1.30']['programs_verified'] = False
        with self.assertRaises(WizardError):
            run_batch(app, '192.168.1.30', 'install', ['bridge'])


if __name__ == '__main__':
    unittest.main()
