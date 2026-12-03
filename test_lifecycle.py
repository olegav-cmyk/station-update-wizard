import base64,json,os,subprocess,sys,unittest,http.server,threading,urllib.request,urllib.error
from pathlib import Path
from unittest.mock import Mock,patch
import lifecycle

class RestartTests(unittest.TestCase):
    def test_authenticated_http_shutdown_and_busy_guard(self):
        from server import handler
        for busy in [True,False]:
            app=Mock();app.token='fixture-token';app.mutex=threading.RLock();app.state.return_value={'busy':busy}
            server=http.server.ThreadingHTTPServer(('127.0.0.1',0),handler(app));thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                request=urllib.request.Request('http://127.0.0.1:'+str(server.server_port)+'/api/action',b'{"action":"restart-server"}',{'X-Wizard-Token':app.token,'Content-Type':'application/json'})
                if busy:
                    with self.assertRaises(urllib.error.HTTPError) as error:urllib.request.urlopen(request,timeout=3)
                    self.assertEqual(error.exception.code,400);self.assertTrue(thread.is_alive())
                else:
                    with urllib.request.urlopen(request,timeout=3) as response:self.assertEqual(response.status,202)
                    thread.join(3);self.assertFalse(thread.is_alive());self.assertTrue(app.stopping)
                app.start.assert_not_called()
            finally:server.shutdown();server.server_close()
    def test_only_idle_without_live_setup_can_restart(self):
        lifecycle.idle({'busy':False,'operation':'','root_sessions':{'station':{'phase':'prepared'}}})
        for state in [{},{'busy':True},{'busy':False,'operation':'install'},{'busy':False,'root_sessions':{'station':{'phase':'running'}}},{'busy':False,'provider_sessions':{'station':{'status':'waiting_login'}}},{'busy':False,'wifi_sessions':{'station':{'status':'sending'}}},{'busy':False,'wifi_account':{'status':'waiting_login'}},{'busy':False,'wifi_sessions':{'station':{'status':'verifying_account'}}}]:
            with self.subTest(state=state),self.assertRaises(lifecycle.RestartError):lifecycle.idle(state)
    def test_unknown_remote_endpoint_rejected(self):
        for url in ['https://127.0.0.1:18976/?token=fixture','http://192.168.1.20:18976/?token=fixture','http://user@127.0.0.1:18976/?token=fixture','http://127.0.0.1:18976/?token=a&token=b']:
            with self.assertRaises(lifecycle.RestartError):lifecycle.endpoint({'url':url})
    def response(self,state):
        r=Mock();r.read.return_value=json.dumps(state).encode();r.status=202;r.__enter__=Mock(return_value=r);r.__exit__=Mock(return_value=False);return r
    def instance(self):return {'pid':123456,'url':'http://127.0.0.1:18976/?token=fixture-local-token'}
    def test_cooperative_stop_does_not_kill_any_process(self):
        response=self.response({'busy':False,'graceful_shutdown':True})
        with patch.object(lifecycle.urllib.request,'urlopen',return_value=response) as http,patch.object(lifecycle.subprocess,'run') as process,patch.object(lifecycle.socket,'create_connection',side_effect=OSError):
            lifecycle.restart_existing(self.instance(),Path.cwd());process.assert_not_called();self.assertEqual(http.call_count,2)
            request=http.call_args.args[0];self.assertEqual(json.loads(request.data),{'action':'restart-server'});self.assertNotIn('token=',request.full_url)
    def test_busy_server_is_never_terminated(self):
        with patch.object(lifecycle.urllib.request,'urlopen',return_value=self.response({'busy':True})),patch.object(lifecycle.subprocess,'run') as process:
            with self.assertRaises(lifecycle.RestartError):lifecycle.restart_existing(self.instance(),Path.cwd())
            process.assert_not_called()
    @unittest.skipUnless(os.name=='nt','Windows legacy migration')
    def test_legacy_stop_validates_pid_port_and_command(self):
        with patch.object(lifecycle.urllib.request,'urlopen',return_value=self.response({'busy':False})),patch.object(lifecycle.subprocess,'run',return_value=Mock(returncode=0)) as process,patch.object(lifecycle.socket,'create_connection',side_effect=OSError):
            lifecycle.restart_existing(self.instance(),Path.cwd());script=base64.b64decode(process.call_args.args[0][-1]).decode('utf-16le')
            self.assertIn('Stop-Process -Id 123456',script);self.assertIn('OwningProcess -ne 123456',script);self.assertIn('Get-CimInstance',script);self.assertNotIn('Stop-Process -Name',script)
    @unittest.skipUnless(os.name=='nt','Windows bootstrap')
    def test_powershell_installer_safety_paths(self):
        result=subprocess.run(['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',str(Path(__file__).with_name('test_startup.ps1'))],capture_output=True,timeout=45)
        self.assertEqual(result.returncode,0,(result.stdout+result.stderr).decode(errors='replace'))

if __name__=='__main__':unittest.main()
