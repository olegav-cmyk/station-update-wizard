import os,tempfile,time,unittest,json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import root_health as h
from rooting import RootManager
from core import WizardError

class HealthTests(unittest.TestCase):
    def ready_manager(self,tmp,states):
        m=object.__new__(RootManager);m.sessions={'host':{'directory':tmp,'phase':'prepared','target_dhcp':{'pc':'192.168.1.10'}}};m.public=Mock(side_effect=[{'host':s} for s in states]);(Path(tmp)/'observed.json').write_text(json.dumps({'listening':True,'helper_revision':h.HELPER_REVISION}));return m
    def test_waits_for_dns_even_when_http_and_dhcp_already_started(self):
        with tempfile.TemporaryDirectory() as tmp:
            first={'listening':False,'dhcp_ready':True,'helper_current':True,'message':'DNS UDP 53 ещё запускается'};second={**first,'listening':True};m=self.ready_manager(tmp,[first,second])
            with patch('rooting.time.sleep') as sleep:m.wait_ready('host',attempts=2)
            self.assertEqual(m.public.call_count,2);sleep.assert_called_once_with(.5)
    def test_waits_for_dhcp_not_only_http(self):
        with tempfile.TemporaryDirectory() as tmp:
            first={'listening':True,'dhcp_ready':False,'helper_current':True};m=self.ready_manager(tmp,[first,{**first,'dhcp_ready':True}])
            with patch('rooting.time.sleep'):m.wait_ready('host',attempts=2)
            self.assertEqual(m.public.call_count,2)
    def test_dns_timeout_explains_actual_component_and_saves_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            m=self.ready_manager(tmp,[{'listening':False,'dhcp_ready':True,'helper_current':True,'message':'На ПК не отвечает DNS UDP 53'}])
            with patch('rooting.time.sleep'),self.assertRaisesRegex(WizardError,'DNS UDP 53'):m.wait_ready('host',attempts=1)
            self.assertTrue(json.loads((Path(tmp)/'readiness.PRIVATE.json').read_text())['expected_dhcp']);self.assertEqual(m.sessions['host']['phase'],'running')
    def test_missing_dhcp_reports_udp67_and_no_router_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            m=self.ready_manager(tmp,[{'listening':True,'dhcp_ready':False,'dhcp_requested':False,'helper_current':True}])
            with patch('rooting.time.sleep'),self.assertRaisesRegex(WizardError,'DHCP UDP 67.*без конфигурации DHCP'):m.wait_ready('host',attempts=1)
    def test_worker_failure_is_not_hidden_by_generic_dhcp_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            m=self.ready_manager(tmp,[]);(Path(tmp)/'observed.json').write_text('{"error_type":"OSError","message":"UDP 67; WinError 10048"}')
            with self.assertRaisesRegex(WizardError,'WinError 10048'):m.wait_ready('host',attempts=1)
            m.public.assert_not_called()
    def test_health_reports_individual_tcp_and_dns_checks(self):
        with patch.object(h,'reachable',side_effect=[True,False]),patch.object(h,'dns_reachable',return_value=False):r=h.service_checks('192.168.1.10')
        self.assertEqual(r['tcp_ready'],{'80':True,'443':False});self.assertFalse(r['dns_ready']);self.assertIn('TCP 443',r['message']);self.assertIn('DNS UDP 53',r['message'])
    def test_restart_preserves_existing_ics_grant_and_waits_for_return(self):
        with tempfile.TemporaryDirectory() as tmp:
            m=object.__new__(RootManager);m.sessions={'host':{'directory':tmp,'phase':'running','approved_factory':''}};m.public=lambda:{'host':{'pid':123,'streaming':False}};m.start=Mock()
            with patch('rooting.process_alive',return_value=False),patch('rooting.lease_status',side_effect=[{'phase':'stopped','restore_required':True},{'phase':'restored'}]):m.restart_observation('host')
            m.start.assert_called_once_with('host',stop_ics=True)
    def assess(self,observed,alive=True,tcp=True,dns=True):
        with patch.object(h,'process_alive',return_value=alive),patch.object(h,'reachable',return_value=tcp),patch.object(h,'dns_reachable',return_value=dns):return h.assess(observed,'192.168.1.10',100,now=105)
    def test_dead_process_invalidates_old_ready_file(self):
        result=self.assess({'listening':True,'pid':123},alive=False)
        self.assertFalse(result['listening']);self.assertTrue(result['process_dead'])
    def test_current_process_is_alive(self):self.assertTrue(h.process_alive(os.getpid(),time.time()))
    def test_unknown_or_reused_pid_is_not_alive(self):
        self.assertFalse(h.process_alive(None));self.assertFalse(h.process_alive(-1))
        if os.name=='nt':self.assertFalse(h.process_alive(os.getpid(),0))
    def test_missing_permissions_never_claim_ready(self):self.assertFalse(self.assess({'listening':True,'pid':123},alive=None)['listening'])
    def test_tcp_without_dns_is_not_ready(self):self.assertFalse(self.assess({'listening':True,'pid':123},dns=False)['listening'])
    def test_missing_tcp_is_not_ready(self):self.assertFalse(self.assess({'listening':True,'pid':123},tcp=False)['listening'])
    def test_stale_heartbeat_is_not_ready(self):self.assertFalse(self.assess({'listening':True,'pid':123,'heartbeat':80})['listening'])
    def test_live_process_and_services_are_ready(self):self.assertTrue(self.assess({'listening':True,'pid':123,'heartbeat':100})['listening'])
    def test_restart_never_restores_dns_or_approves_flash(self):
        with tempfile.TemporaryDirectory() as tmp:
            m=object.__new__(RootManager);m.sessions={'192.168.1.20':{'directory':tmp,'phase':'running','approved_factory':''}};m.app=SimpleNamespace(router_dns=Mock());m.public=lambda:{'192.168.1.20':{'pid':123,'streaming':False}}
            with patch('rooting.process_alive',return_value=False),patch.object(m,'start') as start:m.restart_observation('192.168.1.20')
            start.assert_called_once();m.app.router_dns.restore_if_active.assert_not_called();self.assertEqual(m.sessions['192.168.1.20']['approved_factory'],'')
    def test_restart_refuses_approved_flash(self):
        m=object.__new__(RootManager);m.sessions={'192.168.1.20':{'approved_factory':'factory'}};m.public=lambda:{}
        with self.assertRaises(WizardError):m.restart_observation('192.168.1.20')
    def test_finish_before_adb_gives_specific_error_without_adb_commands(self):
        m=object.__new__(RootManager)
        with patch('rooting.reachable',return_value=False),patch('rooting.ADB') as adb,self.assertRaisesRegex(WizardError,'ADB колонки пока недоступен'):m.finish('192.168.1.20')
        adb.assert_not_called()
    def test_factory3_stays_observation_until_exact_approval(self):
        from root_server import request_policy
        from urllib.parse import urlencode
        from rooting import CATALOG
        factory='0.17.1.32.1145264292.20211203.factory-3.FACTORY.factory'
        self.assertIn(factory,CATALOG['models']['yandexmini_2']['known_factory'])
        s={'station_ip':'192.168.1.20','device_id':'FIXTURE','platform':'yandexmini_2','version':'target','approved_factory':''}
        url='/check_updates?'+urlencode({'device_id':'FIXTURE','platform':s['platform'],'version':factory})
        self.assertEqual(request_policy(s,s['station_ip'],url),'observe');s['approved_factory']=factory;self.assertEqual(request_policy(s,s['station_ip'],url),'allow')
        self.assertEqual(request_policy(s,'192.168.1.21',url),'deny')
    def test_public_state_rejects_dead_process_and_preserves_dns_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            m=object.__new__(RootManager);m.sessions={'192.168.1.20':{'directory':tmp,'lan_ip':'192.168.1.10','phase':'running'}}
            (Path(tmp)/'observed.json').write_text('{"listening":true,"pid":123}')
            with patch('rooting.assess',return_value={'listening':False,'process_dead':True,'message':'DNS still points to PC'}),patch('rooting.reachable',return_value=False):result=m.public()['192.168.1.20']
            self.assertFalse(result['listening']);self.assertEqual(result['phase'],'stopped');self.assertIn('DNS',result['message'])
    def test_public_tolerates_transient_permission_error_on_observed_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            m=object.__new__(RootManager);m.sessions={'192.168.1.20':{'directory':tmp,'lan_ip':'192.168.1.10','phase':'running'}};(Path(tmp)/'observed.json').write_text(json.dumps({'listening':True,'pid':123,'helper_revision':h.HELPER_REVISION}))
            real=Path.read_text;reads=[0]
            def read(path,*args,**kwargs):
                if path.name=='observed.json':
                    reads[0]+=1
                    if reads[0]==1:raise PermissionError(13,'locked')
                return real(path,*args,**kwargs)
            with patch.object(Path,'read_text',read),patch('rooting.assess',return_value={'listening':True}),patch('rooting.reachable',return_value=False):
                first=m.public()['192.168.1.20'];second=m.public()['192.168.1.20']
            self.assertEqual(first['phase'],'running');self.assertTrue(second['listening']);self.assertTrue(second['helper_current'])
    def test_heartbeat_is_not_a_changing_ui_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            m=object.__new__(RootManager);m.sessions={'192.168.1.20':{'directory':tmp,'lan_ip':'192.168.1.10','phase':'running'}}
            (Path(tmp)/'observed.json').write_text(json.dumps({'listening':True,'pid':123,'heartbeat':100,'helper_revision':h.HELPER_REVISION}))
            with patch('rooting.assess',return_value={'listening':True}),patch('rooting.reachable',return_value=False):result=m.public()['192.168.1.20']
            self.assertNotIn('heartbeat',result);self.assertTrue(result['helper_current']);self.assertFalse(result['adb_available'])

    def dns_manager(self,tmp):
        m=object.__new__(RootManager);m.sessions={'192.168.1.20':{'directory':tmp,'lan_ip':'192.168.1.10'}};dns=Mock();dns.sessions={'192.168.1.20':{'status':'configured'}};m.app=SimpleNamespace(router_dns=dns);return m,dns
    def test_dns_renew_waits_for_station_before_helper_can_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            m,dns=self.dns_manager(tmp);device=Mock();device.read.side_effect=[b'forward-addr: "192.168.1.10"',b'forward-addr: "192.168.1.1"']
            with patch('core.Device') as connection,patch('rooting.time.sleep'):
                connection.return_value.__enter__.return_value=device;m.restore_station_dns('192.168.1.20',{})
            dns.restore_if_active.assert_called_once_with('192.168.1.20');self.assertEqual(device.read.call_count,2)
            self.assertEqual(device.run.call_args_list[0].args,('dhcpcd -n wlan0',));self.assertNotIn('dns_renew_pending',m.sessions['192.168.1.20'])
    def test_dns_renew_failure_preserves_pending_recovery_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            m,dns=self.dns_manager(tmp);device=Mock();device.read.return_value=b'forward-addr: "192.168.1.10"'
            with patch('core.Device') as connection,patch('rooting.time.sleep'),self.assertRaisesRegex(WizardError,'Стенд оставлен включённым'):
                connection.return_value.__enter__.return_value=device;m.restore_station_dns('192.168.1.20',{})
            self.assertTrue(m.sessions['192.168.1.20']['dns_renew_pending']);self.assertTrue(json.loads((Path(tmp)/'session.json').read_text())['dns_renew_pending'])
    def test_manual_dns_without_managed_change_is_left_to_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            m,dns=self.dns_manager(tmp);dns.sessions={}
            with patch('core.Device') as device:m.restore_station_dns('192.168.1.20',{})
            device.assert_not_called();dns.restore_if_active.assert_not_called()

if __name__=='__main__':unittest.main()
