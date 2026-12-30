import importlib.util,io,unittest,json,tempfile,os,shutil,subprocess,sys,hashlib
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
            p=Path(t)/'StationUpdateWizard';p.mkdir();(p/'instance.json').write_text(json.dumps({'url':'http://127.0.0.1:18976/','token':'fixture'}),encoding='utf-8')
            state=Mock();state.read.return_value=json.dumps({'version':json.loads((Path(bootstrap.__file__).parent/'manifest.json').read_text())['version']}).encode();state.__enter__=Mock(return_value=state);state.__exit__=Mock(return_value=False)
            login=Mock();login.read.return_value=json.dumps({'url':'http://127.0.0.1:18976/login/fixture'}).encode();login.__enter__=Mock(return_value=login);login.__exit__=Mock(return_value=False)
            with patch.dict('bootstrap.os.environ',{'LOCALAPPDATA':t}),patch('bootstrap.urllib.request.urlopen',side_effect=[state,login]) as http,patch('bootstrap.open_interface') as opening,patch('bootstrap.subprocess.run') as spawn,patch('sys.stdout',new_callable=io.StringIO):
                bootstrap.main();opening.assert_called_once_with('http://127.0.0.1:18976/login/fixture');spawn.assert_not_called()
                first=http.call_args_list[0].args[0];self.assertEqual(first.full_url,'http://127.0.0.1:18976/api/state');self.assertEqual(first.get_header('X-wizard-token'),'fixture')
    def test_old_server_is_restarted_before_launching_new_process(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'StationUpdateWizard';p.mkdir();(p/'instance.json').write_text(json.dumps({'url':'http://127.0.0.1:18976/?token=fixture'}))
            state=Mock();state.read.return_value=b'{"version":"0.0.1"}';state.__enter__=Mock(return_value=state);state.__exit__=Mock(return_value=False)
            with patch.dict('bootstrap.os.environ',{'LOCALAPPDATA':t}),patch('bootstrap.urllib.request.urlopen',side_effect=[state]),patch('bootstrap.subprocess.run') as spawn,patch('bootstrap.ensure_environment',return_value=p/'venv/Scripts/python.exe'),patch('lifecycle.restart_existing') as restart,patch('sys.stdout',new_callable=io.StringIO):
                bootstrap.main();restart.assert_called_once();self.assertEqual(spawn.call_count,2)

class EnvironmentRepairTests(unittest.TestCase):
    @unittest.skipUnless(os.name=='nt','Windows venv redirector exit103')
    def test_real_missing_base_python_103_is_repaired_without_touching_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=root/'venv';scripts=folder/'Scripts';scripts.mkdir(parents=True)
            launcher=Path(sys.executable)
            if sys.prefix==sys.base_prefix:
                candidates=[Path(sys.base_prefix)/'Lib/venv/scripts/nt'/name for name in ['venvlauncher.exe','python.exe']]
                launcher=next(path for path in candidates if path.is_file())
            shutil.copy2(launcher,scripts/'python.exe')
            (folder/'pyvenv.cfg').write_text('home = '+str(root/'missing-Python314')+'\nversion = 3.14.10\n',encoding='utf-8')
            (folder/'marker').write_text('old environment');settings=root/'config.json';settings.write_text('fixture-private-settings')
            before=subprocess.run([str(scripts/'python.exe'),'-I','-c','print(42)'],capture_output=True,timeout=10)
            self.assertEqual(before.returncode,103)
            with patch('sys.stdout',new_callable=io.StringIO):python=bootstrap.ensure_environment(root)
            self.assertTrue(bootstrap.environment_probe(python)['ok'])
            self.assertEqual(subprocess.run([str(python),'-m','pip','--version'],capture_output=True,timeout=10).returncode,0)
            report=json.loads((root/'bootstrap-environment.PRIVATE.json').read_text(encoding='utf-8'));self.assertTrue(report['rebuilt']);self.assertEqual(report['checks'][0]['returncode'],103)
            self.assertEqual((Path(report['previous_environment'])/'marker').read_text(),'old environment');self.assertEqual(settings.read_text(),'fixture-private-settings')
    def test_healthy_environment_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);python=root/'venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python');python.parent.mkdir(parents=True);python.write_bytes(b'fixture')
            with patch('bootstrap.environment_probe',return_value={'ok':True,'returncode':0}),patch('bootstrap.venv.EnvBuilder') as builder:
                self.assertEqual(bootstrap.ensure_environment(root),python);builder.assert_not_called()
            self.assertEqual(list(root.glob('venv-broken-*')),[])
    def test_failed_new_environment_stops_before_dependency_installation(self):
        with tempfile.TemporaryDirectory() as tmp,patch('bootstrap.venv.EnvBuilder'),patch('bootstrap.environment_probe',return_value={'ok':False,'returncode':103}),patch('sys.stdout',new_callable=io.StringIO):
            with self.assertRaisesRegex(RuntimeError,'pip'):bootstrap.ensure_environment(Path(tmp))
            self.assertEqual(json.loads((Path(tmp)/'bootstrap-environment.PRIVATE.json').read_text(encoding='utf-8'))['checks'][0]['returncode'],103)
    def test_environment_from_wrong_directory_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            python=Path(tmp)/'venv/Scripts/python.exe';response=Mock(returncode=0,stdout=json.dumps({'version':[3,14,10],'prefix':str(Path(tmp)/'other'),'base_prefix':str(Path(tmp)/'base')}),stderr='')
            with patch('bootstrap.subprocess.run',return_value=response):self.assertFalse(bootstrap.environment_probe(python)['ok'])
