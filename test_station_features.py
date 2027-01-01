import copy,hashlib,json,os,tempfile,unittest,zipfile,socket,socketserver,threading
from pathlib import Path
from unittest.mock import Mock,patch
import core,configuration,inventory,applications,rooting,root_server

class ConfigurationTests(unittest.TestCase):
    def test_phone_hotspot_secret_is_protected_and_excluded_from_export(self):
        with tempfile.TemporaryDirectory() as td:
            c=self.config(td);c.merge({'phone_hotspot':{'ssid':'Alice-Test','password':'fixture-password'}});c.write()
            self.assertNotIn('fixture-password',c.path.read_text());self.assertNotIn('password_protected',json.dumps(c.public()));self.assertTrue(c.public()['phone_hotspot']['password_saved']);self.assertNotIn('password_saved',c.export()['phone_hotspot']);self.assertEqual(configuration.unprotect(c.data['phone_hotspot']['password_protected']),'fixture-password')
    def test_api_provider_defaults_are_persisted_without_secrets_and_validated(self):
        with tempfile.TemporaryDirectory() as td:
            c=self.config(td);saved={'deepseek':{'auth_mode':'api_key','model':'deepseek-v4.1-flash-1214','base_url':'https://api.modeler.market/v1','reasoning_effort':'high','web_search':True},'gemini':{'auth_mode':'api_key','model':'gemini-3.8-flash','base_url':'','reasoning_effort':'','web_search':False}}
            c.merge({'api_providers':saved});c.write();self.assertEqual(c.public()['api_providers'],saved);self.assertNotIn('api_key',c.public()['api_providers']['deepseek'])
            before=copy.deepcopy(c.data)
            for bad in [{'claude':{'model':'x'}},{'deepseek':{'model':'bad model'}},{'deepseek':{'base_url':'http://evil.example/v1'}},{'deepseek':{'reasoning_effort':'turbo'}},{'deepseek':{'web_search':'yes'}},{'gemini':{'base_url':'https://api.modeler.market/v1'}},{'deepseek':{'api_key':'must-not-save'}}]:
                with self.subTest(bad=bad),self.assertRaises(core.WizardError):c.merge({'api_providers':bad})
                self.assertEqual(c.data,before)
    def test_invalid_phone_hotspot_import_is_atomic(self):
        with tempfile.TemporaryDirectory() as td:
            c=self.config(td);before=copy.deepcopy(c.data)
            for incoming in [{'password':'short'},{'ssid':''},{'unexpected':'no'}]:
                with self.assertRaises(core.WizardError):c.merge({'phone_hotspot':incoming})
                self.assertEqual(c.data,before)

    def config(self,folder):
        with patch.object(configuration.Configuration,'autofill'):return configuration.Configuration(folder)
    def test_legacy_migration_and_export_without_password(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);core.save(p/'settings.json',{'adb':'test-adb'});core.save(p/'profiles.json',{'192.168.1.20':{'name':'test','host':'192.168.1.20','port':2222}})
            c=self.config(t);self.assertEqual(c.data['adb'],'test-adb');self.assertIn('192.168.1.20',c.data['profiles']);self.assertTrue((p/'config.json').exists())
            c.data['router']['password_protected']='dpapi:private';self.assertNotIn('password_protected',json.dumps(c.public()));self.assertNotIn('dpapi:private',json.dumps(c.export()))
    @unittest.skipUnless(os.name=='nt','Windows DPAPI')
    def test_actual_dpapi_roundtrip_and_no_plaintext_on_disk(self):
        with tempfile.TemporaryDirectory() as t:
            c=self.config(t);c.merge({'router':{'address':'192.168.1.1','login':'admin','password':'fixture-secret-not-real'}});c.write();encrypted=c.data['router']['password_protected']
            self.assertTrue(encrypted.startswith('dpapi:'));self.assertEqual(configuration.unprotect(encrypted),'fixture-secret-not-real');self.assertNotIn('fixture-secret-not-real',c.path.read_text());self.assertTrue(c.public()['router']['password_saved'])
    def test_invalid_import_is_atomic_and_profile_secrets_are_not_imported(self):
        with tempfile.TemporaryDirectory() as t:
            c=self.config(t);before=copy.deepcopy(c.data)
            with self.assertRaises(core.WizardError):c.merge({'router':{'address':'8.8.8.8'},'adb':'changed'})
            self.assertEqual(c.data,before);c.merge({'profiles':{'192.168.1.20':{'name':'test','password':'must-not-survive'}}});self.assertNotIn('password',c.data['profiles']['192.168.1.20'])
    def test_standard_ssh_config_autofill(self):
        with tempfile.TemporaryDirectory() as t:
            home=Path(t);ssh=home/'.ssh';ssh.mkdir();(ssh/'id_ed25519').write_text('fixture');(ssh/'known_hosts').write_text('');(ssh/'config').write_text('Host trusted-station\n HostName 192.168.1.20\n User root\n Port 2222\n HostKeyAlias station-key\n UserKnownHostsFile '+str(ssh/'known_hosts')+'\n')
            with patch.object(Path,'home',return_value=home):c=configuration.Configuration(home/'private')
            self.assertEqual(c.data['profiles']['192.168.1.20']['alias'],'station-key');self.assertEqual(c.data['profiles']['192.168.1.20']['known_hosts'],str(ssh/'known_hosts'))
    def test_profile_moves_to_new_ip_by_device_id(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t)
            c.jobs={'job1':{'id':'job1','host':'192.168.2.242','created':0}}
            c.profiles={'192.168.2.242':{'host':'192.168.2.242','name':'Склад','device_id':'DEV1','alias':'keep-alias','key':'k','known_hosts':'kh','port':2222,'username':'root'},'192.168.0.242':{'host':'192.168.0.242','name':'Склад','device_id':'DEV1','alias':'','key':'default','known_hosts':'default','port':2222,'username':'root'}}
            self.assertTrue(c.adopt_profile('192.168.0.242','DEV1'))
            self.assertNotIn('192.168.2.242',c.profiles);p=c.profiles['192.168.0.242']
            self.assertEqual((p['alias'],p['key'],p['known_hosts']),('keep-alias','k','kh'));self.assertEqual(p['name'],'Склад');self.assertEqual(c.jobs['job1']['host'],'192.168.0.242')

