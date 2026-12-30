import json,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,MagicMock,patch
import core

HOST='192.168.1.20';ID='FIXTURE';FW='0.369.1.46.4778262943.20261013.299'

def reply(code=0,out=b'0\n',err=b''):return subprocess.CompletedProcess([],code,out,err)

class ADBPreflightTests(unittest.TestCase):
    def test_adb_calls_are_serialized_across_inventory_threads(self):
        import threading,time
        active=[0];peak=[0];lock=threading.Lock()
        def fake(*args,**kwargs):
            with lock:active[0]+=1;peak[0]=max(peak[0],active[0])
            time.sleep(.02)
            with lock:active[0]-=1
            return reply()
        errors=[]
        def worker():
            try:core.ADB('adb',HOST).call('version')
            except Exception as error:errors.append(error)
        with patch('core.subprocess.run',side_effect=fake):
            threads=[threading.Thread(target=worker) for _ in range(4)]
            for t in threads:t.start()
            for t in threads:t.join()
        self.assertEqual(errors,[]);self.assertEqual(peak[0],1)
    def test_healthy_transport_is_checked_without_forced_reconnect(self):
        with patch('core.subprocess.run',return_value=reply()) as run:
            core.ADB('adb',HOST).connect()
        self.assertEqual(run.call_count,1);self.assertEqual(run.call_args.args[0],['adb','-P','15046','-s',HOST+':5555','shell','id -u'])
    def test_offline_root_probe_reconnects_only_selected_station(self):
        with patch('core.subprocess.run',side_effect=[reply(1,b'',b'error: device offline'),reply(out=b'connected'),reply()]) as run,patch('core.time.sleep'):
            core.ADB('adb',HOST).connect()
        self.assertEqual(run.call_count,3);self.assertEqual(run.call_args_list[1].args[0],['adb','-P','15046','connect',HOST+':5555'])
        self.assertFalse(any('kill-server' in c.args[0] or 'disconnect' in c.args[0] for c in run.call_args_list))
    def test_non_root_is_never_accepted_or_retried(self):
        with patch('core.subprocess.run',return_value=reply(out=b'2000\n')) as run,self.assertRaisesRegex(core.WizardError,'root ADB'):
            core.ADB('adb',HOST).connect()
        self.assertEqual(run.call_count,1)
    def test_unauthorized_transport_does_not_refresh_or_replace_keys(self):
        with patch('core.subprocess.run',return_value=reply(1,b'',b'error: device unauthorized')) as run,self.assertRaisesRegex(core.ADBError,'авторизация'):
            core.ADB('adb',HOST).connect()
        self.assertEqual(run.call_count,1)
    def test_failed_write_command_is_never_repeated(self):
        with patch('core.subprocess.run',return_value=reply(1,b'',b'error: closed')) as run,self.assertRaises(core.ADBError):
            core.ADB('adb',HOST).shell('sync; reboot')
        self.assertEqual(run.call_count,1)
    def test_retry_bound_and_private_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            a=core.ADB('adb',HOST);a.diagnostics_path=Path(tmp)/'adb.PRIVATE.json'
            with patch('core.subprocess.run',return_value=reply(1,b'',b'error: closed')) as run,patch('core.time.sleep'),self.assertRaisesRegex(core.ADBError,'подключение'):
                a.connect()
            self.assertEqual(run.call_count,3);data=json.loads(a.diagnostics_path.read_text());self.assertEqual(len(data['events']),3);self.assertIn('closed',data['events'][0]['stderr'])
    def test_sensitive_output_is_not_in_error_or_diagnostic(self):
        secret=b'Authorization: Bearer private-token access_token="private-access" password=private-password'
        with tempfile.TemporaryDirectory() as tmp:
            a=core.ADB('adb',HOST);a.diagnostics_path=Path(tmp)/'adb.PRIVATE.json'
            with patch('core.subprocess.run',return_value=reply(1,b'private-stdout',secret)),self.assertRaises(core.ADBError) as error:a.shell('id -u')
            output=str(error.exception)+a.diagnostics_path.read_text()
            for token in ['private-token','private-access','private-password','private-stdout']:self.assertNotIn(token,output)
    def test_arbitrary_shell_body_is_not_logged(self):
        a=core.ADB('adb',HOST)
        with patch('core.subprocess.run',return_value=reply(1,b'',b'echo private-payload: failed')),self.assertRaises(core.ADBError):a.shell('echo private-payload')
        self.assertNotIn('private-payload',json.dumps(a.diagnostics));self.assertTrue(a.diagnostics[0]['stderr_sha256'])
    def test_timeout_has_specific_diagnostic(self):
        with patch('core.subprocess.run',side_effect=subprocess.TimeoutExpired('adb',1)),self.assertRaisesRegex(core.ADBError,'время ожидания'):core.ADB('adb',HOST).shell('id -u')
    def test_missing_binary_is_not_retried(self):
        with patch('core.subprocess.run',side_effect=FileNotFoundError()) as run,self.assertRaisesRegex(core.ADBError,'Platform-Tools'):core.ADB('missing',HOST).connect()
        self.assertEqual(run.call_count,1)

