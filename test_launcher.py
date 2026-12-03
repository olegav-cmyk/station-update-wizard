import importlib.util,io,unittest,json,tempfile
from pathlib import Path
from unittest.mock import patch,Mock
import bootstrap

class LauncherTests(unittest.TestCase):
    def test_windows_launchers_have_crlf(self):
        root=Path(__file__).resolve().parent
        paths=[root/'run-wizard.cmd']
        outer=root.parent/'ЗАПУСТИТЬ_МАСТЕР_ОБНОВЛЕНИЯ.cmd'
        if outer.exists():paths.append(outer)
        for p in paths:
            b=p.read_bytes();self.assertNotIn(b'\n',b.replace(b'\r\n',b''),p.name);self.assertFalse(b.startswith(b'\xef\xbb\xbf'))
    def test_browser_failure_still_prints_link(self):
        with patch('bootstrap.os.startfile',side_effect=OSError('no association'),create=True),patch('bootstrap.webbrowser.open',return_value=False),patch('sys.stdout',new_callable=io.StringIO) as out:
            bootstrap.open_interface('http://127.0.0.1:18976/?token=fixture')
            self.assertIn('http://127.0.0.1:18976/',out.getvalue());self.assertIn('Скопируйте ссылку',out.getvalue())
    def test_existing_server_reused_without_starting_another(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'StationUpdateWizard';p.mkdir();(p/'instance.json').write_text(json.dumps({'url':'http://127.0.0.1:18976/?token=fixture'}),encoding='utf-8')
            response=Mock();response.read.return_value='<title>Мастер обновления</title>'.encode();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
            state=Mock();state.read.return_value=json.dumps({'version':json.loads((Path(bootstrap.__file__).parent/'manifest.json').read_text())['version']}).encode();state.__enter__=Mock(return_value=state);state.__exit__=Mock(return_value=False)
            with patch.dict('bootstrap.os.environ',{'LOCALAPPDATA':t}),patch('bootstrap.urllib.request.urlopen',side_effect=[response,state]),patch('bootstrap.open_interface') as opening,patch('bootstrap.subprocess.run') as spawn,patch('sys.stdout',new_callable=io.StringIO):
                bootstrap.main();opening.assert_called_once();spawn.assert_not_called()
    def test_old_server_requires_restart_without_second_process(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'StationUpdateWizard';p.mkdir();(p/'instance.json').write_text(json.dumps({'url':'http://127.0.0.1:18976/?token=fixture'}))
            response=Mock();response.read.return_value=b'<meta content="Station Wizard">';response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
            state=Mock();state.read.return_value=b'{}';state.__enter__=Mock(return_value=state);state.__exit__=Mock(return_value=False)
            with patch.dict('bootstrap.os.environ',{'LOCALAPPDATA':t}),patch('bootstrap.urllib.request.urlopen',side_effect=[response,state]),patch('bootstrap.subprocess.run') as spawn,patch('bootstrap.open_interface') as opening,patch('sys.stdout',new_callable=io.StringIO) as output:
                with self.assertRaises(SystemExit):bootstrap.main()
                spawn.assert_not_called();opening.assert_not_called();self.assertIn('Ctrl+C',output.getvalue())
if __name__=='__main__':unittest.main()
