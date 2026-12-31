import json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from core import WizardError
from bridge_staging import cleanup_stage,cleanup_installers

SHA='a'*64;STAGE='/data/opt/wizard-app-'+'b'*32
class StagingTests(unittest.TestCase):
    def test_sweep_automatically_cleans_prior_installer_and_root_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=self.device();d.identity.return_value={'device_id':'fixture'};app=Mock();app.coordinator.jobs={}
            files=[{'path':STAGE+'/package/bin/quasar-bridge','category':'Неиспользуемая копия программы'},{'path':'root-stage-fixture','category':'Неиспользуемая копия программы'},{'path':'log-fixture','category':'Старый журнал'},{'path':'ota-fixture','category':'Пакет завершённого задания OTA'}]
            with patch('cleanup.preview',side_effect=[{'id':'plan','files':files},{'id':'empty','files':[]}]),patch('cleanup.clean',return_value={'removed':2,'skipped':0}) as clean:
                cleanup_installers(app,'host',d,SHA,Path(tmp))
            clean.assert_called_once_with(app,'host','plan',[STAGE+'/package/bin/quasar-bridge','root-stage-fixture'])
            self.assertTrue(json.loads((Path(tmp)/'installer-sweep.json').read_text())['complete'])
    def test_sweep_does_not_repeat_occupied_files_or_roll_back_bridge(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=self.device();d.identity.return_value={'device_id':'fixture'};app=Mock();app.coordinator.jobs={};app.warning=''
            with patch('cleanup.preview',return_value={'id':'plan','files':[{'path':'occupied-fixture','category':'Неиспользуемая копия программы'}]}),patch('cleanup.clean',return_value={'removed':0,'skipped':1}) as clean:
                reports=cleanup_installers(app,'host',d,SHA,Path(tmp))
            self.assertEqual(reports,[{'removed':0,'skipped':1}]);self.assertEqual(clean.call_count,1)
            sweep=json.loads((Path(tmp)/'installer-sweep.json').read_text());self.assertFalse(sweep['complete']);self.assertIn('занятые',sweep['reason'])
            self.assertIn('Bridge установлен и проверен',app.warning);self.assertIn('занятые',app.warning)
            self.assertEqual(app.event.call_args.args[1]['message'],app.warning)
            self.assertFalse(any('control.sh stop' in c.args[0] for c in d.run.call_args_list))
    def test_endless_leftovers_stop_after_ten_batches_with_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=self.device();d.identity.return_value={'device_id':'fixture'};app=Mock();app.coordinator.jobs={};app.warning=''
            with patch('cleanup.preview',return_value={'id':'plan','files':[{'path':'endless-fixture','category':'Установочный архив Bridge'}]}),patch('cleanup.clean',return_value={'removed':1,'skipped':0}) as clean:
                cleanup_installers(app,'host',d,SHA,Path(tmp))
            self.assertEqual(clean.call_count,10);self.assertIn('Слишком много',app.warning);self.assertFalse(json.loads((Path(tmp)/'installer-sweep.json').read_text())['complete'])
    def test_unhealthy_bridge_never_starts_automatic_sweep(self):
        with tempfile.TemporaryDirectory() as tmp,patch('cleanup.preview') as preview,patch('cleanup.clean') as clean:
            with self.assertRaises(WizardError):cleanup_installers(Mock(),'host',self.device(health='bad'),SHA,Path(tmp))
            preview.assert_not_called();clean.assert_not_called()
    def test_archive_failure_is_reported_without_committing_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=self.device();d.identity.return_value={'device_id':'fixture'};app=Mock();app.coordinator.jobs={};app.warning=''
            with patch('cleanup.preview',return_value={'id':'plan','files':[{'path':'fixture','category':'Установочный архив Bridge'}]}),patch('cleanup.clean',side_effect=WizardError('archive-failed')):
                cleanup_installers(app,'host',d,SHA,Path(tmp))
            sweep=json.loads((Path(tmp)/'installer-sweep.json').read_text());self.assertFalse(sweep['complete'])
            self.assertIn('archive-failed',sweep['reason']);self.assertIn('archive-failed',app.warning);self.assertIn('Bridge установлен и проверен',app.warning)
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
