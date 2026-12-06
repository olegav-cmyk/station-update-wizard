import hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from applications import expert

OLD=b'old fixture binary';OLD_SHA=hashlib.sha256(OLD).hexdigest();ACTIVE='a'*64
REMOTE='/data/opt/quasar-bridge/act-upgrade-'+'b'*32+'/bridge.previous'

class RetirementTests(unittest.TestCase):
    def run_case(self,fail=None):
        with tempfile.TemporaryDirectory() as tmp:
            local=Path(tmp)/'old.bin';deleted=[]
            def command(cmd):
                if cmd.startswith('if test -f '):return b'yes'
                if 'healthz' in cmd:return json.dumps({'status':'bad' if fail=='health' else 'ok'}).encode()
                if cmd=='sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge':return (('c'*64 if fail=='changed' else ACTIVE)+' active').encode()
                if cmd=='fw_printenv -n boot_to_recovery':return b'1' if fail=='ota' else b'0'
                if cmd=='sha256sum '+REMOTE:return (OLD_SHA+' old').encode()
                if cmd=='wc -c < '+REMOTE:return str(len(OLD)).encode()
                if cmd=='cat '+REMOTE:return b'bad' if fail=='copy' else OLD
                if cmd.startswith('test -f '):
                    self.assertIn('/bkupgrade'+REMOTE,cmd);self.assertIn('/proc/[0-9]*/fd',cmd);self.assertIn('test ! -L ',cmd);self.assertIn(' -ef ',cmd)
                    if fail=='in_use':raise expert.WizardError('guard refused')
                    if 'rm -f ' in cmd:
                        self.assertEqual(local.read_bytes(),OLD)
                        self.assertEqual(json.loads(local.with_suffix('.bin.json').read_text())['sha256'],OLD_SHA)
                        deleted.append(cmd)
                    return b''
                raise AssertionError(cmd)
            if fail=='in_use':
                result=expert.archive_previous_bridge(command,REMOTE,local,ACTIVE)
                self.assertFalse(result['removed']);self.assertIn('preserved_reason',result);self.assertFalse(deleted)
            elif fail:
                with self.assertRaises(expert.WizardError):expert.archive_previous_bridge(command,REMOTE,local,ACTIVE)
                self.assertFalse(deleted)
            else:
                result=expert.archive_previous_bridge(command,REMOTE,local,ACTIVE)
                self.assertTrue(result['removed']);self.assertEqual(len(deleted),1)
                self.assertTrue(json.loads(local.with_suffix('.bin.json').read_text())['removed'])
    def test_verified_copy_precedes_delete(self):self.run_case()
    def test_failed_copy_keeps_remote(self):self.run_case('copy')
    def test_unhealthy_keeps_remote(self):self.run_case('health')
    def test_changed_active_keeps_remote(self):self.run_case('changed')
    def test_pending_ota_keeps_remote(self):self.run_case('ota')
    def test_in_use_guard_keeps_remote(self):self.run_case('in_use')
    def test_unknown_paths_rejected(self):
        for path in ['/data/opt/quasar-bridge/app/bin/quasar-bridge',REMOTE+'/../config.json','/etc/init.d/bridge']:
            with self.assertRaises(expert.WizardError):expert.archive_previous_bridge(lambda _:self.fail('remote accessed'),path,'unused',ACTIVE)
    def test_no_pc_space_keeps_remote(self):
        with patch.object(expert.shutil,'disk_usage',return_value=type('Space',(),{'free':0})()):
            self.run_case('space')

class InstallerRetirementTests(unittest.TestCase):
    def perform(self,reboot=True,verify_fail=False,cleanup_fail=False,firmware=None):
        with tempfile.TemporaryDirectory() as tmp:
            package=Path(tmp);binary=b'new fixture';digest=hashlib.sha256(binary).hexdigest()
            (package/'quasar-bridge-arm64').write_bytes(binary);(package/'manifest.json').write_text(json.dumps({'binary_sha256':digest}))
            install=expert.Installer(package,package/'private',{},lambda *a:None);install.connect=Mock(return_value=Mock());commands=[];boots=[]
            def command(c,cmd,*args,**kwargs):
                commands.append(cmd)
                if cmd=='uname -m':return b'aarch64'
                if cmd=='cat /system/vendor/quasar/version_full':return (firmware or next(iter(expert.SUPPORTED_FW))).encode()
                if cmd=='cat /data/opt/quasar-bridge/app/VERSION':return b'0.8.2'
                if cmd.startswith('if test -f '):return b'YES'
                if cmd=='cat /data/opt/quasar-bridge/config.json':return b'{"routing":{"rules":[],"default_route":"yandex"}}'
                if cmd.startswith('cat /data/opt/quasar-bridge/runtime.env'):return b'OTHER=keep\n'
                if cmd=='sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge':return (OLD_SHA+' old').encode()
                if cmd=='sha256sum /data/opt/alice-expert/wizard-bridge.new':return (digest+' new').encode()
                if cmd=='df -k /data':return b'Filesystem 1K-blocks Used Available Use% Mounted\nfixture 200000 1000 199000 1% /data\n'
                if cmd=='cat /proc/sys/kernel/random/boot_id':boots.append(True);return str(len(boots)).encode()
                if cmd.startswith('find '):return REMOTE.encode()
                return b''
            install.command=command
            install.verify=Mock(side_effect=expert.WizardError('verify failed')) if verify_fail else Mock(return_value={'ok':True})
            with patch.object(expert.time,'sleep'),patch.object(expert,'archive_previous_bridge',side_effect=expert.WizardError('disk error') if cleanup_fail else None,return_value={'removed':True}) as retire:
                if verify_fail or cleanup_fail:
                    with self.assertRaises(expert.WizardError):install.apply({'host':'192.168.1.20','name':'Fixture'}, {},{},reboot=reboot)
                else:install.apply({'host':'192.168.1.20','name':'Fixture'}, {},{},reboot=reboot)
                self.assertEqual(retire.call_count,int(reboot and not verify_fail))
                stops=commands.count('sh /data/opt/quasar-bridge/app/control.sh stop')
                self.assertEqual(stops,2 if verify_fail else 1)
    def test_expert_installs_without_firmware_allowlist(self):self.perform(firmware='0.999.1.1.9999999999.20270101.999')
    def test_cleanup_after_verified_reboot(self):self.perform()
    def test_integrated_caller_must_commit_outer_checks(self):self.perform(reboot=False)
    def test_failed_update_keeps_backup(self):self.perform(verify_fail=True)
    def test_cleanup_failure_never_rolls_back_committed_update(self):self.perform(cleanup_fail=True)

if __name__=='__main__':unittest.main()
