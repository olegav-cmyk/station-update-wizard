import json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
from core import WizardError
from bridge_staging import cleanup_stage

SHA='a'*64;STAGE='/data/opt/wizard-app-'+'b'*32
class StagingTests(unittest.TestCase):
    def device(self,health='ok',digest=SHA,ota=b'0',result=b'STAGE_REMOVED'):
        d=Mock();d.run.side_effect=lambda cmd,**kw:json.dumps({'status':health}).encode() if 'healthz' in cmd else (digest+' active').encode() if cmd.startswith('sha256sum ') else ota if cmd=='fw_printenv -n boot_to_recovery' else result
        return d
    def test_only_owned_exact_uuid_path_is_allowed(self):
        d=self.device()
        for path in ['/data','/data/opt','/data/opt/wizard-app-*',STAGE+'/../quasar-bridge',STAGE+'/package']:
            with self.assertRaises(WizardError):cleanup_stage(d,path,SHA,Path('.'))
        d.run.assert_not_called()
    def test_unhealthy_changed_or_updating_bridge_keeps_staging(self):
        for d in [self.device(health='bad'),self.device(digest='c'*64),self.device(ota=b'1')]:
            with self.assertRaises(WizardError):cleanup_stage(d,STAGE,SHA,Path('.'))
            self.assertFalse(any('rm -rf' in call.args[0] for call in d.run.call_args_list))
    def test_cleanup_after_health_has_canonical_symlink_and_usage_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=self.device();r=cleanup_stage(d,STAGE,SHA,Path(tmp));script=d.run.call_args.args[0]
            self.assertIn('readlink -f',script);self.assertIn('test ! -L',script);self.assertIn('bridge.previous',script);self.assertIn('/proc/',script);self.assertIn('/etc/init.d/',script);self.assertTrue(r['removed']);self.assertTrue((Path(tmp)/'staging-cleanup.json').exists())
    def test_failed_guard_does_not_record_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=self.device(result=b'GUARD_FAILED')
            with self.assertRaises(WizardError):cleanup_stage(d,STAGE,SHA,Path(tmp))
            self.assertFalse((Path(tmp)/'staging-cleanup.json').exists())
    def test_already_absent_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:self.assertTrue(cleanup_stage(self.device(result=b'STAGE_ABSENT'),STAGE,SHA,Path(tmp))['already_absent'])

if __name__=='__main__':unittest.main()
