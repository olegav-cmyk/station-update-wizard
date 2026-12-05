import json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from Crypto.PublicKey import RSA
import core,native_ota as native

class NativeTests(unittest.TestCase):
    def test_invalid_parking_choice_is_rejected_before_device_access(self):
        with tempfile.TemporaryDirectory() as t,patch.object(native,'Device') as device:
            with self.assertRaises(core.WizardError):native.start(core.Coordinator(t),'job','new',park_bridge='false')
            device.assert_not_called()
    def test_failed_return_during_old_firmware_resume_is_not_swallowed(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);j={'id':'job','host':'192.168.1.2','before':'old','target':'new','adb':'adb','bridge_parking':{'state':'parked'}};c.jobs['job']=j;c.profiles[j['host']]={};adb=Mock();adb.shell.side_effect=[b'old',b'0'];d=Mock();d.read.return_value=b'blocked'
            with patch.object(native,'ADB',return_value=adb),patch.object(c,'assert_adb_identity'),patch.object(native,'Device') as device,patch('bridge_parking.return_before_apply',side_effect=core.WizardError('return-failed')):
                device.return_value.__enter__.return_value=d
                with self.assertRaisesRegex(core.WizardError,'return-failed'):native.monitor(c,'job')
            self.assertEqual(j['phase'],'interrupted')
    @classmethod
    def setUpClass(cls):cls.key=RSA.generate(2048)
    def bundle(self):
        return {'launch.json':json.dumps({'nodes':[{'tasks':[{'arg':['--updatesd']},{'arg':['--platformd'],'keep':42}]}]}).encode(),'device_ota_update.sh':b'/bkupgrade/ota\napply_packed_ota','apply_packed_ota':b'yandex_io_ota.swu\nfw_setenv boot_to_recovery 1','ota_script.pub':self.key.public_key().export_key()}
    def test_native_launch_changes_only_updater(self):
        files=self.bundle();blocked=core.disable_launch(files['launch.json']);native.validate_bundle(files,blocked)
        other=json.loads(blocked);other['nodes'][0]['tasks'][0]['keep']=43
        with self.assertRaisesRegex(core.WizardError,'отличается'):native.validate_bundle(files,json.dumps(other))
    def test_blocked_script_and_private_key_refused(self):
        files=self.bundle();blocked=core.disable_launch(files['launch.json']);files['apply_packed_ota']=b'exit 1'
        with self.assertRaises(core.WizardError):native.validate_bundle(files,blocked)
        files=self.bundle();files['ota_script.pub']=self.key.export_key()
        with self.assertRaises(core.WizardError):native.validate_bundle(files,blocked)
    def test_confirmation_before_any_device_access(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);c.jobs['job']={'phase':'prepared','target':'new'}
            with patch.object(native,'Device',side_effect=AssertionError('must not connect')),self.assertRaisesRegex(core.WizardError,'полную'):native.start(c,'job','wrong')
    def test_native_start_uploads_only_controls_and_never_pc_firmware(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);j={'id':'a'*32,'phase':'prepared','host':'192.168.1.2','device_id':'fixture','before':'old','target':'new','platform':'yandexmini_2','adb':'adb','bridge_sha256':'bridge-hash'};c.jobs[j['id']]=j;c.profiles[j['host']]={}
            f=c.jobdir(j);f.mkdir(parents=True);(f/'backup.PRIVATE.tar').write_bytes(b'backup');j['backup_sha256']=core.sha(f/'backup.PRIVATE.tar')
            files=self.bundle();(f/'launch.before.json').write_bytes(core.disable_launch(files['launch.json']));(f/'bridge.config.json').write_bytes(b'{}');(f/'native-before').mkdir()
            for name,data in files.items():(f/'native-before'/name).write_bytes(data)
            core.save(f/'native-before/manifest.json',{'device_id':'fixture','firmware':'old','sha256':{n:core.sha(f/'native-before'/n) for n in files}})
            c.check_update=Mock(return_value={'firmware':'old','update':{'version':'new'}});c.offer=Mock(return_value={'offer':{'crc32':42}})
            d=Mock();d.identity.return_value={'device_id':'fixture'};enabled=False
            def run(command):
                nonlocal enabled
                if command.startswith('sh '):enabled=True;return b'NATIVE_OTA_ENABLED'
                if command.startswith('sha256sum'):return b'bridge-hash file'
                return b'0'
            def read(path):
                if path.endswith('config.json'):return b'{}'
                name=path.rsplit('/',1)[-1]
                if name=='launch.json' and not enabled:return (f/'launch.before.json').read_bytes()
                return files[name]
            d.run.side_effect=run;d.read.side_effect=read
            with patch.object(native,'Device') as factory,patch.object(native,'ADB'),patch.object(c,'assert_adb_identity'),patch.object(native,'verify_package',return_value={'bytes':68813824}) as verify,patch.object(native,'monitor') as monitor:
                factory.return_value.__enter__.return_value=d;native.start(c,j['id'],'new',park_bridge=getattr(self,'parking_override',False))
                verify.assert_called_once();monitor.assert_called_once_with(c,j['id'])
            d.put_firmware.assert_not_called();self.assertEqual(len(d.put.call_args_list),5)
            self.assertTrue(all(not x.args[1].endswith(('.swu','.img')) for x in d.put.call_args_list));self.assertEqual(j['method'],'native-ota');self.assertIn('reboot',d.client.exec_command.call_args.args[0])
    def test_native_passes_parking_option_before_enabling_ota(self):
        self.parking_override=True
        def park(c,j,d,size,consent):
            self.assertTrue(consent);self.assertEqual(size,68813824);d.put.assert_not_called();return True
        with patch('bridge_parking.park_if_needed',side_effect=park) as call:self.test_native_start_uploads_only_controls_and_never_pc_firmware()
        self.assertEqual(call.call_count,1)
    def test_aborted_ota_does_not_hide_bridge_restore_failure(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);j={'id':'job','host':'192.168.1.2','before':'old','target':'new','remote_stage':'/data/opt/test','bridge_parking':{'state':'parked'}};c.profiles[j['host']]={};c.jobdir(j).mkdir(parents=True);d=Mock();d.identity.return_value={'firmware':'old'}
            d.run.side_effect=lambda cmd:b'0' if cmd=='fw_printenv -n boot_to_recovery' else b'123 root /system/vendor/quasar/maind --updatesd' if cmd=='ps w' else b'NATIVE_OTA_STOPPED' if cmd.startswith('sh ') else b''
            d.read.side_effect=lambda path:b'ubi0:rootfs / ubifs ro,' if path=='/proc/mounts' else b'blocked'
            with patch.object(native,'Device') as factory,patch.object(native.time,'sleep'),patch('bridge_parking.return_before_apply',side_effect=core.WizardError('restore-failed')):
                factory.return_value.__enter__.return_value=d
                with self.assertRaisesRegex(core.WizardError,'restore-failed'):native.stop_before_apply(c,j)
            self.assertNotEqual(j.get('phase'),'native_failed');self.assertEqual(d.client.exec_command.call_count,1)
    def test_force_check_wire_contract(self):
        self.assertEqual(native.force_message(),bytes.fromhex('e20f0308ac02e80ff501'))
    def test_bundle_bound_to_full_version_and_device(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);job={'id':'new','device_id':'device','before':'current'};f=c.jobdir(job);f.mkdir(parents=True)
            files=self.bundle();(f/'launch.before.json').write_bytes(core.disable_launch(files['launch.json']))
            old={'id':'old','device_id':'other-device','target':'current'};c.jobs['old']=old;prior=c.jobdir(old)/'native-new';prior.mkdir(parents=True)
            for name,data in files.items():(prior/name).write_bytes(data)
            d=Mock();d.run.return_value=b'';d.read.side_effect=core.WizardError('not found')
            self.assertFalse(native.capture_bundle(c,d,job))
            old['device_id']='device';old['target']='different';self.assertFalse(native.capture_bundle(c,d,job))
            old['target']='current';self.assertTrue(native.capture_bundle(c,d,job));m=json.loads((f/'native-before/manifest.json').read_text())
            self.assertEqual(m['firmware'],'current');self.assertEqual(m['device_id'],'device')
    def test_new_system_recovered_once_and_error_propagates(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);c.jobs['job']={'id':'job','host':'192.168.1.2','adb':'adb','target':'new'}
            adb=Mock();adb.shell.side_effect=[b'new',b'0']
            with patch.object(native,'ADB',return_value=adb),patch.object(c,'assert_adb_identity'),patch.object(c,'record'),patch.object(c,'recover',side_effect=core.WizardError('restore-failed')) as recover:
                with self.assertRaisesRegex(core.WizardError,'restore-failed'):native.monitor(c,'job')
                self.assertEqual(recover.call_count,1)
    def test_legacy_recovery_bundle_requires_exact_version_and_matching_launch(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);job={'id':'new','device_id':'device','before':'current'};f=c.jobdir(job);f.mkdir(parents=True)
            files=self.bundle();(f/'launch.before.json').write_bytes(core.disable_launch(files['launch.json']))
            directory='/data/opt/old-recovery/after-update';paths={directory+'/'+native.LEGACY_FILES[n]:data for n,data in files.items()}
            witness=directory+'/quasar.native-new.private.cfg';paths[witness]=json.dumps({'common':{'softwareVersion':'wrong'}}).encode()
            d=Mock();d.run.side_effect=lambda cmd:(witness+'\n').encode() if '-name quasar.native-new.private.cfg' in cmd else b''
            def read(path):
                if path not in paths:raise core.WizardError('missing')
                return paths[path]
            d.read.side_effect=read
            self.assertFalse(native.capture_bundle(c,d,job))
            paths[witness]=json.dumps({'common':{'softwareVersion':'current'}}).encode()
            paths[directory+'/launch.native-new.json']=json.dumps({'nodes':[{'tasks':[{'arg':['--updatesd']},{'arg':['--different']}]}]}).encode()
            self.assertFalse(native.capture_bundle(c,d,job))
            paths[directory+'/launch.native-new.json']=files['launch.json'];self.assertTrue(native.capture_bundle(c,d,job))
            manifest=json.loads((f/'native-before/manifest.json').read_text());self.assertEqual(manifest['device_id'],'device');self.assertEqual(manifest['firmware'],'current')
    def test_missing_originals_are_recorded_before_any_device_mutation(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);j={'id':'job','host':'192.168.1.20','phase':'prepared','before':'current','target':'new'};c.jobs[j['id']]=j;f=c.jobdir(j);f.mkdir(parents=True)
            (f/'backup.PRIVATE.tar').write_bytes(b'backup');j['backup_sha256']=core.sha(f/'backup.PRIVATE.tar')
            with patch.object(native,'Device',side_effect=AssertionError('no device mutation')),self.assertRaisesRegex(core.WizardError,'OTA не запускалось'):native.start(c,j['id'],'new')
            saved=json.loads((f/'job.json').read_text());self.assertEqual(saved['phase'],'prepared');self.assertIn('current',saved['last_error'])
    def test_never_stops_recovery_in_progress(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);j={'id':'job','host':'192.168.1.2','before':'old','remote_stage':'/data/opt/test','target':'new'};c.profiles[j['host']]={}
            d=Mock();d.identity.return_value={'firmware':'old'};d.run.return_value=b'1'
            with patch.object(native,'Device') as factory:
                factory.return_value.__enter__.return_value=d;self.assertFalse(native.stop_before_apply(c,j))
            self.assertEqual(d.run.call_count,1);d.put.assert_not_called()
    def test_running_applier_is_not_interrupted_or_deleted(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);j={'id':'job','host':'192.168.1.2','before':'old','remote_stage':'/data/opt/test','target':'new'};c.profiles[j['host']]={}
            d=Mock();d.identity.return_value={'firmware':'old'}
            d.run.side_effect=[b'0',b'123 root /system/vendor/quasar/maind --updatesd',b'',b'124 root sh /system/vendor/quasar/device_ota_update.sh package',b'']
            with patch.object(native,'Device') as factory:
                factory.return_value.__enter__.return_value=d;self.assertFalse(native.stop_before_apply(c,j))
            commands=[x.args[0] for x in d.run.call_args_list];self.assertEqual(commands[-1],'kill -CONT 123');self.assertFalse(any('rm -f' in x for x in commands));d.put.assert_not_called()
    def test_stopped_download_restores_block_and_confirms_reboot(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);j={'id':'job','host':'192.168.1.2','before':'old','remote_stage':'/data/opt/test','target':'new'};c.profiles[j['host']]={};c.jobdir(j).mkdir(parents=True)
            d=Mock();d.identity.return_value={'firmware':'old'}
            def run(command):
                if command=='fw_printenv -n boot_to_recovery':return b'0'
                if command=='ps w':return b'123 root /system/vendor/quasar/maind --updatesd'
                if command.startswith('sh '):return b'NATIVE_OTA_STOPPED'
                return b''
            d.run.side_effect=run;d.read.side_effect=lambda p:b'ubi0:rootfs / ubifs ro,relatime 0 0' if p=='/proc/mounts' else b'blocked launch'
            with patch.object(native,'Device') as factory,patch.object(native.time,'sleep'):
                factory.return_value.__enter__.return_value=d;self.assertTrue(native.stop_before_apply(c,j))
            commands=[x.args[0] for x in d.run.call_args_list];self.assertEqual([x for x in commands if 'rm -f' in x],['rm -f /bkupgrade/update_new.img; sync'])
            self.assertLess(commands.index('kill -KILL 123'),commands.index('rm -f /bkupgrade/update_new.img; sync'));self.assertEqual(j['phase'],'native_failed')
    def test_native_start_never_accepts_completed_job(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);c.jobs['job']={'phase':'complete','target':'new'}
            with patch.object(native,'Device',side_effect=AssertionError('must not connect')),self.assertRaisesRegex(core.WizardError,'подготовьте'):native.start(c,'job','new')

if __name__=='__main__':unittest.main()