class InventoryTests(unittest.TestCase):
    def test_failed_ssh_never_claims_root_is_absent(self):
        with tempfile.TemporaryDirectory() as t,patch.object(inventory,'Device',side_effect=core.WizardError('no access')),patch.object(inventory,'check_offer'):
            d=inventory.probe('192.168.1.20',{}, {'host':'192.168.1.20'},'',t)
            self.assertIsNone(d['root']);self.assertFalse(d['ssh_connected']);self.assertTrue(d['diagnostic_notes'])
    def test_adb_probe_reports_externally_disabled_ota(self):
        class FakeADB:
            serial='fixture'
            def __init__(self,path,host):pass
            def call(self,*args,**kwargs):return b''
            def shell(self,command,timeout=35):
                if command=='id -u':return b'0'
                if 'version_full' in command:return b'0.379.1.20.4952217272.20261215.86.EXP'
                if '/proc/device-tree/compatible' in command:return b'yandex,orion\x00'
                if '/launch.json' in command:return b'{"nodes":[{"tasks":[{"arg":["--platformd"]}]}]}'
                return b''
        with tempfile.TemporaryDirectory() as t:
            adb=Path(t,'adb.exe');adb.write_bytes(b'')
            with patch.object(inventory,'ADB',FakeADB),patch.object(inventory,'check_offer'),patch.object(inventory.socket,'create_connection',side_effect=OSError):
                self.assertTrue(inventory.probe('192.168.1.20',{},None,str(adb),t)['ota_blocked'])
        class EnabledADB(FakeADB):
            def shell(self,command,timeout=35):
                if '/launch.json' in command:return b'{"nodes":[{"tasks":[{"arg":["--updatesd"]}]}]}'
                return FakeADB.shell(self,command,timeout)
        with tempfile.TemporaryDirectory() as t:
            adb=Path(t,'adb.exe');adb.write_bytes(b'')
            with patch.object(inventory,'ADB',EnabledADB),patch.object(inventory,'check_offer'),patch.object(inventory.socket,'create_connection',side_effect=OSError):
                self.assertFalse(inventory.probe('192.168.1.20',{},None,str(adb),t)['ota_blocked'])
    def test_provider_detection_distinguishes_installed_and_authorized(self):
        cfg={'routing':{'rules':[{'name':'ask_chat'},{'name':'ask_expert'}]}}
        result=inventory.credentials_summary(cfg,{}, {'cookies':[{'Name':'Session_id'}]}, {})
        self.assertTrue(result[0]['installed']);self.assertFalse(result[0]['authorized']);self.assertTrue(result[1]['authorized'])
    def test_model_images_are_local_and_distinct(self):
        self.assertEqual(inventory.thumbnail({'model_id':'YNDX-00020'}),'/assets/mini2-clock.png');self.assertEqual(inventory.thumbnail({'model_id':'YNDX-00021'}),'/assets/mini2.png');self.assertEqual(inventory.thumbnail({'platform':'yandexmidi'}),'/assets/station2.png');self.assertEqual(inventory.thumbnail({}),'')
    def test_logical_ota_space_budget_is_explicit(self):
        with tempfile.TemporaryDirectory() as t:
            info={'device_id':'fixture','platform':'yandexmini_2','firmware':'old','free_bytes':70};p=Path(t)/'downloads/yandexmini_2/new.json';core.save(p,{'bytes':100})
            response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock();response.read.return_value=json.dumps({'hasUpdate':True,'version':'new','downloadUrl':'https://quasar.yandex.net/a'}).encode()
            with patch.object(inventory,'open_official',return_value=response):inventory.check_offer(info,t)
            self.assertFalse(info['space_enough']);self.assertEqual(info['required_bytes'],100+core.SPACE_RESERVE)
    def test_update_offer_survives_failed_size_head(self):
        with tempfile.TemporaryDirectory() as t:
            info={'device_id':'fixture','platform':'yandexmini_2','firmware':'old','free_bytes':100}
            response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=None);response.read.return_value=json.dumps({'hasUpdate':True,'version':'new','downloadUrl':'https://quasar.yandex.net/a'}).encode()
            with patch.object(inventory,'open_official',return_value=response),patch.object(inventory.urllib.request,'build_opener',side_effect=OSError('CDN HEAD failed')):
                inventory.check_offer(info,t)
            self.assertEqual(info['update'],{'hasUpdate':True,'version':'new','bytes':None})
    def test_update_error_is_specific_and_sanitized(self):
        with tempfile.TemporaryDirectory() as t:
            with patch.object(inventory,'Device',side_effect=core.WizardError('no access')),patch.object(inventory,'check_offer',side_effect=TimeoutError('read timed out FIXTUREID')):
                info=inventory.probe('192.168.1.20',{'device_id':'FIXTUREID'},{'host':'192.168.1.20'},'',t)
            self.assertIn('тайм-аут',info['update_error']);self.assertNotIn('FIXTUREID',info['update_error']);self.assertIn(info['update_error'],info['diagnostic_notes'])

