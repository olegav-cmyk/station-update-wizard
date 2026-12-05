import io,json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import core,cleanup

class CleanupTests(unittest.TestCase):
    def test_chatgpt_history_is_not_an_installer_or_cleanup_candidate(self):
        for path in ['/data/opt/quasar-bridge/chatgpt-chats/'+('a'*64)+'.json','/data/opt/quasar-bridge/chatgpt-chats/.chatgpt-chat-fixture']:
            self.assertIsNone(cleanup.category(path,self.info(),[]))
    def test_many_installer_files_use_bounded_dropbear_requests(self):
        paths=['/data/opt/wizard-app-'+format(i,'032x')+'/package/bin/quasar-bridge' for i in range(20)]
        d=Mock();d.run.return_value=b'';cleanup.preview(d,self.info(),[],paths)
        self.assertGreater(d.run.call_count,1)
        self.assertTrue(all(len(c.args[0].encode())<=2800 for c in d.run.call_args_list))
        combined='\n'.join(c.args[0] for c in d.run.call_args_list)
        for path in paths:self.assertIn(path,combined)
    def test_unpacked_installer_files_are_found_without_selecting_live_settings(self):
        base='/data/opt/wizard-app-'+('a'*32)+'/'
        for name in ['install.sh','package/install.sh','package/control.sh','package/docs/nested/guide.md','package/VERSION','package/config.device.example.json']:
            self.assertIsNotNone(cleanup.category(base+name,self.info(),[]),name)
        for name in ['package/config.json','package/auth.json','package/runtime.env','package/docs/../../auth.json','authorized_keys']:
            self.assertIsNone(cleanup.category(base+name,self.info(),[]),name)
    def test_old_installer_copies_are_candidates_but_runtime_and_credentials_are_not(self):
        for path in ['/data/opt/wizard-app-'+('a'*32)+'/package/bin/quasar-bridge','/data/opt/wizard-root-'+('b'*32)+'/dropbear','/data/opt/wizard-root-'+('b'*32)+'/dropbearkey']:
            self.assertIsNotNone(cleanup.category(path,self.info(),[]))
        for path in ['/data/opt/quasar-bridge/app/bin/quasar-bridge','/data/opt/bin/dropbear','/data/opt/wizard-app-'+('a'*32)+'/package/config.json','/data/opt/wizard-root-'+('b'*32)+'/authorized_keys']:
            self.assertIsNone(cleanup.category(path,self.info(),[]))

    path='/data/opt/quasar-bridge/service.log.1'
    host='192.168.1.20'
    def info(self):return {'host':self.host,'device_id':'fixture','firmware':'current'}
    def test_only_known_unused_categories_and_own_finished_ota(self):
        info=self.info();job={'id':'a'*32,'host':self.host,'device_id':'fixture','phase':'complete'};package='/data/opt/pc-ota-'+job['id']+'/update.swu'
        self.assertIsNotNone(cleanup.category(package,info,[job]));self.assertIsNotNone(cleanup.category(self.path,info,[]));self.assertIsNotNone(cleanup.category('/data/opt/quasar-bridge/upgrade082/previous/quasar-bridge',info,[]))
        self.assertIsNotNone(cleanup.category('/data/quasar/daemons_logs/aliced.log.1',info,[]));self.assertIsNone(cleanup.category('/data/quasar/daemons_logs/updatesd.log',info,[]))
        for phase in ['waiting','recovering','interrupted','prepared']:
            job['phase']=phase;self.assertIsNone(cleanup.category(package,info,[job]))
        job['phase']='complete';job['device_id']='other';self.assertIsNone(cleanup.category(package,info,[job]))
        for path in ['/data/opt/quasar-bridge/service.log','/data/opt/quasar-bridge/config.json','/data/opt/alice-expert/auth.json','/data/opt/quasar-bridge/chatgpt-auth.json','/data/opt/codex-root-stage/dropbear','/data/opt/pc-native-ota-'+'a'*32+'/recovery/native-launch.json','/bkupgrade/update_new.img','/data/opt/quasar-bridge/../service.log.1','/root/.ssh/authorized_keys']:
            self.assertIsNone(cleanup.category(path,info,[]),path)
    def test_preview_uses_metadata_without_copy_or_delete(self):
        d=Mock();d.run.return_value=(self.path+'\t456 -rw------- 1 0 0 100 Dec 2 12:00 '+self.path+'\n/data/opt/unknown\t456 -rw------- 1 0 0 200 Dec 2 12:00 /data/opt/unknown\n').encode()
        plan=cleanup.preview(d,self.info(),[],[self.path,'/data/opt/unknown']);self.assertEqual(plan['bytes'],100);self.assertEqual(len(plan['files']),1)
        self.assertNotIn('rm ',d.run.call_args.args[0]);d.read.assert_not_called()
    def scenario(self,t):
        app=Mock();app.private=Path(t);app.coordinator.profiles={self.host:{}};app.coordinator.jobs={}
        data=b'old log data';item={'path':self.path,'bytes':len(data),'category':'log'};plan={'id':'plan','files':[item]};d=Mock();d.identity.return_value=self.info();commands=[]
        def run(command):
            commands.append(command)
            if command=='id -u':return b'0'
            if command=='fw_printenv -n boot_to_recovery':return b'0'
            if command=='ps w':return b'100 root quasar_launcher2'
            if command=='df -k /data':return b'Filesystem 1K-blocks Used Available\n/data 100 40 60'
            return b''
        d.run.side_effect=run;d.read.return_value=b'{"nodes":[]}'
        out=Mock();out.read.side_effect=io.BytesIO(data).read;out.channel.recv_exit_status.return_value=0;d.client.exec_command.return_value=(Mock(),out,Mock())
        return app,d,plan,commands
    def test_verified_archive_precedes_unlink_and_manifest_records_result(self):
        with tempfile.TemporaryDirectory() as t:
            app,d,plan,commands=self.scenario(t)
            def run(command):
                commands.append(command)
                if command=='id -u':return b'0'
                if command=='fw_printenv -n boot_to_recovery':return b'0'
                if command=='ps w':return b''
                if command=='df -k /data':return b'fs blocks used free\n/data 100 40 60'
                if 'rm -f ' in command:
                    folder=next((Path(t)/'space-archives').iterdir());m=json.loads((folder/'manifest.json').read_text());self.assertEqual(core.sha(folder/'0.bin'),m['files'][0]['sha256'])
                return b''
            d.run.side_effect=run
            with patch.object(cleanup,'preview',return_value=plan),patch.object(cleanup,'Device') as factory:
                factory.return_value.__enter__.return_value=d;result=cleanup.clean(app,self.host,'plan',[self.path])
            self.assertEqual(result['removed'],1);self.assertTrue((Path(result['archive_directory'])/'0.bin').exists());self.assertEqual(sum('rm -f ' in c for c in commands),1)
            self.assertFalse(any('rm -rf' in c for c in commands))
    def test_changed_plan_or_unknown_file_never_copies_or_deletes(self):
        with tempfile.TemporaryDirectory() as t:
            app,d,plan,commands=self.scenario(t)
            with patch.object(cleanup,'preview',return_value=plan),patch.object(cleanup,'Device') as factory:
                factory.return_value.__enter__.return_value=d
                with self.assertRaises(core.WizardError):cleanup.clean(app,self.host,'old-plan',[self.path])
                with self.assertRaises(core.WizardError):cleanup.clean(app,self.host,'plan',['/data/opt/quasar-bridge/config.json'])
            d.client.exec_command.assert_not_called();self.assertFalse(any('rm -f ' in c for c in commands))
    def test_failed_copy_preserves_source(self):
        with tempfile.TemporaryDirectory() as t:
            app,d,plan,commands=self.scenario(t);d.client.exec_command.return_value[1].channel.recv_exit_status.return_value=1
            with patch.object(cleanup,'preview',return_value=plan),patch.object(cleanup,'Device') as factory:
                factory.return_value.__enter__.return_value=d
                with self.assertRaisesRegex(core.WizardError,'Копия не завершена'):cleanup.clean(app,self.host,'plan',[self.path])
            self.assertFalse(any('rm -f ' in c for c in commands))
    def test_busy_file_is_skipped_before_copy(self):
        with tempfile.TemporaryDirectory() as t:
            app,d,plan,commands=self.scenario(t);original=d.run.side_effect
            def run(command):
                if '/proc/[0-9]*/fd/' in command:raise core.WizardError('busy file')
                return original(command)
            d.run.side_effect=run
            with patch.object(cleanup,'preview',return_value=plan),patch.object(cleanup,'Device') as factory:
                factory.return_value.__enter__.return_value=d;result=cleanup.clean(app,self.host,'plan',[self.path])
            self.assertEqual(result['skipped'],1);self.assertEqual(result['removed'],0);d.client.exec_command.assert_not_called()
    def test_unfinished_ota_and_running_applier_block_cleanup(self):
        with tempfile.TemporaryDirectory() as t:
            app,d,plan,commands=self.scenario(t);app.coordinator.jobs={'job':{'host':self.host,'phase':'interrupted'}}
            with self.assertRaises(core.WizardError):cleanup.guards(d,app.coordinator,self.host)
            app.coordinator.jobs={};original=d.run.side_effect;d.run.side_effect=lambda command:b'120 root /usr/bin/apply_packed_ota file' if command=='ps w' else original(command)
            with self.assertRaises(core.WizardError):cleanup.guards(d,app.coordinator,self.host)

if __name__=='__main__':unittest.main()
