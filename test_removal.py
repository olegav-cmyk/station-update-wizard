import copy,io,json,subprocess,tarfile,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import core,removal

class RemovalTests(unittest.TestCase):
    def test_chat_history_belongs_only_to_chatgpt_removal_transaction(self):
        path=removal.BRIDGE+'/chatgpt-chats'
        self.assertIn(path,removal.APPS['chatgpt']['paths'])
        for name in ['expert','amnezia']:self.assertNotIn(path,removal.APPS[name]['paths'])
    def config(self):
        return {'mode':'hybrid','llm_api':'chatgpt','llm_model':'fixture','routing':{'default_route':'yandex','rules':[{'name':'ask_chat','route':'llm'},{'name':'ask_expert','route':'llm'},{'name':'custom','route':'yandex'}]},'llm_strip_prefixes':['спроси у чата','спроси у эксперта','custom'],'local_progress':{'enabled':True}}
    def test_chat_removal_preserves_expert_model_and_custom_routes(self):
        before=self.config();original=copy.deepcopy(before);env='QUASAR_EXPERT_SESSION=/data/opt/alice-expert/session.json\n'
        cfg,newenv=removal.without_app(before,env,'chatgpt');self.assertEqual(before,original);self.assertEqual(newenv,env);self.assertEqual(cfg['llm_model'],'fixture');self.assertEqual([r['name'] for r in cfg['routing']['rules']],['ask_expert','custom']);self.assertNotIn('спроси у чата',cfg['llm_strip_prefixes'])
    def test_expert_removal_preserves_chat_and_unrelated_environment(self):
        cfg,env=removal.without_app(self.config(),'GOMEMLIMIT=64MiB\nexport QUASAR_EXPERT_SESSION=/data/opt/alice-expert/session.json\nOTHER=keep\n','expert')
        self.assertNotIn('QUASAR_EXPERT_SESSION',env);self.assertIn('OTHER=keep',env);self.assertEqual([r['name'] for r in cfg['routing']['rules']],['ask_chat','custom']);self.assertIn('спроси у чата',cfg['llm_strip_prefixes'])
    def test_chat_default_route_returns_to_stock_alice(self):
        cfg=self.config();cfg['routing']['default_route']='llm';after,_=removal.without_app(cfg,'','chatgpt');self.assertEqual(after['routing']['default_route'],'yandex')
    def test_vpn_detaches_only_its_own_proxy(self):
        env='HTTP_PROXY=http://127.0.0.1:8080\nHTTPS_PROXY=https://other.example:443\nNO_PROXY=localhost\n'
        after=removal.vpn_env(env,{'http_listen':'127.0.0.1:8080'});self.assertNotIn('HTTP_PROXY=',after);self.assertIn('HTTPS_PROXY=https://other.example:443',after);self.assertIn('NO_PROXY',after)
        with self.assertRaises(core.WizardError):removal.vpn_env(env,{})
    def test_no_access_before_confirmation_and_pending_update_guard(self):
        app=Mock();app.coordinator.profiles={'192.168.1.20':{}};app.coordinator.jobs={}
        with patch.object(removal,'Device',side_effect=AssertionError('no device access')):
            with self.assertRaises(core.WizardError):removal.remove(app,'192.168.1.20','chatgpt','expert')
            with self.assertRaises(core.WizardError):removal.remove(app,'192.168.1.20','bridge','bridge')
            app.coordinator.jobs={'job':{'host':'192.168.1.20','phase':'waiting'}}
            with self.assertRaisesRegex(core.WizardError,'обновление'):removal.remove(app,'192.168.1.20','expert','expert')
    def test_script_is_scoped_and_rolls_back_on_failure(self):
        stage='/data/opt/wizard-remove-'+'a'*32
        script=removal.removal_script('expert',stage,['/data/opt/alice-expert'],True,True,True,False)
        self.assertIn('trap finish EXIT',script);self.assertIn('mv '+stage+'/removed-0 /data/opt/alice-expert',script);self.assertNotIn('rm -rf',script);self.assertNotIn('S99zdropbear',script);self.assertNotIn('authorized_keys',script)
        self.assertNotIn('remount,rw',script)
        self.assertIn('remount,rw',removal.removal_script('amnezia',stage,removal.APPS['amnezia']['paths'],True,True,True,False))
        with self.assertRaises(core.WizardError):removal.removal_script('expert',stage,[removal.BRIDGE],True,True,True,False)
        with self.assertRaises(core.WizardError):removal.removal_script('expert','/data/opt/../other',[],True,True,True,False)
        bash=Path('C:/Program Files/Git/bin/bash.exe')
        if bash.exists():
            result=subprocess.run([str(bash),'-n'],input=script,text=True,capture_output=True);self.assertEqual(result.returncode,0,result.stderr)
    def test_bad_backup_never_stops_or_moves_applications(self):
        with tempfile.TemporaryDirectory() as t:
            app=Mock();app.private=Path(t);app.coordinator.profiles={'192.168.1.20':{}};app.coordinator.jobs={}
            d=Mock();d.identity.return_value={'device_id':'fixture','firmware':'fixture'}
            def run(command,**kwargs):
                if command=='id -u':return b'0'
                if command=='fw_printenv -n boot_to_recovery':return b'0'
                if command.startswith('if test -e '):return b'yes'
                if command.startswith('readlink -f '):return (command[len('readlink -f '):]+'\n').encode()
                if command.startswith('test ! -L '):return b''
                raise AssertionError('Unexpected mutation: '+command)
            d.run.side_effect=run;d.read.side_effect=lambda path:json.dumps(self.config()).encode() if path.endswith('config.json') else b'OTHER=keep\n'
            out=Mock();out.read.side_effect=[b'broken TAR',b''];out.channel.recv_exit_status.return_value=0;d.client.exec_command.return_value=(Mock(),out,Mock())
            with patch.object(removal,'Device') as factory:
                factory.return_value.__enter__.return_value=d
                with self.assertRaises(tarfile.ReadError):removal.remove(app,'192.168.1.20','expert','expert')
            d.put.assert_not_called()
    def test_success_keeps_verified_pc_archive_and_only_cleans_own_stage(self):
        with tempfile.TemporaryDirectory() as t:
            app=Mock();app.private=Path(t);app.coordinator.profiles={'192.168.1.20':{}};app.coordinator.jobs={}
            d=Mock();d.identity.return_value={'device_id':'fixture','firmware':'fixture'}
            targets=set(removal.APPS['chatgpt']['paths']);existing=targets|{removal.BRIDGE+'/config.json',removal.BRIDGE+'/runtime.env',removal.BRIDGE+'/app/control.sh'}
            config=json.dumps(self.config()).encode();env=b'QUASAR_EXPERT_SESSION=/data/opt/alice-expert/session.json\n'
            buf=io.BytesIO()
            with tarfile.open(fileobj=buf,mode='w:') as tf:
                for path in targets|{removal.BRIDGE+'/config.json',removal.BRIDGE+'/runtime.env'}:
                    item=tarfile.TarInfo(path.lstrip('/'));item.size=1;tf.addfile(item,io.BytesIO(b'x'))
            out=Mock();out.read.side_effect=io.BytesIO(buf.getvalue()).read;out.channel.recv_exit_status.return_value=0;d.client.exec_command.return_value=(Mock(),out,Mock())
            def run(command,**kwargs):
                if command=='id -u':return b'0'
                if command=='fw_printenv -n boot_to_recovery':return b'0'
                if command.startswith('if test -e '):return b'yes' if command.split()[3].rstrip(';') in existing else b''
                if command.startswith('readlink -f '):return ('/bkupgrade'+command[len('readlink -f '):]+'\n').encode()
                if command.startswith('test ! -L '):return b''
                if command.startswith('sh /data/opt/wizard-remove-'):existing.difference_update(targets);return b'APPLICATION_REMOVED'
                if command==removal.CONTROL+' status':return b'Bridge healthy'
                if command.startswith(('umask 077; mkdir /data/opt/wizard-remove-','set -e; test ! -L /data/opt/wizard-remove-')):return b''
                raise AssertionError(command)
            d.run.side_effect=run;d.read.side_effect=lambda path:config if path.endswith('config.json') else b'ubi0:rootfs / ubifs ro,relatime 0 0' if path=='/proc/mounts' else env
            with patch.object(removal,'Device') as factory:
                factory.return_value.__enter__.return_value=d;self.assertEqual(removal.remove(app,'192.168.1.20','chatgpt','chatgpt'),'ChatGPT')
            folder=next((Path(t)/'application-backups').iterdir());manifest=json.loads((folder/'manifest.json').read_text());self.assertEqual(core.sha(folder/'backup.PRIVATE.tar'),manifest['sha256']);self.assertTrue((folder/'result.json').exists());self.assertIn(removal.BRIDGE+'/app/control.sh',existing)
            cleanup=[x.args[0] for x in d.run.call_args_list if 'rm -rf' in x.args[0]];self.assertEqual(len(cleanup),1);self.assertNotIn('rm -rf '+removal.BRIDGE,cleanup[0])

if __name__=='__main__':unittest.main()