class ApplicationsTests(unittest.TestCase):
    def test_chat_configuration_preserves_expert_and_custom_routes(self):
        before={'routing':{'default_route':'yandex','rules':[{'name':'ask_expert','custom':42},{'name':'custom'},{'name':'ask_chat','old':1}]},'other':{'keep':'yes'},'llm_strip_prefixes':['custom']};original=copy.deepcopy(before)
        after=applications.configure_chat(before,'gpt-6-luna','high');self.assertEqual(before,original);self.assertEqual(after['routing']['rules'][:2],before['routing']['rules'][:2]);self.assertEqual(sum(r['name']=='ask_chat' for r in after['routing']['rules']),1);self.assertEqual(after['other'],before['other']);self.assertTrue(after['local_progress']['enabled']);self.assertTrue(after['listen_after_reply'])
    def test_chat_model_validation_precedes_remote_actions(self):
        with self.assertRaises(core.WizardError):applications.configure_chat({},'model;reboot','high')
        with self.assertRaises(core.WizardError):applications.configure_chat({},'model','unknown')
    def test_provider_state_never_returns_cookie_or_token(self):
        p=applications.ProviderManager(Mock());p.sessions={'test':{'provider':'expert','status':'authorized','account':'fixture','cookies':'secret','access_token':'secret','cancel':False}}
        public=p.public();self.assertNotIn('cookies',public['test']);self.assertNotIn('access_token',public['test']);self.assertNotIn('cancel',public['test'])
    def test_oauth_tunnel_forwards_only_to_station_loopback(self):
        class Echo(socketserver.BaseRequestHandler):
            def handle(self):self.request.sendall(self.request.recv(4096))
        target=socketserver.ThreadingTCPServer(('127.0.0.1',0),Echo);threading.Thread(target=target.serve_forever,daemon=True).start();forward=applications.Forwarder(('127.0.0.1',0),applications.TunnelHandler);forward.transport=Mock();forward.transport.open_channel.side_effect=lambda *a,**k:socket.create_connection(target.server_address)
        threading.Thread(target=forward.serve_forever,daemon=True).start()
        try:
            with socket.create_connection(forward.server_address,timeout=3) as client:
                request=b'GET /auth/callback?code=fixture HTTP/1.0\r\n\r\n';client.sendall(request);self.assertEqual(client.recv(4096),request)
            self.assertEqual(forward.transport.open_channel.call_args.args[1],('127.0.0.1',1455))
        finally:forward.shutdown();forward.server_close();target.shutdown();target.server_close()
    def test_empty_provider_set_does_not_send_paid_queries(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);d=Mock();self.assertEqual(c.verify_services(d,[]),[]);d.client.get_transport.return_value.open_channel.assert_not_called()
    def test_recovery_without_bridge_keeps_native_endpoint_and_skips_provider_queries(self):
        import test_core
        with tempfile.TemporaryDirectory() as t:
            c,j,f,native,adb,device=test_core.RecoveryTests().scenario(t);j.update(bridge_present=False,voice_bridge_active=False,verify_providers=[])
            class RootOnly(device):
                def run(self,command):
                    if command=='ps w':return b'10 root /system/vendor/quasar/quasar_launcher2\n11 root /system/vendor/quasar/maind --aliced'
                    return b'ubi0:rootfs on / type ubifs (ro,relatime)'
            with patch.object(core,'Device',RootOnly),patch.object(core.time,'sleep'),patch.object(c,'verify_services') as query:c.recover(j,adb)
            query.assert_not_called();self.assertEqual(j['phase'],'complete');self.assertEqual(json.loads((f/'quasar.bridge.cfg').read_bytes())['aliced']['uniProxyUrl'],'cloud');self.assertNotIn('S96quasar-bridge',(f/'recover.sh').read_text(encoding='utf-8'))

