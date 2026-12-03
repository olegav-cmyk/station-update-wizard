import tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import app_updates as u,applications
from core import WizardError,sha

class AppUpdateTests(unittest.TestCase):
    def test_unknown_app_is_rejected_without_device_access(self):
        with patch.object(u,'Device') as d:
            with self.assertRaises(WizardError):u.update_application(Mock(),'192.168.1.20','anything')
            d.assert_not_called()
    def test_pinned_packages_match_bundled_hashes(self):
        for app in ['ssh','amnezia']:
            folder,targets,init,digest=u.support_package(app)
            for name,(_,expected) in targets.items():self.assertEqual(sha(folder/name),expected)
    def support(self,application,current=True,bad_init=False):
        app=Mock();app.private=Path(tempfile.gettempdir());app.settings={'adb':'fixture-adb'};host='192.168.1.20';app.coordinator.profiles={host:{'host':host,'device_id':'FIXTURE123'}}
        folder,targets,init,init_sha=u.support_package(application)
        with patch.object(u,'Device') as device:
            d=device.return_value.__enter__.return_value
            d.identity.return_value={'platform':'yandexmini_2'}
            def run(cmd):
                if cmd=='id -u':return b'0'
                if cmd=='uname -m':return b'aarch64'
                if cmd=='fw_printenv -n boot_to_recovery':return b'0'
                if cmd.startswith('sha256sum '):
                    value=next(digest for path,digest in targets.values() if cmd.endswith(path));return ((value if current else '0'*64)+' file').encode()
                raise AssertionError(cmd)
            d.run.side_effect=run;init_file=folder/('S99zdropbear.fixed' if application=='ssh' else 'S95amneziawg-chatgpt')
            d.read.side_effect=lambda path:b'bad' if bad_init else init_file.read_bytes() if path==init else b'{}'
            if bad_init:
                with self.assertRaises(WizardError):u.update_support(app,host,application)
            elif not current:
                with patch.object(u,'ADB') as adb:
                    adb.return_value.connect.side_effect=WizardError('No backup access')
                    with self.assertRaises(WizardError):u.update_support(app,host,application)
            else:self.assertTrue(u.update_support(app,host,application)['already_current'])
            d.put.assert_not_called();self.assertFalse(any(' stop' in c.args[0] for c in d.run.call_args_list))
    def test_current_ssh_is_not_restarted(self):self.support('ssh')
    def test_current_vpn_is_not_restarted(self):self.support('amnezia')
    def test_ssh_requires_backup_root_adb_before_mutation(self):self.support('ssh',current=False)
    def test_unknown_ssh_init_is_rejected(self):self.support('ssh',bad_init=True)
    def test_chat_only_update_does_not_require_expert(self):
        app=Mock();host='192.168.1.20';app.coordinator.profiles={host:{}}
        with patch.object(u,'Device') as device,patch.object(applications,'install_act_support') as install,patch.object(applications.expert,'Installer') as check:
            d=device.return_value.__enter__.return_value;d.run.side_effect=[b'yes',b''];d.read.return_value=b'OTHER=keep\n';check.return_value.query.return_value={'answer':'4'}
            u.update_application(app,host,'chatgpt');install.assert_called_once_with(app,host,None)
    def test_update_preserves_actual_expert_mode(self):
        app=Mock();host='192.168.1.20';app.coordinator.profiles={host:{}}
        with patch.object(u,'Device') as device,patch.object(applications,'install_act_support') as install,patch.object(applications.expert,'Installer') as check:
            d=device.return_value.__enter__.return_value;d.run.return_value=b'yes';d.read.return_value=b'QUASAR_EXPERT_MODE=act\n';check.return_value.query.return_value={'answer':'4'}
            u.update_application(app,host,'expert');install.assert_called_once_with(app,host,'act')

if __name__=='__main__':unittest.main()
