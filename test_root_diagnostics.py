"""Startup failures remain actionable even when PowerShell produces no log."""
import json,os,socket,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from types import SimpleNamespace
from core import WizardError
from root_diagnostics import failure_details,record_failure,merge_observed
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

if __name__=='__main__':unittest.main()