class ApplicationApiTests(unittest.TestCase):
    def make_app(self,folder):
        from server import Application
        with patch.object(configuration.Configuration,'autofill'),patch('server.subnets',return_value=[]):return Application(folder)
    def test_station_failure_survives_card_refresh_and_server_restart(self):
        with tempfile.TemporaryDirectory() as t:
            app=self.make_app(t);host='192.168.1.20'
            with patch('server.threading.Thread'):
                app.start({'action':'update-station','host':host,'confirmation':'new'})
            app.coordinator.check_update=Mock(side_effect=core.WizardError('exact firmware originals missing'))
            app.work({'action':'update-station','host':host,'confirmation':'new'})
            s=app.state();self.assertFalse(s['busy']);self.assertEqual(s['station_operations'][host]['status'],'error');self.assertIn('originals missing',s['station_operations'][host]['error'])
            app.refresh=Mock()
            with patch('server.threading.Thread'):app.start({'action':'station-open','host':host})
            app.work({'action':'station-open','host':host})
            self.assertEqual(app.state()['station_operations'][host]['status'],'error')
            restarted=self.make_app(t);self.assertEqual(restarted.state()['station_operations'][host]['error'],s['station_operations'][host]['error'])
    def test_progress_has_stable_host_and_success_replaces_previous_error(self):
        with tempfile.TemporaryDirectory() as t:
            app=self.make_app(t);host='192.168.1.20'
            app.station_operations[host]={'status':'error','error':'old'}
            with patch('server.threading.Thread'):app.start({'action':'profile','profile':{'host':host}})
            app.event('download',{'host':host,'received':25,'total':100});s=app.state()
            self.assertEqual(s['operation_host'],host);self.assertEqual(s['station_operations'][host]['progress']['received'],25);self.assertEqual(s['station_operations'][host]['error'],'')
            app.event('stage',{'host':'192.168.1.21','message':'other station'})
            self.assertEqual(app.state()['station_operations'][host]['progress']['received'],25)
            app.coordinator.profile=Mock();app.refresh=Mock();app.work({'action':'profile','profile':{'host':host}})
            self.assertEqual(app.state()['station_operations'][host]['status'],'complete');self.assertFalse(app.state()['busy'])
    def test_cleanup_warning_keeps_install_complete_and_reaches_notice(self):
        with tempfile.TemporaryDirectory() as t:
            app=self.make_app(t);host='192.168.1.20'
            def install(instance,selected,application,options):instance.warning='Bridge установлен и проверен, но автоматическая очистка установочных остатков не завершена: нет места на ПК.'
            app.station_operations[host]={'status':'running'};app.tracked_host=host;app.busy=True;app.operation='install-application';app.operation_host=host
            with patch('app_install.install_application',side_effect=install),patch.object(app,'refresh'):
                app.work({'action':'install-application','host':host,'application':'bridge'})
            self.assertEqual(app.error,'');self.assertIn('Quasar Bridge: установка и проверки завершены.',app.notice);self.assertIn('автоматическая очистка установочных остатков не завершена',app.notice)
            saved=json.loads((app.private/'station-operations.json').read_text(encoding='utf-8'))[host]
            self.assertEqual(saved['status'],'complete');self.assertIn('автоматическая очистка',saved['warning']);self.assertIn('автоматическая очистка',saved['message']);self.assertFalse(app.busy)
    def test_settings_state_hides_router_secret_and_fills_gateway(self):
        from server import Application
        with tempfile.TemporaryDirectory() as t,patch.object(configuration.Configuration,'autofill'),patch('server.subnets',return_value=[{'name':'LAN','address':'192.168.1.2','gateway':'192.168.1.1','cidr':'192.168.1.0/24'}]):
            app=Application(t);app.settings['router']['password_protected']='dpapi:fixture-secret';s=app.state()
            self.assertEqual(s['settings']['router']['address'],'192.168.1.1');self.assertTrue(s['settings']['router']['password_saved']);self.assertNotIn('dpapi:fixture-secret',json.dumps(s));self.assertNotIn('password_protected',json.dumps(s))

