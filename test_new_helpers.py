import base64,copy,hashlib,http.client,json,tempfile,unittest,urllib.parse,urllib.request,zipfile
from pathlib import Path
from unittest.mock import Mock,patch
import api_install as api,provider_accounts as accounts,bridge_build as builds,amnezia_install as vpn
from core import WizardError,save,sha,Coordinator

class APIConfigurationTests(unittest.TestCase):
    def test_deepseek_account_balance_failure_is_clear_and_does_not_expose_token(self):
        credential={'auth_mode':'account','account_token':'private-fixture-token'}
        with patch('api_install.urllib.request.build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value=b'{"is_available": false}'
            with self.assertRaisesRegex(WizardError,'HTTP 402') as error:api.check_deepseek_balance(credential)
            self.assertNotIn(credential['account_token'],str(error.exception))
            req=opener.return_value.open.call_args.args[0];self.assertEqual(req.full_url,'https://api.deepseek.com/user/balance');self.assertEqual(req.get_method(),'GET');self.assertEqual(req.get_header('X-dsh-auth-token'),credential['account_token']);self.assertIsNone(req.get_header('Authorization'))
    def test_deepseek_api_key_balance_success_sends_only_its_credential(self):
        with patch('api_install.urllib.request.build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value=b'{"is_available": true}'
            self.assertTrue(api.check_deepseek_balance({'auth_mode':'api_key','api_key':'fixture-key-123456'}));req=opener.return_value.open.call_args.args[0];self.assertEqual(req.get_header('Authorization'),'Bearer fixture-key-123456');self.assertIsNone(req.get_header('X-dsh-auth-token'))
    def test_deepseek_balance_http_status_and_pc_network_fallback(self):
        for status in [401,402,403,302]:
            with self.subTest(status=status),patch('api_install.urllib.request.build_opener') as opener:
                opener.return_value.open.side_effect=urllib.error.HTTPError('https://api.deepseek.com/user/balance',status,'fixture',{},None)
                if status in [401,402]:
                    with self.assertRaisesRegex(WizardError,str(status)):api.check_deepseek_balance({'auth_mode':'account','account_token':'private-fixture'})
                else:self.assertIsNone(api.check_deepseek_balance({'auth_mode':'account','account_token':'private-fixture'}))
        with patch('api_install.urllib.request.build_opener') as opener:
            opener.return_value.open.side_effect=urllib.error.URLError('PC offline');self.assertIsNone(api.check_deepseek_balance({'auth_mode':'account','account_token':'private-fixture'}))
        self.assertIsNone(api.NoRedirect().redirect_request(None,None,302,'',{},'https://other.test'))
    def test_deepseek_insufficient_balance_stops_before_device_changes(self):
        with patch('api_install.check_deepseek_balance',side_effect=WizardError('HTTP 402')),patch('applications.ensure_bridge') as bridge,patch('api_install.Device') as device,self.assertRaisesRegex(WizardError,'402'):
            api.install(Mock(),'192.168.1.20','deepseek','','deepseek-flash',{'auth_mode':'account','account_token':'private-fixture'})
        bridge.assert_not_called();device.assert_not_called()
    def test_deepseek_unknown_balance_response_keeps_station_verification(self):
        for body in [b'not-json',b'{"other":true}',b'[]',b'x'*65537]:
            with self.subTest(body=body[:10]),patch('api_install.urllib.request.build_opener') as opener:
                opener.return_value.open.return_value.__enter__.return_value.read.return_value=body;self.assertIsNone(api.check_deepseek_balance({'auth_mode':'account','account_token':'private-fixture'}))

    def test_ssh_setup_does_not_reject_new_firmware_before_originals_check(self):
        from rooting import RootManager
        m=RootManager.__new__(RootManager);m.sessions={};m.app=Mock();m.app.settings={'adb':'fixture-adb'};m.app.private=Path('fixture');m.app.coordinator.profiles={}
        def shell(cmd,**kwargs):
            return {'cat /proc/cmdline':b'androidboot.deviceid=FIXTURE123','cat /system/vendor/quasar/version_full':b'0.999.1.1.9999999999.20270101.999','cat /proc/device-tree/compatible':b'yandex,station-mini2','uname -m':b'aarch64','fw_printenv -n boot_to_recovery':b'0'}[cmd]
        class OriginalStageReached(Exception):pass
        with patch('rooting.reachable',return_value=True),patch('rooting.ADB') as adb,patch('rooting.uuid.uuid4',side_effect=OriginalStageReached),self.assertRaises(OriginalStageReached):
            adb.return_value.shell.side_effect=shell;m.finish('192.168.1.20')

    def test_existing_bridge_has_no_firmware_version_allowlist(self):
        from applications import ensure_bridge
        import applications
        app=Mock();host='192.168.1.20';app.coordinator.profiles={host:{'host':host}}
        package=Path(__file__).parent/'vendor/expert'
        for firmware in ['0.378.1.13.4902354484.20261130.308','0.378.1.13.4902355905.20261130.304','0.999.1.1.9999999999.20270101.999']:
            with self.subTest(firmware=firmware),patch('applications.package_for',return_value=package),patch('applications.Device') as device,patch('applications.application_identity',return_value={'firmware':firmware,'bridge':'0.8.2','platform':'yandexmini_2'}):
                ensure_bridge(app,host)
                device.return_value.__enter__.return_value.put.assert_not_called()
    def test_program_install_still_requires_actual_device_identity(self):
        from applications import ensure_bridge
        app=Mock();host='192.168.1.20';app.coordinator.profiles={host:{'host':host}}
        with patch('applications.package_for',return_value=Path(__file__).parent/'vendor/expert'),patch('applications.Device'),patch('applications.application_identity',side_effect=WizardError('wrong device')),self.assertRaisesRegex(WizardError,'wrong device'):
            ensure_bridge(app,host)

    def test_existing_voice_connection_never_reboots(self):
        app=Mock();app.coordinator.profiles={'192.168.1.20':{}}
        with patch.object(api,'Device') as device,patch('applications.activate_voice') as activate:
            device.return_value.__enter__.return_value.read.return_value=b'{"aliced":{"uniProxyUrl":"ws://127.0.0.1:8443/uni.ws"}}'
            api.ensure_voice(app,'192.168.1.20',Path('fixture'));activate.assert_not_called()
    def test_first_provider_installs_voice_connection(self):
        app=Mock();app.coordinator.profiles={'192.168.1.20':{}}
        with patch.object(api,'Device') as device,patch('applications.activate_voice') as activate:
            device.return_value.__enter__.return_value.read.return_value=b'{"aliced":{"uniProxyUrl":"native-cloud"}}'
            api.ensure_voice(app,'192.168.1.20',Path('fixture'));activate.assert_called_once_with(app,'192.168.1.20',Path('fixture'))
    def test_ota_verifies_only_selected_new_providers(self):
        with tempfile.TemporaryDirectory() as directory:
            app=Coordinator(directory);device=Mock();channels=[]
            def channel(*args,**kwargs):
                c=Mock();body=json.dumps({'answer':'4','route':'llm'}).encode();c.recv.side_effect=[b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: '+str(len(body)).encode()+b'\r\nConnection: close\r\n\r\n'+body,b''];channels.append(c);return c
            device.client.get_transport.return_value.open_channel.side_effect=channel
            checks=app.verify_services(device,['deepseek','gemini'])
            self.assertEqual([c['provider'] for c in checks],['deepseek','gemini']);self.assertEqual(len(channels),2)
    def test_each_provider_keeps_other_helpers_routes_and_settings(self):
        original={'llm_model':'fixture-chat','routing':{'default_route':'yandex','rules':[{'name':'ask_chat'},{'name':'ask_expert'},{'name':'custom'}]},'custom':42}
        auth={'gemini':{'api_key':'other-secret'}};before=copy.deepcopy(original)
        cfg,env,creds=api.configure(original,'QUASAR_EXPERT_MODE=act\nOTHER=keep\n',auth,'deepseek','fixture-key-123456','fixture-model')
        self.assertEqual(original,before);self.assertEqual(auth,{'gemini':{'api_key':'other-secret'}})
        self.assertEqual(cfg['routing']['rules'][1:],original['routing']['rules']);self.assertEqual(cfg['llm_model'],'fixture-chat');self.assertIn('QUASAR_EXPERT_MODE=act',env)
        self.assertEqual(creds['gemini'],auth['gemini']);self.assertNotIn('fixture-key',str(cfg)+env)
        self.assertTrue(cfg['local_progress']['enabled']);self.assertTrue(cfg['listen_after_reply'])
    def test_account_mode_excludes_api_key(self):
        _,_,creds=api.configure({},'',{},'deepseek','unused-api-key','fixture',{'auth_mode':'account','account_token':'fixture-account-token','unexpected':'discard'})
        self.assertEqual(creds['deepseek']['auth_mode'],'account');self.assertNotIn('api_key',creds['deepseek']);self.assertNotIn('unexpected',creds['deepseek'])
    def test_invalid_config_is_rejected_without_remote_access(self):
        with patch.object(api,'Device') as device:
            for provider,key,model in [('claude','fixture-key-123456','model'),('deepseek','short','model'),('gemini','fixture-key-123456','model;reboot')]:
                with self.assertRaises(WizardError):api.install(Mock(),'192.168.1.20',provider,key,model)
            device.assert_not_called()
    def test_deepseek_official_base_url_is_treated_as_official(self):
        for official in ['https://api.deepseek.com','https://api.deepseek.com/','https://api.deepseek.com/v1','https://api.deepseek.com/v1/']:
            with self.subTest(official=official):
                self.assertEqual(api.validate_base_url(official,'deepseek'),'')
                _,_,creds=api.configure({},'',{},'deepseek','fixture-key-123456','deepseek-flash',None,official,'medium',True)
                self.assertNotIn('base_url',creds['deepseek'])
                self.assertEqual(api.remember_options('deepseek','api_key','deepseek-flash',official,'medium',True)['base_url'],'')
        for relay in ['https://api.deepseek.com.evil.example/v1','https://api.deepseek.com/custom','https://api.modeler.market/v1']:
            with self.subTest(relay=relay):
                self.assertEqual(api.validate_credentials('deepseek','fixture-key-123456','deepseek-flash',None,relay)['base_url'],relay)
    def test_deepseek_relay_url_validation_and_credentials(self):
        self.assertEqual(api.validate_base_url('https://api.modeler.market/v1/'),'https://api.modeler.market/v1')
        self.assertEqual(api.validate_base_url(''),'')
        for bad in ['http://relay.example/v1','https://user:pass@relay.example/v1','https://relay.example/v1?x=1','https://relay.example/v1#x','ftp://relay.example/v1','https:///v1']:
            with self.subTest(bad=bad),self.assertRaises(WizardError):api.validate_base_url(bad)
        cred=api.validate_credentials('deepseek','fixture-key-123456','deepseek-v4.1-flash-1214',None,'https://api.modeler.market/v1/')
        self.assertEqual(cred,{'auth_mode':'api_key','api_key':'fixture-key-123456','base_url':'https://api.modeler.market/v1'})
        with self.assertRaises(WizardError):api.validate_credentials('gemini','fixture-key-123456','model',None,'https://api.modeler.market/v1')
        with self.assertRaises(WizardError):api.validate_credentials('deepseek','fixture-key-123456','model',{'auth_mode':'account','account_token':'fixture-account-token'},'https://api.modeler.market/v1')
    def test_deepseek_relay_stores_base_url_and_skips_official_balance(self):
        cfg,env,creds=api.configure({},'',{},'deepseek','fixture-key-123456','deepseek-v4.1-flash-1214',None,'https://api.modeler.market/v1/')
        self.assertEqual(creds['deepseek']['base_url'],'https://api.modeler.market/v1');self.assertEqual(creds['deepseek']['model'],'deepseek-v4.1-flash-1214')
        app=Mock();app.coordinator.profiles={'192.168.1.20':{}}
        with patch('api_install.check_deepseek_balance') as balance,patch('applications.ensure_bridge'),patch('api_install.Device',side_effect=WizardError('stop-after-balance')),self.assertRaisesRegex(WizardError,'stop-after-balance'):
            api.install(app,'192.168.1.20','deepseek','fixture-key-123456','deepseek-v4.1-flash-1214',None,'https://api.modeler.market/v1')
        balance.assert_not_called()
    def test_deepseek_reasoning_level_validation_and_storage(self):
        self.assertEqual(api.validate_reasoning('deepseek','high'),'high')
        self.assertEqual(api.validate_reasoning('deepseek',''),'')
        for bad in ['turbo','max','MAX']:
            with self.subTest(bad=bad),self.assertRaises(WizardError):api.validate_reasoning('deepseek',bad)
        with self.assertRaises(WizardError):api.validate_reasoning('gemini','high')
        cfg,env,creds=api.configure({},'',{},'deepseek','fixture-key-123456','deepseek-v4.1-flash-1214',None,'https://api.modeler.market/v1/','xhigh')
        self.assertEqual(creds['deepseek']['reasoning_effort'],'xhigh')
        with patch.object(api,'Device') as device,self.assertRaises(WizardError):
            api.install(Mock(),'192.168.1.20','deepseek','fixture-key-123456','deepseek-v4.1-flash-1214',None,'https://api.modeler.market/v1','turbo')
        device.assert_not_called()
    def test_deepseek_web_search_api_key_and_account_rejected(self):
        with self.assertRaises(WizardError):api.validate_web_search('gemini',True)
        with self.assertRaises(WizardError):api.validate_web_search('deepseek',True,True)
        with self.assertRaises(WizardError):api.validate_web_search('deepseek','yes')
        self.assertTrue(api.validate_web_search('deepseek',True))
        self.assertTrue(api.validate_web_search('deepseek',True,False))
        self.assertFalse(api.validate_web_search('deepseek',False))
        cfg,env,creds=api.configure({},'',{},'deepseek','fixture-key-123456','deepseek-flash',None,'','medium',True)
        self.assertTrue(creds['deepseek']['web_search']);self.assertEqual(creds['deepseek']['reasoning_effort'],'medium');self.assertNotIn('base_url',creds['deepseek'])
        cfg,env,creds=api.configure({},'',{},'deepseek','fixture-key-123456','deepseek-v4.1-flash-1214',None,'https://api.modeler.market/v1','medium',True)
        self.assertTrue(creds['deepseek']['web_search']);self.assertEqual(creds['deepseek']['base_url'],'https://api.modeler.market/v1')
        with self.assertRaises(WizardError):api.configure({},'',{},'deepseek','validation-only-key','deepseek-flash',{'auth_mode':'account','account_token':'a'*40},'','medium',True)
    def test_remembered_api_options_keep_model_relay_and_search_without_key(self):
        opts=api.remember_options('deepseek','api_key','deepseek-v4.1-flash-1214','https://api.modeler.market/v1/','high',True)
        self.assertEqual(opts,{'auth_mode':'api_key','model':'deepseek-v4.1-flash-1214','base_url':'https://api.modeler.market/v1','reasoning_effort':'high','web_search':True});self.assertNotIn('api_key',opts)
        self.assertEqual(api.remember_options('deepseek','account','deepseek-flash','https://api.modeler.market/v1','high',True),{'auth_mode':'account','model':'deepseek-flash','base_url':'','reasoning_effort':'','web_search':False})
        self.assertEqual(api.remember_options('gemini','api_key','gemini-3.8-flash','https://ignored.example','high',True),{'auth_mode':'api_key','model':'gemini-3.8-flash','base_url':'','reasoning_effort':'','web_search':False})
        self.assertEqual(api.remember_options('deepseek','api_key','','',),{'auth_mode':'api_key','model':'deepseek-flash','base_url':'','reasoning_effort':'','web_search':False})
        for args in [('claude','api_key','model'),('deepseek','token','model'),('deepseek','api_key','bad model'),('deepseek','api_key','model','http://evil.example/v1')]:
            with self.subTest(args=args),self.assertRaises(WizardError):api.remember_options(*args)
    def test_remember_options_rejects_non_string_and_malformed_types(self):
        for args in [('deepseek','api_key',123),('deepseek','api_key','model','https://relay.example/v1?x=1'),('deepseek','api_key','model',123),('deepseek','api_key','model','',123)]:
            with self.subTest(args=args),self.assertRaises(WizardError):api.remember_options(*args)
        with self.assertRaises(WizardError):api.validate_base_url(['https://relay.example/v1'])
        with self.assertRaises(WizardError):api.validate_reasoning('deepseek',{'x':1})
    def test_station1_write_script_rejects_missing_or_relative_image(self):
        from android_root import write_script,ROOT_SHA
        for value in [None,'boot-root.img','/data/opt/boot-root.img']:
            with self.subTest(value=value),self.assertRaises(WizardError):write_script(ROOT_SHA,None,image_path=value)
    def test_existing_api_key_is_reused_for_blank_field(self):
        app=Mock();app.coordinator.profiles={'192.168.1.20':{}}
        with patch.object(api,'Device') as device:
            ctx=device.return_value.__enter__.return_value
            ctx.read.return_value=json.dumps({'deepseek':{'auth_mode':'api_key','api_key':'fixture-key-123456'}}).encode()
            self.assertEqual(api.existing_key(app,'192.168.1.20','deepseek'),'fixture-key-123456')
            ctx.read.return_value=json.dumps({'deepseek':{'auth_mode':'account','account_token':'fixture-token'}}).encode()
            self.assertEqual(api.existing_key(app,'192.168.1.20','deepseek'),'')
            ctx.read.side_effect=FileNotFoundError()
            self.assertEqual(api.existing_key(app,'192.168.1.20','deepseek'),'')

class AccountTests(unittest.TestCase):
    def test_callback_rejects_wrong_host_state_duplicate_and_replay(self):
        with accounts.Callback('/oauth/callback') as callback:
            def get(query,host=None):
                conn=http.client.HTTPConnection('127.0.0.1',callback.server.server_port,timeout=3)
                conn.request('GET','/oauth/callback?'+query,headers={'Host':host or callback.address});response=conn.getresponse();response.read();conn.close();return response.status
            good=urllib.parse.urlencode({'state':callback.state,'code':'fixture-code'})
            self.assertEqual(get(good,'evil.example'),400);self.assertIsNone(callback.code)
            self.assertEqual(get('state=wrong&code=fixture'),400);self.assertIsNone(callback.code)
            self.assertEqual(get(good+'&code=other'),400);self.assertIsNone(callback.code)
            self.assertEqual(get(good),200);self.assertEqual(callback.code,'fixture-code');self.assertEqual(get(good),400)
    def test_deepseek_pkce_flow_uses_official_origin_and_no_api_key(self):
        app=Mock();app.providers.sessions={};seen={}
        def ds(method,body):
            if method=='auth_init':seen.update(body);return {'authorize_url':accounts.DEEPSEEK+'/dsh/authorize?fixture=1','authorize_id':'fixture','expires_in':60}
            self.assertEqual(method,'auth_exchange');self.assertEqual(body['code'],'fixture-code')
            self.assertEqual(base64.urlsafe_b64encode(hashlib.sha256(body['code_verifier'].encode()).digest()).rstrip(b'=').decode(),seen['code_challenge'])
            return {'token':'fixture-account-token','authorized_url':accounts.DEEPSEEK+'/dsh/authorized'}
        def browser(url):
            callback=seen['redirect_uri']+'?'+urllib.parse.urlencode({'state':seen['state'],'code':'fixture-code'})
            with urllib.request.urlopen(callback,timeout=3) as response:self.assertEqual(response.status,200)
        with patch.object(accounts,'ds_request',side_effect=ds),patch.object(accounts.webbrowser,'open',side_effect=browser):result=accounts.authorize(app,'192.168.1.20','deepseek')
        self.assertEqual(result,{'auth_mode':'account','account_token':'fixture-account-token'});self.assertNotIn('url',app.providers.sessions['192.168.1.20'])
    def test_returned_login_url_is_origin_and_path_bound(self):
        for url in ['https://evil.example/dsh/authorize','https://platform.deepseek.com/other','http://platform.deepseek.com/dsh/authorize','https://platform.deepseek.com/dsh/authorize#token']:
            with self.assertRaises(WizardError):accounts.validate_browser_url(url,accounts.DEEPSEEK,'/dsh/authorize')
    def test_google_never_silently_chooses_paid_tier(self):
        with patch.object(accounts,'request',return_value={'allowedTiers':[{'id':'standard-tier'}]}) as request:
            with self.assertRaises(WizardError):accounts.google_project('fixture-access',{})
            self.assertEqual(request.call_count,1)
    def test_google_free_onboarding_request_and_result(self):
        with patch.object(accounts,'request',side_effect=[{'allowedTiers':[{'id':'free-tier'}]},{'done':True,'response':{'cloudaicompanionProject':{'id':'fixture-project'}}}]) as request:
            self.assertEqual(accounts.google_project('fixture-access',{}),'fixture-project');body=request.call_args.args[1];self.assertEqual(body['tierId'],'free-tier');self.assertNotIn('cloudaicompanionProject',body)

class BuildTests(unittest.TestCase):
    def test_same_base_with_old_patch_uses_new_bundle_and_keeps_local_files(self):
        self.check_selection('0.8.2','a'*40,'old',None)
    def test_same_current_patch_keeps_verified_local_build(self):
        self.check_selection('0.8.2','a'*40,'current','local')
    def test_different_upstream_is_never_silently_downgraded(self):
        self.check_selection('0.9.0','b'*40,'old','local')
    def test_different_commit_is_not_assumed_to_be_same_build(self):
        self.check_selection('0.8.2','b'*40,'old','local')
    def check_selection(self,version,commit,patch_hash,expected):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);pkg=root/'bridge-builds'/('a'*32)/'package';pkg.mkdir(parents=True);binary=pkg/'quasar-bridge-arm64';binary.write_bytes(b'fixture-binary')
            bundled=root/'bundle';bundled.mkdir();save(bundled/'manifest.json',{'bridge_version':'0.8.2','upstream_commit':'a'*40,'patch_sha256':'current'})
            save(pkg/'manifest.json',{'binary_sha256':sha(binary),'bridge_version':version,'upstream_commit':commit,'patch_sha256':patch_hash})
            save(root/'bridge-builds'/'active.json',{'fixture-device':'a'*32})
            save(pkg.parent/('tested-'+hashlib.sha256(b'fixture-device').hexdigest()[:16]+'.json'),{'device_id':'fixture-device','binary_sha256':sha(binary),'tests_passed':True})
            with patch.object(builds,'BUNDLE',bundled):self.assertEqual(builds.selected_package(root,'fixture-device'),pkg if expected else None)
            self.assertTrue(binary.is_file());self.assertTrue((root/'bridge-builds'/'active.json').is_file())
    def test_stale_newer_upstream_requires_rebuild_before_device_access(self):
        import applications
        with tempfile.TemporaryDirectory() as directory:
            pkg=Path(directory);save(pkg/'manifest.json',{'bridge_version':'0.9.0','patch_sha256':'old'})
            app=Mock();app.coordinator.profiles={'192.168.1.20':{'device_id':'fixture-device'}}
            with patch.object(builds,'selected_package',return_value=pkg),patch.object(applications,'Device',side_effect=AssertionError('must not connect')):
                with self.assertRaisesRegex(WizardError,'Пересоберите'):applications.update_expert(app,'192.168.1.20')
    def test_current_bundle_integration_is_accepted(self):
        builds.require_current_integration(builds.BUNDLE)
    def test_version_ignores_prerelease_formats(self):
        self.assertGreater(builds.semver('v0.10.1'),builds.semver('0.8.2'))
        for tag in ['latest','v0.9.0-beta','../../v1.0.0']:
            with self.assertRaises(WizardError):builds.semver(tag)
    def test_unsafe_source_zip_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for member in ['root/../../outside','/absolute','root/C:drive','root/.git/config']:
                info=zipfile.ZipInfo();info.filename=member
                with zipfile.ZipFile(root/'bad.zip','w') as z:z.writestr(info,'fixture')
                with self.subTest(member=member),self.assertRaises(WizardError):builds.extract_zip(root/'bad.zip',root/'out')
    def test_selected_package_requires_device_and_exact_tested_binary(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)/'bridge-builds';candidate='a'*32;pkg=root/candidate/'package';pkg.mkdir(parents=True);binary=pkg/'quasar-bridge-arm64';binary.write_bytes(b'fixture-binary')
            save(pkg/'manifest.json',{'binary_sha256':sha(binary)});save(root/'active.json',{'fixture-device':candidate})
            self.assertIsNone(builds.selected_package(directory,'fixture-device'))
            proof=root/candidate/('tested-'+hashlib.sha256(b'fixture-device').hexdigest()[:16]+'.json');save(proof,{'device_id':'fixture-device','binary_sha256':sha(binary),'tests_passed':True})
            self.assertEqual(builds.selected_package(directory,'fixture-device'),pkg);self.assertIsNone(builds.selected_package(directory,'other-device'))
            binary.write_bytes(b'changed');self.assertIsNone(builds.selected_package(directory,'fixture-device'))

class VPNInstallTests(unittest.TestCase):
    def native(self):
        key=base64.b64encode(bytes(range(1,33))).decode()
        return '[Interface]\nPrivateKey='+key+'\nAddress=10.0.0.2/32\nDNS=1.1.1.1\nJc=3\n[Peer]\nPublicKey='+key+'\nEndpoint=vpn.example:1234\nAllowedIPs=0.0.0.0/0,::/0\n'
    def test_native_config_preserves_keys_addresses_and_obfuscation(self):
        cfg=vpn.parse_access(self.native());self.assertEqual(cfg['addresses'],['10.0.0.2']);self.assertIn('jc=3\n',cfg['uapi']);self.assertIn('private_key='+bytes(range(1,33)).hex(),cfg['uapi']);self.assertIn('allowed_ip=::/0',cfg['uapi'])
    def test_invalid_config_never_installs_dependencies_or_connects(self):
        with patch.object(vpn,'Device') as device,patch('applications.ensure_bridge') as bridge:
            with self.assertRaises(WizardError):vpn.install(Mock(),'192.168.1.20',self.native()+'PostUp=echo bad\n')
            device.assert_not_called();bridge.assert_not_called()
    def test_proxy_bypass_values_are_shell_quoted(self):
        env=vpn.proxy_env("NO_PROXY='$(touch /tmp/unwanted)'\nOTHER=keep\n")
        self.assertIn("NO_PROXY='$(touch /tmp/unwanted),",env);self.assertIn('OTHER=keep',env)

if __name__=='__main__':unittest.main()
