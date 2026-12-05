"""Failure and restart tests for a job-bound binary move, without device writes."""
import hashlib,io,json,tarfile,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import core,bridge_parking as parking
from lifecycle import shutdown_status

DATA=b'fixture-ELF-binary';DIGEST=hashlib.sha256(DATA).hexdigest()
class Device:
    def __init__(self,case):self.case=case;self.present=True;self.running=True;self.firmware='old';self.enabled=False;self.recovery=False;self.free_before=1024;self.free_after=100000;self.fail_remove=False;self.fail_put=False;self.other_sha=False;self.commands=[]
    def identity(self):return {'device_id':'fixture','firmware':self.firmware}
    def put(self,path,dest):
        if self.fail_put:raise core.WizardError('transfer failed')
        assert Path(path).read_bytes()==DATA
    def run(self,cmd,**kw):
        self.commands.append(cmd)
        if cmd=='cat '+core.Q+'/version_full':return self.firmware.encode()
        if cmd=='fw_printenv -n boot_to_recovery':return b'1' if self.recovery else b'0'
        if cmd=='cat '+core.Q+'/launch.json':return b'--updatesd' if self.enabled else b'{}'
        if cmd=='ps w':return b'updatesd --updatesd' if self.enabled else b''
        if 'CONSUMED_OTA_REMOVED' in cmd:return b'CONSUMED_OTA_REMOVED'
        if 'BRIDGE_RETURN_PATH_OK' in cmd:return b'BRIDGE_RETURN_PATH_OK'
        if cmd=='df -k /data':return ('Filesystem Blocks Used Available\n/data 100000 0 '+str(self.free_before if self.present else self.free_after)).encode()
        if cmd.startswith('if test -e '):return ((DIGEST if not self.other_sha else 'f'*64)+' active').encode() if self.present else b''
        if cmd=='sha256sum /data/opt/quasar-bridge/config.json':return (core.sha(self.case.folder/'bridge.config.json')+' config').encode()
        if cmd=='sha256sum /data/opt/quasar-bridge/runtime.env':return (core.sha(self.case.folder/'bridge.env')+' env').encode()
        if cmd.startswith('sha256sum '):return ((DIGEST if not self.other_sha else 'f'*64)+' active').encode()
        if cmd=='cat /data/opt/quasar-bridge/config.json':return b'{}'
        if cmd.endswith('control.sh stop'):
            assert parking.local_binary(self.case.c,self.case.j).read_bytes()==DATA
            assert json.loads((self.case.folder/'job.json').read_text())['bridge_parking']['state']=='parking'
            self.running=False;return b''
        if 'BRIDGE_PARKED' in cmd:
            if self.fail_remove:raise core.WizardError('busy')
            assert not self.running;self.present=False;return b'BRIDGE_PARKED'
        if 'mv ' in cmd and '.wizard-return-' in cmd:self.present=True;return b''
        if 'control.sh start' in cmd:self.running=True;return b''
        if 'healthz' in cmd:return b'{"status":"ok"}' if self.present and self.running else b'{"status":"bad"}'
        return b''
    shell=run