class RootGuardTests(unittest.TestCase):
    def session(self):
        return {'station_ip':'192.168.1.20','device_id':'FIXTURE','platform':'yandexmini_2','version':rooting.CATALOG['models']['yandexmini_2']['version'],'approved_factory':''}
    def url(self,factory=None):
        from urllib.parse import urlencode
        return '/check_updates?'+urlencode({'device_id':'FIXTURE','platform':'yandexmini_2','version':factory or rooting.CATALOG['models']['yandexmini_2']['known_factory'][0]})
    def test_observation_never_offers_firmware_until_explicit_approval(self):
        s=self.session();self.assertEqual(root_server.request_policy(s,s['station_ip'],self.url()),'observe');self.assertEqual(root_server.request_policy(s,s['station_ip'],'/ota/a.zip'),'deny')
        s['approved_factory']=rooting.CATALOG['models']['yandexmini_2']['known_factory'][0];self.assertEqual(root_server.request_policy(s,s['station_ip'],self.url()),'allow')
    def test_wrong_device_model_ip_and_unknown_factory_rejected(self):
        s=self.session();s['approved_factory']=rooting.CATALOG['models']['yandexmini_2']['known_factory'][0]
        for ip,url in [('192.168.1.21',self.url()),(s['station_ip'],self.url().replace('FIXTURE','OTHER')),(s['station_ip'],self.url().replace('yandexmini_2','yandexmidi'))]:self.assertEqual(root_server.request_policy(s,ip,url),'deny')
        self.assertEqual(root_server.request_policy(s,s['station_ip'],self.url('synthetic.factory-0')),'observe');self.assertEqual(root_server.request_policy(s,s['station_ip'],self.url('0.377.1.17')),'observe')
    def test_midi_factory4_and_factory6_are_known_and_allowed(self):
        from urllib.parse import urlencode
        s={'station_ip':'192.168.1.20','device_id':'FIXTURE','platform':'yandexmidi','version':rooting.CATALOG['models']['yandexmidi']['version'],'approved_factory':''}
        for factory in ['0.8.1.56.1200464012.20220131.factory-4.factory','0.10.1.7.1662768509.20230310.factory-6.factory']:
            self.assertIn(factory,rooting.CATALOG['models']['yandexmidi']['known_factory'])
            url='/check_updates?'+urlencode({'device_id':'FIXTURE','platform':'yandexmidi','version':factory})
            self.assertEqual(root_server.request_policy(s,s['station_ip'],url),'observe')
            s['approved_factory']=factory;self.assertEqual(root_server.request_policy(s,s['station_ip'],url),'allow')
        unknown='0.8.1.56.1200464012.20220131.factory-3.factory';s['approved_factory']=unknown
        self.assertEqual(root_server.request_policy(s,s['station_ip'],'/check_updates?'+urlencode({'device_id':'FIXTURE','platform':'yandexmidi','version':unknown})),'no-update')
    def test_archive_traversal_rejected_even_if_hash_matches(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'a.zip'
            with zipfile.ZipFile(p,'w') as z:z.writestr('kit/../../escape.txt','bad')
            with patch.dict(rooting.CATALOG,{'lite_kit_sha256':core.sha(p)}),self.assertRaises(core.WizardError):rooting.extract_checked(p,Path(t)/'out')
            self.assertFalse((Path(t)/'escape.txt').exists())
    def test_root_image_download_uses_official_fallback(self):
        data=b'root-fixture';model={'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest(),'url':'https://cdnriqbxswemmatxzibl.svc.cdn.yandex.net/a.zip','fallback_url':'https://quasar.s3.yandex.net/b.zip'}
        response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=None);response.headers={'Content-Length':str(len(data))};response.read=Mock(side_effect=[data,b''])
        events=[]
        with tempfile.TemporaryDirectory() as t,patch.object(rooting,'open_firmware',side_effect=[core.WizardError('primary down'),response]) as opened,patch.object(rooting,'validate_ota',return_value='swupdate-cpio'),patch.object(rooting,'verify_package') as verify:
            dest=Path(t)/'firmware'/'root.zip';url=rooting.download_image(dest,'yandexmini_2',model,'192.168.1.20',lambda *a:events.append(a))
            self.assertEqual(dest.read_bytes(),data);self.assertIn('quasar.s3.yandex.net',url);self.assertEqual(opened.call_count,2);verify.assert_called_once_with(dest.with_suffix('.part'),'yandexmini_2');self.assertTrue(events)
    def test_root_image_download_rejects_hash_mismatch(self):
        data=b'wrong-fixture';model={'bytes':len(data),'sha256':'0'*64,'url':'https://cdnriqbxswemmatxzibl.svc.cdn.yandex.net/a.zip','fallback_url':'https://quasar.s3.yandex.net/b.zip'};responses=[]
        for _ in range(2):
            response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=None);response.headers={'Content-Length':str(len(data))};response.read=Mock(side_effect=[data,b'']);responses.append(response)
        with tempfile.TemporaryDirectory() as t,patch.object(rooting,'open_firmware',side_effect=responses),patch.object(rooting,'validate_ota',return_value='swupdate-cpio'),patch.object(rooting,'verify_package'):
            dest=Path(t)/'root.zip'
            with self.assertRaisesRegex(core.WizardError,'SHA-256'):rooting.download_image(dest,'yandexmini_2',model)
            self.assertFalse(dest.exists());self.assertFalse(dest.with_suffix('.part').exists())
    def test_approval_requires_real_observation_exact_id_and_typed_version(self):
        with tempfile.TemporaryDirectory() as t:
            app=Mock();app.private=Path(t);m=rooting.RootManager(app);s=self.session();s.update(directory=t,phase='running');m.sessions[s['station_ip']]=s;factory=rooting.CATALOG['models']['yandexmini_2']['known_factory'][0]
            m.public=Mock(return_value={s['station_ip']:{'listening':True,'helper_current':True}})
            core.save(Path(t)/'observed.json',{'factory':factory,'device_id':'OTHER','platform':s['platform']})
            with self.assertRaises(core.WizardError):m.approve(s['station_ip'],factory,s['version'],True)
            core.save(Path(t)/'observed.json',{'factory':factory,'device_id':s['device_id'],'platform':s['platform']})
            with self.assertRaises(core.WizardError):m.approve(s['station_ip'],factory,'wrong',True)
            m.approve(s['station_ip'],factory,s['version'],True);self.assertEqual(json.loads((Path(t)/'session.json').read_text())['approved_factory'],factory)

if __name__=='__main__':unittest.main()
