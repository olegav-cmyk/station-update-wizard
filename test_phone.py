import json,socket,struct,tempfile,threading,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from core import ADB,WizardError,save
import phone_transport as routes
from phone_manager import PhoneManager,usb_devices,check_processes
from phone_root import ingress,peer_gate
from lifecycle import idle,RestartError

class USBTests(unittest.TestCase):
    def test_pc_relay_failure_is_distinguished_from_phone_failure(self):
        phone=Mock();relay=Mock();phone.poll.return_value=None;relay.poll.return_value=2
        with self.assertRaisesRegex(WizardError,'ретранслятор ПК'):check_processes(phone,relay)
        relay.poll.return_value=None;phone.poll.return_value=2
        with self.assertRaisesRegex(WizardError,'Телефон не подтвердил'):check_processes(phone,relay)
        phone.poll.return_value=None;check_processes(phone,relay)
    def tearDown(self):routes._routes.clear()
    def test_usb_only_and_authorization_states(self):
        rows=usb_devices('List of devices attached\nUSB1 device product:p model:Vivo_X200 transport_id:1\nUSB2 unauthorized\n192.168.1.2:5555 device\nemulator-5554 device\n* daemon started successfully *\n')
        self.assertEqual([r['serial'] for r in rows],['USB1','USB2']);self.assertEqual(rows[0]['model'],'Vivo X200')
    def test_owned_routes_fail_closed_and_check_identity(self):
        valid=[True];routes.register('192.168.1.20','ID01',{'adb':20001,'ssh':20002},lambda:valid[0],'owner')
        self.assertEqual(routes.endpoint('192.168.1.20','ssh','ID01'),('127.0.0.1',20002))
        with self.assertRaises(WizardError):routes.endpoint('192.168.1.20','ssh','OTHER')
        valid[0]=False
        with self.assertRaises(WizardError):routes.endpoint('192.168.1.20','adb')
        routes.unregister('192.168.1.20','foreign');self.assertTrue(routes.registered('192.168.1.20'))
        routes.unregister('192.168.1.20','owner');self.assertIsNone(routes.endpoint('192.168.1.20','adb'))
    def test_adb_uses_station_server_and_local_peer(self):
        routes.register('192.168.1.20','ID01',{'adb':20001,'ssh':20002},lambda:True,'owner')
        adb=ADB('adb.exe','192.168.1.20');self.assertEqual(adb.serial,'127.0.0.1:20001')
        with patch('core.subprocess.run') as run:
            run.return_value=SimpleNamespace(returncode=0,stdout=b'0',stderr=b'');adb.call('connect',adb.serial)
            self.assertIn('15046',run.call_args.args[0]);self.assertNotIn('5037',run.call_args.args[0])
    def test_phone_sessions_block_shutdown_until_restored(self):
        for phase in ['preparing','starting','running','stopping','recovery_required']:
            with self.subTest(phase=phase),self.assertRaises(RestartError):idle({'busy':False,'phone':{'sessions':{'host':{'phase':phase}}}})
        idle({'busy':False,'phone':{'sessions':{'host':{'phase':'stopped'}}}})
    def test_restart_requires_recovery_without_automatic_hotspot_start(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/'phone').mkdir();save(root/'phone/sessions.PRIVATE.json',{'host':{'phase':'running','serial':'USB1'}})
            app=SimpleNamespace(private=root);m=PhoneManager(app)
            self.assertEqual(m.sessions['host']['phase'],'recovery_required');self.assertFalse(m.runtime)