class ParkingTests(unittest.TestCase):
    def test_adb_checks_config_and_env_hashes_without_normalizing_crlf(self):
        self.parked();(self.folder/'bridge.config.json').write_bytes(b'{\r\n}\r\n');(self.folder/'bridge.env').write_bytes(b'X=1\r\n')
        parking.restore(self.c,self.j,self.d,adb=True,start=False)
        self.assertEqual(self.j['bridge_parking']['state'],'returned')
        self.assertNotIn('cat /data/opt/quasar-bridge/config.json',self.d.commands)
        self.assertIn('sha256sum /data/opt/quasar-bridge/runtime.env',self.d.commands)
    def test_adb_path_guard_requires_marker_before_any_binary_transfer(self):
        self.parked();self.d.firmware='new';original=self.d.run
        def run(cmd,**kw):return b'' if 'BRIDGE_RETURN_PATH_OK' in cmd else original(cmd,**kw)
        self.d.shell=run
        with patch.object(self.d,'put') as put:
            with self.assertRaisesRegex(core.WizardError,'безопасный путь'):parking.restore(self.c,self.j,self.d,adb=True,start=False)
            put.assert_not_called()
    def test_pc_file_return_removes_only_hashed_consumed_image_before_binary_transfer(self):
        self.parked();self.d.firmware='new';self.j.update(method='pc-file',package_sha256='b'*64)
        parking.restore(self.c,self.j,self.d,adb=True,start=False)
        cleanup=next(x for x in self.d.commands if 'CONSUMED_OTA_REMOVED' in x)
        self.assertIn('b'*64,cleanup);self.assertIn('test ! -L',cleanup);self.assertNotIn('rm -rf',cleanup)
        self.assertIn('/data/opt/pc-ota-'+self.j['id']+'/update.swu',cleanup)
        self.assertLess(self.d.commands.index(cleanup),next(i for i,x in enumerate(self.d.commands) if 'mv ' in x and '.wizard-return-' in x))
    def test_pc_file_return_does_not_remove_image_on_old_firmware(self):
        self.parked();self.j.update(method='pc-file',package_sha256='b'*64)
        with self.assertRaisesRegex(core.WizardError,'новая прошивка'):parking.restore(self.c,self.j,self.d,adb=True,start=False)
        self.assertFalse(any('CONSUMED_OTA_REMOVED' in x for x in self.d.commands))
    def test_pc_file_return_needs_confirmed_consumed_image_cleanup(self):
        self.parked();self.d.firmware='new';self.j.update(method='pc-file',package_sha256='b'*64);original=self.d.run
        def run(cmd,**kw):return b'' if 'CONSUMED_OTA_REMOVED' in cmd else original(cmd,**kw)
        self.d.shell=run
        with self.assertRaisesRegex(core.WizardError,'пакет не удалён'):parking.restore(self.c,self.j,self.d,adb=True,start=False)
        self.assertFalse(self.d.present)
    def test_restore_waits_for_health_instead_of_accepting_a_start_race(self):
        self.parked();original=self.d.run;remaining=[2]
        def run(cmd,**kw):
            if 'healthz' in cmd and remaining[0]>0:remaining[0]-=1;raise core.WizardError('not ready')
            return original(cmd,**kw)
        self.d.run=run
        with patch('bridge_parking.time.sleep') as sleep:parking.restore(self.c,self.j,self.d)
        self.assertEqual(sleep.call_count,2);self.assertEqual(self.j['bridge_parking']['state'],'restored')
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.c=core.Coordinator(self.tmp.name)
        self.j={'id':'a'*32,'host':'192.168.1.2','device_id':'fixture','before':'old','target':'new','bridge_present':True,'bridge_sha256':DIGEST,'phase':'prepared'}
        self.c.jobs[self.j['id']]=self.j;self.c.profiles[self.j['host']]={};self.folder=self.c.jobdir(self.j);self.folder.mkdir(parents=True)
        (self.folder/'bridge.config.json').write_bytes(b'{}');self.archive();self.d=Device(self);self.c.assert_adb_identity=Mock()
    def archive(self,duplicate=False,link=False,data=DATA):
        p=self.folder/'backup.PRIVATE.tar'
        with tarfile.open(p,'w:') as tf:
            for _ in range(2 if duplicate else 1):
                item=tarfile.TarInfo(parking.MEMBER);item.size=len(data)
                if link:item.type=tarfile.SYMTYPE;item.linkname='elsewhere';item.size=0
                tf.addfile(item,None if link else io.BytesIO(data))
        self.j['backup_sha256']=core.sha(p)
    def parked(self):parking.park_if_needed(self.c,self.j,self.d,8*1048576,True)
    def test_verified_copy_and_intent_precede_unlink(self):
        self.parked();self.assertFalse(self.d.present);self.assertEqual(self.j['bridge_parking']['state'],'parked');self.assertEqual((self.folder/'bridge-parking.bin').read_bytes(),DATA)
    def test_enough_space_does_not_stop_or_remove_binary(self):
        self.d.free_before=100000;self.assertFalse(parking.park_if_needed(self.c,self.j,self.d,8*1048576,True));self.assertTrue(self.d.running);self.assertNotIn('bridge_parking',self.j)
    def test_no_consent_does_not_remove_anything(self):
        self.assertFalse(parking.park_if_needed(self.c,self.j,self.d,8*1048576,False));self.assertTrue(self.d.present);self.assertEqual(self.d.commands,[])
    def test_corrupt_backup_blocks_stop_and_unlink(self):
        (self.folder/'backup.PRIVATE.tar').write_bytes(b'corrupt')
        with self.assertRaises(core.WizardError):self.parked()
        self.assertTrue(self.d.present and self.d.running)
    def test_duplicate_tar_member_is_rejected(self):
        self.archive(duplicate=True)
        with self.assertRaises(core.WizardError):self.parked()
        self.assertTrue(self.d.present and self.d.running)
    def test_tar_link_is_rejected(self):
        self.archive(link=True)
        with self.assertRaises(core.WizardError):self.parked()
    def test_tar_binary_hash_must_match_live_job(self):
        self.archive(data=b'wrong binary')
        with self.assertRaises(core.WizardError):self.parked()
        self.assertTrue(self.d.present and self.d.running)
    def test_insufficient_pc_disk_never_stops_bridge(self):
        with patch('bridge_parking.shutil.disk_usage',return_value=type('Disk',(),{'free':0})()):
            with self.assertRaises(core.WizardError):self.parked()
        self.assertTrue(self.d.present and self.d.running)
    def test_changed_active_binary_is_not_removed(self):
        self.d.other_sha=True
        with self.assertRaises(core.WizardError):self.parked()
        self.assertTrue(self.d.present and self.d.running)
    def test_failed_unlink_restores_running_service(self):
        self.d.fail_remove=True
        with self.assertRaises(core.WizardError):self.parked()
        self.assertTrue(self.d.present and self.d.running);self.assertEqual(self.j['bridge_parking']['state'],'restored')
    def test_if_space_still_insufficient_binary_is_returned(self):
        self.d.free_after=1024
        with self.assertRaises(core.WizardError):self.parked()
        self.assertTrue(self.d.present and self.d.running);self.assertEqual(self.j['bridge_parking']['state'],'restored')
    def test_return_after_confirmed_abort_checks_hash_and_health(self):
        self.parked();parking.restore(self.c,self.j,self.d);self.assertTrue(self.d.present and self.d.running);self.assertEqual(self.j['bridge_parking']['state'],'restored')
    def test_recovery_adb_returns_binary_before_boot_then_keeps_pending(self):
        self.parked();self.d.firmware='new';parking.restore(self.c,self.j,self.d,adb=True,start=False)
        self.assertTrue(self.d.present);self.assertEqual(self.j['bridge_parking']['state'],'returned');self.c.assert_adb_identity.assert_called_once()
        self.assertFalse(shutdown_status({'busy':False,'jobs':[self.j]})['allowed'])
    def test_failed_upload_keeps_copy_and_resumable_state(self):
        self.parked();self.d.fail_put=True
        with self.assertRaises(core.WizardError):parking.restore(self.c,self.j,self.d)
        self.assertEqual(self.j['bridge_parking']['state'],'restoring');self.assertTrue((self.folder/'bridge-parking.bin').is_file());self.assertFalse(self.d.present)
    def test_active_updater_prevents_parking_and_return(self):
        self.d.enabled=True
        with self.assertRaises(core.WizardError):self.parked()
        self.assertTrue(self.d.present)
        self.d.enabled=False;self.parked();self.d.enabled=True
        with self.assertRaises(core.WizardError):parking.restore(self.c,self.j,self.d)
        self.assertFalse(self.d.present)
    def test_recovery_flag_prevents_return(self):
        self.parked();self.d.recovery=True
        with self.assertRaises(core.WizardError):parking.restore(self.c,self.j,self.d)
        self.assertFalse(self.d.present)
    def test_different_replacement_binary_is_not_overwritten(self):
        self.parked();self.d.present=True;self.d.other_sha=True
        with self.assertRaises(core.WizardError):parking.restore(self.c,self.j,self.d)
    def test_restart_loads_intent_and_can_return_from_same_job(self):
        self.parked();new=core.Coordinator(self.tmp.name);j=new.jobs[self.j['id']]
        parking.restore(new,j,self.d);self.assertEqual(j['bridge_parking']['state'],'restored');self.assertTrue(self.d.present)
    def test_new_snapshot_refuses_existing_parked_job(self):
        self.parked()
        with patch.object(self.c,'inspect') as inspect:
            with self.assertRaises(core.WizardError):self.c.snapshot(self.j['host'],'adb')
            inspect.assert_not_called()

if __name__=='__main__':unittest.main()