class BuildExeTests(unittest.TestCase):
    def test_frozen_helpers_reset_pyinstaller_environment(self):
        ps=(Path(__file__).resolve().parent/'start-root.ps1').read_text(encoding='utf-8')
        self.assertIn("if ($Frozen) { $env:PYINSTALLER_RESET_ENVIRONMENT='1' }",ps)
        self.assertLess(ps.index('PYINSTALLER_RESET_ENVIRONMENT'),ps.index("'--_root-server'"))
        phone=(Path(__file__).resolve().parent/'phone_manager.py').read_text(encoding='utf-8')
        self.assertIn("PYINSTALLER_RESET_ENVIRONMENT':'1'",phone)
    def test_frozen_build_bundles_runtime_ssl_patch_certificate(self):
        import ssl
        spec=importlib.util.spec_from_file_location('build_exe_tool',Path(__file__).resolve().parent/'tools'/'build_exe.py');tool=importlib.util.module_from_spec(spec);spec.loader.exec_module(tool)
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);(folder/'codex-rejected-cas.pem').write_text('fixture',encoding='utf-8')
            with patch.object(ssl,'__file__',str(folder/'ssl.py')):self.assertEqual(tool.ssl_compat_data(),[str(folder/'codex-rejected-cas.pem')+os.pathsep+'.'])
            with patch.object(ssl,'__file__',str(folder/'missing'/'ssl.py')):self.assertEqual(tool.ssl_compat_data(),[])
            with patch.object(ssl,'__file__',None):self.assertEqual(tool.ssl_compat_data(),[])
    def test_frozen_build_includes_package_keys(self):
        spec=importlib.util.spec_from_file_location('build_exe_tool',Path(__file__).resolve().parent/'tools'/'build_exe.py');tool=importlib.util.module_from_spec(spec);spec.loader.exec_module(tool)
        with tempfile.TemporaryDirectory() as tmp:
            def fake_run(cmd,**kwargs):
                data=[cmd[i+1] for i,x in enumerate(cmd) if x=='--add-data'];self.assertTrue(any(item.endswith('keys'+os.pathsep+'keys') for item in data));dist=Path(cmd[cmd.index('--distpath')+1]);dist.mkdir(parents=True,exist_ok=True);(dist/'StationUpdateWizard.exe').write_bytes(b'exe');return Mock(returncode=0)
            with patch.object(tool.subprocess,'run',side_effect=fake_run),patch.object(tool,'ssl_compat_data',return_value=[]):
                output,digest=tool.build(Path(tmp)/'out.exe')
            self.assertEqual(output.read_bytes(),b'exe');self.assertEqual(digest,hashlib.sha256(b'exe').hexdigest())

if __name__=='__main__':unittest.main()