class InventoryPreservationTests(unittest.TestCase):
    def coordinator(self,tmp):
        c=core.Coordinator(tmp);c.profiles[HOST]={'host':HOST,'device_id':ID,'name':'Fixture'};return c
    def device(self,version=FW,uid=b'0'):
        factory=MagicMock();d=factory.return_value.__enter__.return_value;d.identity.return_value={'host':HOST,'device_id':ID,'platform':'yandexmini_2','model':'Fixture','firmware':version,'bridge':'0.8.2'};d.run.return_value=uid;return factory
    def test_identity_probe_keeps_inventory_for_same_device_firmware_and_bridge(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=self.coordinator(tmp);c.devices[HOST]={'device_id':ID,'firmware':FW,'bridge':'0.8.2','root':True,'ssh_connected':True,'programs_verified':True,'programs':[{'id':'chatgpt'}],'ota_blocked':True,'free_bytes':100,'diagnostic_notes':['Нет подтверждённого SSH-доступа. Проверьте ключ.']}
            with patch('core.Device',self.device()):info=c.inspect(HOST)
            self.assertTrue(info['root']);self.assertTrue(info['ssh_connected']);self.assertTrue(info['programs_verified']);self.assertTrue(info['ota_blocked']);self.assertEqual(info['free_bytes'],100);self.assertEqual(info['diagnostic_notes'],[])
    def test_changed_firmware_does_not_inherit_old_programs_or_ota_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=self.coordinator(tmp);c.devices[HOST]={'device_id':ID,'firmware':'old','bridge':'0.8.2','programs_verified':True,'ota_blocked':True}
            with patch('core.Device',self.device()):info=c.inspect(HOST)
            self.assertTrue(info['root']);self.assertTrue(info['ssh_connected']);self.assertFalse(info['programs_verified']);self.assertNotIn('ota_blocked',info)
    def test_live_uid_overrides_cached_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=self.coordinator(tmp);c.devices[HOST]={'device_id':ID,'firmware':FW,'bridge':'0.8.2','root':True}
            with patch('core.Device',self.device(uid=b'2000')):info=c.inspect(HOST)
            self.assertFalse(info['root']);self.assertTrue(info['ssh_connected'])
    def test_readonly_preflight_refuses_other_device_without_any_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=self.coordinator(tmp)
            with patch('core.Device',self.device()),patch('core.ADB') as adb:
                adb.return_value.shell.return_value=b'androidboot.deviceid=OTHER'
                with self.assertRaisesRegex(core.WizardError,'другому устройству'):c.check_adb(HOST,'adb')
                adb.return_value.put.assert_not_called()

if __name__=='__main__':unittest.main()
