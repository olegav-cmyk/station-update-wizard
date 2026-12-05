"""User cancellation checks; no real network or device writes."""
import json,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import core,native_ota as native
from server import Application

class CancelTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.c=core.Coordinator(self.tmp.name);self.j={'id':'a'*32,'host':'192.168.1.2','device_id':'fixture','before':'old','target':'new','phase':'waiting','method':'native-ota','remote_stage':'/data/opt/pc-native-ota-'+'a'*32,'adb':'adb'};self.c.jobs[self.j['id']]=self.j;self.c.profiles[self.j['host']]={};f=self.c.jobdir(self.j);f.mkdir(parents=True)
  for name in ['backup.PRIVATE.tar','launch.before.json','ota.blocked.pub','device.blocked.sh','apply.blocked.sh']:(f/name).write_bytes(b'fixture')
  (f/'native-before').mkdir();(f/'native-before/launch.json').write_bytes(b'--updatesd')
  self.j['backup_sha256']=core.sha(f/'backup.PRIVATE.tar');self.d=Mock();self.d.identity.return_value={'device_id':'fixture','firmware':'old'};self.d.run.side_effect=lambda cmd:b'0' if 'fw_printenv' in cmd else b'';self.d.read.side_effect=lambda path:b'ubi0:rootfs / ubifs ro,relatime 0 0' if path=='/proc/mounts' else b'blocked'
  self.factory=patch.object(native,'Device').start();self.addCleanup(patch.stopall);self.factory.return_value.__enter__.return_value=self.d
 def test_already_blocked_old_system_finishes_without_reboot_or_deletion(self):
  with patch.object(native,'stop_before_apply') as stop:self.assertTrue(native.cancel(self.c,self.j['id']));stop.assert_not_called()
  self.assertEqual(self.j['phase'],'cancelled');self.assertFalse(any('rm ' in x.args[0] or 'kill' in x.args[0] for x in self.d.run.call_args_list))
 def test_new_system_must_resume_not_cancel(self):
  self.d.identity.return_value['firmware']='new';self.assertFalse(native.cancel(self.c,self.j['id']));self.assertEqual(self.j['phase'],'waiting');self.d.put.assert_not_called()
 def test_recovery_flag_prevents_stop(self):
  self.d.run.return_value=b'1';self.d.run.side_effect=None;self.assertFalse(native.cancel(self.c,self.j['id']));self.d.put.assert_not_called()
 def test_applier_prevents_stop(self):
  self.d.run.side_effect=lambda cmd:b'0' if 'fw_printenv' in cmd else b'/usr/bin/apply_packed_ota';self.assertFalse(native.cancel(self.c,self.j['id']));self.d.put.assert_not_called()
 def test_wrong_device_is_rejected(self):
  self.d.identity.return_value['device_id']='other'
  with self.assertRaisesRegex(core.WizardError,'Изменилась колонка'):native.cancel(self.c,self.j['id'])
 def test_changed_enabled_launch_is_not_overwritten(self):
  self.d.read.side_effect=None;self.d.read.return_value=b'--updatesd modified'
  with patch.object(native,'stop_before_apply') as stop:
   with self.assertRaisesRegex(core.WizardError,'запуск изменился'):native.cancel(self.c,self.j['id'])
   stop.assert_not_called()
 def test_bad_backup_is_rejected_before_device(self):
  (self.c.jobdir(self.j)/'backup.PRIVATE.tar').write_bytes(b'changed')
  with self.assertRaisesRegex(core.WizardError,'копия повреждена'):native.cancel(self.c,self.j['id'])
  self.factory.assert_not_called()
 def test_success_waits_for_safe_stop_confirmation(self):
  self.d.read.side_effect=None;self.d.read.return_value=b'--updatesd'
  with patch.object(native,'stop_before_apply',return_value=False):self.assertFalse(native.cancel(self.c,self.j['id']))
  self.assertEqual(self.j['phase'],'waiting')
  with patch.object(native,'stop_before_apply',return_value=True):self.assertTrue(native.cancel(self.c,self.j['id']))
  self.assertEqual(self.j['phase'],'cancelled')
 def test_parked_binary_return_must_succeed_before_cancellation_finishes(self):
  self.j['bridge_parking']={'state':'parked'}
  with patch('bridge_parking.return_before_apply',side_effect=core.WizardError('return failed')):
   with self.assertRaisesRegex(core.WizardError,'return failed'):native.cancel(self.c,self.j['id'])
  self.assertEqual(self.j['phase'],'waiting')
 def test_recovering_job_is_not_cancellable(self):
  self.j['phase']='recovering'
  with self.assertRaisesRegex(core.WizardError,'нельзя остановить'):native.cancel(self.c,self.j['id'])
  self.factory.assert_not_called()
 def test_busy_worker_receives_persistent_request_without_second_thread(self):
  a=object.__new__(Application);a.mutex=threading.RLock();a.coordinator=self.c;a.busy=True;a.operation='update-station';a.operation_host=self.j['host'];a.event=Mock()
  with patch('server.threading.Thread') as thread:Application.start(a,{'action':'cancel-native','job':self.j['id']});thread.assert_not_called()
  self.assertTrue(json.loads((self.c.jobdir(self.j)/'job.json').read_text())['cancel_requested'])
 def test_different_busy_operation_cannot_be_interrupted(self):
  a=object.__new__(Application);a.mutex=threading.RLock();a.coordinator=self.c;a.busy=True;a.operation='install-expert';a.operation_host=self.j['host']
  with self.assertRaisesRegex(core.WizardError,'другой операции'):Application.start(a,{'action':'cancel-native','job':self.j['id']})
  self.assertNotIn('cancel_requested',self.j)
 def test_worker_handles_cancel_before_force_check(self):
  self.j['cancel_requested']=True;adb=Mock();adb.shell.side_effect=[b'old',b'0']
  def cancelled(c,i):c.record(c.jobs[i],'cancelled','Stopped');return True
  with patch.object(native,'ADB',return_value=adb),patch.object(self.c,'assert_adb_identity'),patch.object(native,'cancel',side_effect=cancelled) as cancel,patch.object(native,'force_check') as force,patch.object(native.time,'sleep'):
   native.monitor(self.c,self.j['id'])
  cancel.assert_called_once();force.assert_not_called();self.assertEqual(self.j['phase'],'cancelled')
 def test_ready_new_system_recovers_even_with_pending_cancel(self):
  self.j['cancel_requested']=True;adb=Mock();adb.shell.side_effect=[b'new',b'0']
  with patch.object(native,'ADB',return_value=adb),patch.object(self.c,'assert_adb_identity'),patch.object(native,'cancel') as cancel,patch.object(self.c,'recover') as recover:native.monitor(self.c,self.j['id'])
  cancel.assert_not_called();recover.assert_called_once()

if __name__=='__main__':unittest.main()