class IngressTests(unittest.TestCase):
    def test_gate_requires_current_single_peer_and_exact_epoch(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'gate';base={'admitted':True,'upstream':True,'at':time.time(),'epoch':'session:mac'};save(p,base)
            self.assertTrue(peer_gate(p,'session:mac'));self.assertFalse(peer_gate(p,'other'))
            for change in [{'at':time.time()-13},{'at':time.time()+60},{'admitted':False},{'upstream':False}]:
                save(p,{**base,**change});self.assertFalse(peer_gate(p,'session:mac'))
    def test_authenticated_length_preface_does_not_consume_http_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'gate';save(path,{'admitted':True,'upstream':True,'at':time.time(),'epoch':'epoch'})
            for token,epoch,success in [('a'*64,'epoch',True),('b'*64,'epoch',False),('a'*64,'other',False)]:
                a,b=socket.socketpair()
                try:
                    prefix=json.dumps({'token':token,'epoch':epoch}).encode();a.sendall(struct.pack('!H',len(prefix))+prefix+b'GET / HTTP/1.1\r\n')
                    if success:ingress(b,'a'*64,path);self.assertEqual(b.recv(4),b'GET ')
                    else:
                        with self.assertRaises(WizardError):ingress(b,'a'*64,path)
                finally:a.close();b.close()

class ManagerTests(unittest.TestCase):
    def manager(self,root):
        app=SimpleNamespace(private=Path(root),event=Mock(),settings={},coordinator=SimpleNamespace(profiles={}),rooting=SimpleNamespace(sessions={}),initial_setup=SimpleNamespace(plans={}))
        return PhoneManager(app)
    def test_hotspot_password_is_migrated_once_and_survives_restart(self):
        from configuration import Configuration
        with tempfile.TemporaryDirectory() as td,patch.object(Configuration,'autofill'):
            m=self.manager(td);m.app.configuration=Configuration(td);m.sessions={'old':{'ssid':'Alice-Test','password':'87654321','updated':10},'new':{'ssid':'Alice-Test','password':'12345678','updated':20}}
            with patch('phone_manager.secrets.randbelow') as random:
                self.assertEqual(m.hotspot_credentials(),('Alice-Test','12345678'));self.assertEqual(m.hotspot_credentials(),('Alice-Test','12345678'));random.assert_not_called()
            m.app.configuration=Configuration(td);m.sessions={};self.assertEqual(m.hotspot_credentials(),('Alice-Test','12345678'));self.assertNotIn('12345678',m.app.configuration.path.read_text());self.assertNotIn('password_protected',json.dumps(m.app.configuration.public()))
    def test_hotspot_generates_password_only_on_first_use(self):
        from configuration import Configuration
        with tempfile.TemporaryDirectory() as td,patch.object(Configuration,'autofill'):
            m=self.manager(td);m.app.configuration=Configuration(td)
            with patch('phone_manager.secrets.randbelow',return_value=12345678) as random:
                self.assertEqual(m.hotspot_credentials()[1],'12345678');self.assertEqual(m.hotspot_credentials()[1],'12345678');random.assert_called_once()
    def test_missing_hotspot_cannot_be_reported_ready_or_admitted(self):
        with tempfile.TemporaryDirectory() as td:
            m=self.manager(td);m.sessions['host']={'phase':'running','directory':td,'hotspot_ready':True,'hotspot_present':False,'network_probe':True};relay=Mock();relay.poll.return_value=None;phone=Mock();phone.poll.return_value=None;m.runtime['host']={'relay':relay,'phone':phone}
            save(Path(td)/'gate.PRIVATE.json',{'admitted':True,'upstream':True,'at':time.time()})
            self.assertFalse(m.admitted('host'));result=m.public()['sessions']['host'];self.assertFalse(result['ready']);self.assertIn('больше не готовы',result['message'])
    def test_cleanup_report_must_confirm_all_resources_before_delete(self):
        with tempfile.TemporaryDirectory() as td:
            m=self.manager(td);m.sessions['host']={'directory':td,'remote':'/data/local/tmp/station-wizard-phone-'+'a'*32,'serial':'USB1','phone_started':True}
            def command(*args,**kwargs):
                if args[:2]==('shell','sha256sum'):return SimpleNamespace(returncode=0,stdout=b'hash')
                if args[:2]==('shell','cat'):return SimpleNamespace(returncode=0,stdout=b'{"hotspot_stopped": false, "test_interface_removed": true, "normal_upstream_preference_restored":true}')
                return SimpleNamespace(returncode=0,stdout=b'Vivo')
            m.command=Mock(side_effect=command)
            with patch('phone_manager.sha',return_value='hash'),self.assertRaisesRegex(WizardError,'не подтвердил'):m.recover('host')
            self.assertFalse(any(c.args[:2]==('shell','rm') for c in m.command.call_args_list));self.assertNotEqual(m.sessions['host'].get('phase'),'stopped')
    def test_return_home_verifies_direct_identity_before_stopping_usb(self):
        with tempfile.TemporaryDirectory() as td:
            m=self.manager(td);m.app.coordinator.profiles['192.168.1.20']={'host':'192.168.1.20','device_id':'ID01'};m.sessions['192.168.1.20']={'directory':td};m.stop=Mock()
            with patch('core.Device') as device:
                device.return_value.__enter__.return_value.run.return_value=b'0\n';m.home_check('192.168.1.20','192.168.1.20');self.assertTrue(device.call_args.kwargs['direct']);m.stop.assert_called_once()
            m.stop.reset_mock()
            with patch('core.Device',side_effect=WizardError('not home')),self.assertRaises(WizardError):m.home_check('192.168.1.20','192.168.1.20')
            m.stop.assert_not_called()
    def test_no_station_rewrite_and_no_router_action_on_empty_usb_selection(self):
        with tempfile.TemporaryDirectory() as td:
            m=self.manager(td);m.app.coordinator.profiles['192.168.1.20']={};m.app.rooting.public=lambda:{};m.app.router_dns=SimpleNamespace(sessions={});m.scan=lambda:[{'serial':'USB1','state':'device'}]
            with patch('phone_manager.os.name','nt'),self.assertRaisesRegex(WizardError,'USB-отладку'):m.prepare('192.168.1.20','')
            self.assertFalse(m.sessions)
    def test_expiring_hotspot_cannot_start_flash(self):
        with tempfile.TemporaryDirectory() as td:
            m=self.manager(td);m.sessions['host']={'phase':'running','directory':td,'started':time.time(),'duration':600};m.admitted=lambda h:True
            with self.assertRaisesRegex(WizardError,'20 минут'):m.flash_ready('host')
            m.sessions['host']['duration']=3600;m.flash_ready('host')
            m.admitted=lambda h:False
            with self.assertRaisesRegex(WizardError,'не подтверждены'):m.flash_ready('host')
    def test_ssh_repair_without_prepared_root_session_keeps_old_dns_behavior(self):
        from rooting import RootManager
        m=RootManager.__new__(RootManager);m.sessions={};m.app=SimpleNamespace();m.restore_station_dns('192.168.1.20',{})

if __name__=='__main__':unittest.main()
