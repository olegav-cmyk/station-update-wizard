"""Startup failures remain actionable even when PowerShell produces no log."""
import io,json,os,socket,ssl,tempfile,unittest,urllib.error
from pathlib import Path
from unittest.mock import Mock,patch
from types import SimpleNamespace
from core import WizardError
from root_diagnostics import failure_details,record_failure,merge_observed,network_failure,download_asset,record_operation_failure
from root_server import check_ports
from rooting import RootManager,CATALOG

def windows_error(code):
    error=OSError('private diagnostic detail');error.winerror=code;return error

class RootDiagnosticsTests(unittest.TestCase):
    def test_shutdown_and_heartbeat_preserve_first_failure(self):
        first=failure_details(windows_error(10048),{'startup_stage':'bind','startup_protocol':'UDP','startup_port':53})
        stopped=merge_observed(first,{'listening':False,'message':'Стенд остановлен. Верните обычный DNS.','heartbeat':123})
        heartbeat=merge_observed(stopped,{'listening':True,'heartbeat':456})
        self.assertEqual(heartbeat['message'],first['message']);self.assertEqual(heartbeat['heartbeat'],456);self.assertFalse(heartbeat['listening'])
        self.assertEqual(merge_observed(heartbeat,failure_details(RuntimeError('cleanup')))['error_code'],10048)
    def test_normal_stop_keeps_its_message_without_error(self):
        self.assertEqual(merge_observed({'listening':True},{'listening':False,'message':'stopped'}),{'listening':False,'message':'stopped'})
    def setUp(self):
        guard=patch("root_diagnostics.port_conflicts",return_value=[]);guard.start();self.addCleanup(guard.stop)
    def test_address_in_use_has_windows_code_and_exact_port(self):
        result=failure_details(windows_error(10048),{'startup_stage':'bind','startup_protocol':'TCP','startup_port':80})
        self.assertIn('WinError 10048',result['message']);self.assertIn('TCP 80',result['message']);self.assertIn('занят',result['message']);self.assertFalse(result['listening'])
    def test_denied_port_does_not_claim_it_is_always_firewall(self):
        result=failure_details(windows_error(10013));self.assertIn('WinError 10013',result['message']);self.assertIn('резервирование',result['message'])
    def test_invalid_local_address_has_specific_instruction(self):
        result=failure_details(windows_error(10049));self.assertIn('LAN-адрес',result['message']);self.assertEqual(result['error_code'],10049)
    def test_posix_socket_code_remains_available(self):
        result=failure_details(OSError(98,'private detail'));self.assertIn('errno 98',result['message']);self.assertIn('занят',result['message'])
    def test_unstructured_exception_message_is_not_exposed_in_ui(self):
        result=failure_details(ValueError('Bearer PRIVATE_FIXTURE'));self.assertNotIn('PRIVATE_FIXTURE',json.dumps(result));self.assertIn('ValueError',result['message'])
    def test_private_traceback_is_readable_immediately_without_server_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'session.json'
            try:raise windows_error(10048)
            except OSError as error:result=record_failure(path,error,{'startup_stage':'bind','startup_protocol':'UDP','startup_port':53})
            text=(path.parent/'startup.PRIVATE.log').read_text(encoding='utf-8')
            self.assertIn('Traceback',text);self.assertIn('WinError 10048',text);self.assertTrue(result['diagnostic_written'])
            self.assertFalse((path.parent/'server.PRIVATE.log').exists());self.assertEqual(json.loads((path.parent/'observed.json').read_text())['startup_port'],53)
    def test_secondary_cleanup_failure_does_not_replace_first_cause(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'session.json';record_failure(path,windows_error(10048),{'startup_port':443,'startup_protocol':'TCP'})
            result=record_failure(path,RuntimeError('cleanup'))
            self.assertEqual(result['error_code'],10048);self.assertIn('TCP 443',result['message']);self.assertIn('cleanup',(path.parent/'startup.PRIVATE.log').read_text())
    def test_corrupted_observed_file_does_not_hide_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'session.json';(path.parent/'observed.json').write_text('partial')
            self.assertEqual(record_failure(path,windows_error(10049))['error_code'],10049)
    def test_preflight_records_udp53_before_binding(self):
        state={};publish=lambda **data:state.update(data)
        with patch('root_server.socket.socket') as factory:
            factory.return_value.__enter__.return_value.bind.side_effect=windows_error(10048)
            with self.assertRaises(OSError):check_ports(publish)
        self.assertEqual((state['startup_protocol'],state['startup_port']),('UDP',53))
    def test_preflight_records_actual_later_port(self):
        state={};publish=lambda **data:state.update(data);udp=Mock();tcp=Mock();tcp.bind.side_effect=windows_error(10013)
        with patch('root_server.socket.socket') as factory:
            factory.return_value.__enter__.side_effect=[udp,tcp]
            with self.assertRaises(OSError):check_ports(publish)
        self.assertEqual((state['startup_protocol'],state['startup_port']),('TCP',80));udp.bind.assert_called_once_with(('0.0.0.0',53))
    @unittest.skipUnless(os.name=='nt','Windows Root launcher')
    def test_parent_forwards_os_error_message_instead_of_type_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp);root=object.__new__(RootManager);model=CATALOG['models']['yandexmini_2'];root.sessions={'192.168.1.20':{'phase':'prepared','directory':tmp,'kit':str(path/'kit'),'platform':'yandexmini_2','version':model['version']}};root.public=lambda:{}
            def launch(*args,**kwargs):
                record_failure(path/'session.json',windows_error(10048),{'startup_stage':'bind','startup_protocol':'TCP','startup_port':443});return SimpleNamespace(returncode=0)
            with patch('rooting.sha',return_value=model['sha256']),patch('rooting.subprocess.run',side_effect=launch):
                with self.assertRaisesRegex(WizardError,'WinError 10048'):root.start('192.168.1.20')
    def test_failed_private_log_write_preserves_numeric_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'session.json';original=Path.open
            def opened(target,*args,**kwargs):
                if target.name=='startup.PRIVATE.log':raise PermissionError('fixture')
                return original(target,*args,**kwargs)
            with patch.object(Path,'open',opened):result=record_failure(path,windows_error(10013))
            self.assertFalse(result['diagnostic_written']);self.assertEqual(result['error_code'],10013);self.assertIn('WinError 10013',json.loads((path.parent/'observed.json').read_text())['message'])

    @unittest.skipUnless(os.name=='nt','Windows Root launcher')
    def test_manual_dns_does_not_contact_router_even_on_restart(self):
        for manual in [True,False]:
            with self.subTest(manual=manual),tempfile.TemporaryDirectory() as tmp:
                root=object.__new__(RootManager);root.sessions={'172.16.1.11':{'phase':'stopped','directory':tmp,'kit':tmp,'platform':'bergamot','version':'adb-only','mode':'adb-only','manual_dns':manual}}
                router=SimpleNamespace(plan_helper=Mock(side_effect=urllib.error.URLError('router unavailable')))
                root.app=SimpleNamespace(router_dns=router);root.public=lambda:{};root.wait_ready=Mock()
                with patch('rooting.subprocess.run',return_value=SimpleNamespace(returncode=0)) as launch:
                    if manual:
                        root.start('172.16.1.11');router.plan_helper.assert_not_called();launch.assert_called_once();root.wait_ready.assert_called_once()
                        saved=json.loads((Path(tmp)/'session.json').read_text());self.assertTrue(saved['manual_dns']);self.assertNotIn('target_dhcp',saved)
                    else:
                        with self.assertRaises(urllib.error.URLError):root.start('172.16.1.11')
                        router.plan_helper.assert_called_once_with('172.16.1.11');launch.assert_not_called()

    @unittest.skipUnless(os.name=='nt','Windows Root launcher')
    def test_manual_dns_rejects_leftover_temporary_dhcp_before_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=object.__new__(RootManager);root.public=lambda:{};root.sessions={'172.16.1.11':{'phase':'prepared','directory':tmp,'kit':tmp,'platform':'bergamot','version':'adb-only','mode':'adb-only','manual_dns':True,'target_dhcp':{'fixture':True}}}
            with patch('rooting.subprocess.run') as launch,self.assertRaisesRegex(WizardError,'DHCP'):root.start('172.16.1.11')
            launch.assert_not_called()

    def test_download_error_names_stage_and_host_and_flushes_private_log(self):
        for reason,expected in [(socket.gaierror(11001,'PRIVATE_FIXTURE'),'DNS'),(ssl.SSLCertVerificationError('PRIVATE_FIXTURE'),'сертификата TLS'),(TimeoutError('PRIVATE_FIXTURE'),'тайм-аут'),(ConnectionRefusedError('PRIVATE_FIXTURE'),'отклонено')]:
            with self.subTest(reason=type(reason).__name__),tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp)/'asset.zip'
                with patch('root_diagnostics.urllib.request.urlopen',side_effect=urllib.error.URLError(reason)),self.assertRaises(WizardError) as raised:download_asset('https://example.test/secret-token',path,10,'загрузка Root-kit')
                message=str(raised.exception);self.assertIn(expected,message);self.assertIn('Root-kit',message);self.assertIn('example.test',message)
                self.assertNotIn('PRIVATE_FIXTURE',message);self.assertNotIn('secret-token',message);self.assertFalse(path.exists())
                self.assertIn('Traceback',(Path(tmp)/'network.PRIVATE.log').read_text(encoding='utf-8'))
                self.assertEqual(json.loads((Path(tmp)/'network.PRIVATE.json').read_text())['source_host'],'example.test')

    def test_http_error_is_distinct_from_router_and_download_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            message=str(network_failure(tmp,urllib.error.HTTPError('https://example.test/private',403,'private',{},None),'подготовка роутера','http://172.16.1.1/'))
            self.assertIn('HTTP 403',message);self.assertIn('172.16.1.1',message);self.assertIn('роутера',message)
            path=Path(tmp)/'asset'
            with patch('root_diagnostics.urllib.request.urlopen',return_value=io.BytesIO(b'oversized')),self.assertRaisesRegex(WizardError,'размер'):download_asset('https://example.test',path,3,'Root-kit')
            self.assertFalse(path.exists())
            with patch('root_diagnostics.urllib.request.urlopen',return_value=io.BytesIO(b'OK')):download_asset('https://example.test',path,3,'Root-kit')
            self.assertEqual(path.read_bytes(),b'OK')

    def test_root_operation_log_identifies_exact_caller_and_only_address_context(self):
        from core import validate_host
        with tempfile.TemporaryDirectory() as tmp:
            try:validate_host('172.16.1.5\u200b','этого ПК')
            except WizardError as error:
                path=record_operation_failure(tmp,error,'experimental-prepare',{'station_ip':'172.16.1.11','lan_ip':'172.16.1.5\u200b','manual_dns':True,'password':'PRIVATE_PASSWORD','token':'PRIVATE_TOKEN'})
            text=Path(path).read_text(encoding='utf-8');self.assertIn('Traceback',text);self.assertIn('test_root_operation_log',text);self.assertIn('experimental-prepare',text);self.assertIn('\\u200b',text)
            self.assertIn('этого ПК',text);self.assertNotIn('PRIVATE_PASSWORD',text);self.assertNotIn('PRIVATE_TOKEN',text)

    def test_root_stop_validation_error_links_immediate_private_traceback(self):
        import threading
        from server import Application
        from core import validate_host
        with tempfile.TemporaryDirectory() as tmp:
            host='172.16.1.11';app=object.__new__(Application)
            app.private=Path(tmp);app.coordinator=SimpleNamespace(profiles={});app.providers=SimpleNamespace(sessions={});app.settings={'router':{'type':'zte-stock','address':'172.16.1.1'}}
            app.rooting=SimpleNamespace(stop=lambda h:validate_host('','роутера ZTE'));app.mutex=threading.RLock();app.tracked_host=host;app.station_operations={host:{'status':'running'}};app.error=''
            app.work({'action':'root-stop','host':host})
            self.assertIn('роутера ZTE',app.error);self.assertIn('root-operation.PRIVATE.log',app.error);self.assertFalse(app.busy)
            text=(Path(tmp)/'diagnostics/root-operation.PRIVATE.log').read_text(encoding='utf-8');self.assertIn('root-stop',text);self.assertIn('validate_host',text)
            self.assertEqual(json.loads((Path(tmp)/'station-operations.json').read_text())[host]['error'],app.error)

    def test_initial_check_explains_stopped_server_unrecognized_and_denied_requests(self):
        import threading
        from server import Application
        with tempfile.TemporaryDirectory() as tmp:
            host='172.16.1.11';app=object.__new__(Application)
            app.private=Path(tmp);app.coordinator=SimpleNamespace(profiles={});app.providers=SimpleNamespace(sessions={});app.settings={}
            app.mutex=threading.RLock();app.tracked_host=host;app.station_operations={host:{'status':'running'}};app.error='';app.refresh=Mock()
            app.initial_setup=SimpleNamespace(public=lambda:{host:{'prepared':False,'done':False,'factory':'','install_reason':'Повторите подготовку в шаге 1, чтобы обновить локальный сервер.'}})
            app.rooting=SimpleNamespace(public=lambda:{host:{'last_station_request':10,'last_denied_request':11}})
            app.work({'action':'initial-check','host':host})
            self.assertIn('Локальный сервер подготовки не готов',app.error);self.assertIn('обновить локальный сервер',app.error);self.assertNotIn('Запрос станции пока не получен',app.error)
            app.initial_setup=SimpleNamespace(public=lambda:{host:{'prepared':True,'done':False,'factory':''}})
            app.error='';app.work({'action':'initial-check','host':host});self.assertIn('запрос заводской прошивки не опознан',app.error)
            app.rooting=SimpleNamespace(public=lambda:{host:{'last_denied_request':11}})
            app.error='';app.work({'action':'initial-check','host':host});self.assertIn('отклонил',app.error)
            app.rooting=SimpleNamespace(public=lambda:{host:{}})
            app.error='';app.work({'action':'initial-check','host':host});self.assertIn('Запрос станции пока не получен',app.error)
            app.initial_setup=SimpleNamespace(public=lambda:{host:{'prepared':True,'done':False,'factory':'factory-3'}})
            app.error='';app.work({'action':'initial-check','host':host});self.assertEqual(app.error,'');self.assertIn('Запрос выбранной станции получен',app.notice)

    def test_root_operation_log_failure_keeps_original_error_available(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'open',side_effect=PermissionError('fixture')):
            self.assertEqual(record_operation_failure(tmp,WizardError('original'),'root-stop'),'')

    def test_root_server_exits_when_master_process_is_gone(self):
        from root_server import master_alive
        with tempfile.TemporaryDirectory() as tmp:
            instance=Path(tmp)/'instance.json';self.assertFalse(master_alive(instance))
            instance.write_text(json.dumps({'pid':os.getpid()}),encoding='utf-8');self.assertTrue(master_alive(instance))
            instance.write_text(json.dumps({'pid':0}),encoding='utf-8');self.assertFalse(master_alive(instance))
            instance.write_text(json.dumps({'pid':'fixture'}),encoding='utf-8');self.assertFalse(master_alive(instance))
            instance.write_text('partial',encoding='utf-8');self.assertFalse(master_alive(instance))

    def test_start_stops_our_live_leftover_stand_before_launching(self):
        with tempfile.TemporaryDirectory() as tmp:
            private=Path(tmp);folder=private/'root'/'session1';folder.mkdir(parents=True)
            (folder/'session.json').write_text(json.dumps({'host':'192.168.1.20','directory':str(folder)}),encoding='utf-8')
            (folder/'observed.json').write_text(json.dumps({'pid':4242}),encoding='utf-8')
            phone=private/'root'/'phone';phone.mkdir(parents=True)
            (phone/'session.json').write_text(json.dumps({'host':'192.168.1.21','transport':'phone-usb'}),encoding='utf-8')
            (phone/'observed.json').write_text(json.dumps({'pid':5252}),encoding='utf-8')
            dead=private/'root'/'dead';dead.mkdir(parents=True)
            (dead/'session.json').write_text(json.dumps({'host':'192.168.1.22'}),encoding='utf-8')
            (dead/'observed.json').write_text(json.dumps({'pid':6262}),encoding='utf-8')
            m=object.__new__(RootManager);m.sessions={};m.app=SimpleNamespace(private=private)
            calls=[0]
            def stopped(pid):
                if pid!=4242:return False
                calls[0]+=1;return calls[0]<3
            with patch('rooting.process_alive',side_effect=stopped),patch('rooting.time.sleep'):
                self.assertEqual(m.stop_leftovers(),[4242])
            self.assertTrue((folder/'stop.request').exists());self.assertFalse((phone/'stop.request').exists());self.assertFalse((dead/'stop.request').exists())
            with patch('rooting.process_alive',side_effect=lambda pid:pid==4242),patch('rooting.time.sleep') as sleep:
                self.assertEqual(m.stop_leftovers(),[4242])
            sleep.assert_called()

    def test_start_refuses_while_another_root_stand_is_listening(self):
        with tempfile.TemporaryDirectory() as tmp:
            model=CATALOG['models']['yandexmini_2'];m=object.__new__(RootManager)
            m.sessions={'192.168.1.20':{'phase':'prepared','directory':tmp,'kit':str(Path(tmp)/'kit'),'platform':'yandexmini_2','version':model['version']}}
            m.public=lambda:{'192.168.1.20':{'listening':False},'192.168.1.21':{'listening':True}}
            with self.assertRaisesRegex(WizardError,'другого Root-стенда'):m.start('192.168.1.20')

    @unittest.skipUnless(os.name=='nt','Windows Root launcher')
    def test_stuck_own_stand_process_goes_to_cleanup_instead_of_blocking_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            m=object.__new__(RootManager);m.sessions={'192.168.1.20':{'directory':tmp,'phase':'running','approved_factory':''}};m.public=lambda:{'192.168.1.20':{'pid':123,'streaming':False,'listening':False}};m.start=Mock()
            with patch('rooting.process_alive',return_value=True),patch('rooting.lease_status',return_value={}),patch('rooting.time.sleep'),patch.object(m,'start') as start:
                m.restart_observation('192.168.1.20')
            start.assert_called_once();self.assertTrue((Path(tmp)/'stop.request').exists())
            m.public=lambda:{'192.168.1.20':{'pid':123,'streaming':False,'listening':True}}
            with patch('rooting.process_alive',return_value=True),patch('rooting.lease_status',return_value={}),patch('rooting.time.sleep'),self.assertRaisesRegex(WizardError,'второй экземпляр'):
                m.restart_observation('192.168.1.20')

if __name__=='__main__':unittest.main()
