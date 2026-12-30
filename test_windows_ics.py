"""ICS consent, recovery and actual PowerShell helpers with mocked Windows services."""
import base64,json,os,subprocess,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from core import WizardError
from root_diagnostics import record_failure
from windows_ics import port_conflicts,lease_status,launcher_failure
from rooting import RootManager,CATALOG
from lifecycle import shutdown_status

class IcsTests(unittest.TestCase):
    def test_conflict_identifies_ics_without_any_service_change(self):
        rows=[{'protocol':'UDP','port':53,'pid':2708,'process':'svchost','ics':True}]
        with patch('windows_ics.subprocess.run',return_value=SimpleNamespace(returncode=0,stdout=json.dumps(rows))) as run:
            self.assertEqual(port_conflicts(),rows)
            command=run.call_args.args[0][-1];self.assertNotIn('Stop-Service',command);self.assertNotIn('Start-Service',command)
    def test_unavailable_diagnostics_does_not_guess_ics(self):
        with patch('windows_ics.subprocess.run',side_effect=OSError):self.assertEqual(port_conflicts(),[])
    def test_only_confirmed_ics_owner_offers_service_stop(self):
        for flag in [False,True]:
            with self.subTest(ics=flag),tempfile.TemporaryDirectory() as tmp:
                error=OSError('fixture');error.winerror=10048
                with patch('root_diagnostics.port_conflicts',return_value=[{'protocol':'UDP','port':53,'ics':flag}]):
                    r=record_failure(Path(tmp)/'session.json',error,{'startup_port':53,'startup_protocol':'UDP'})
                self.assertEqual(r['ics_conflict'],flag)
                self.assertEqual('SharedAccess' in r['message'],flag)
    def test_lease_survives_restart_and_blocks_shutdown_until_restored(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'ics-lease.json'
            for phase in ['pending','stopped','restore_failed','restored']:
                p.write_text('\ufeff'+json.dumps({'phase':phase,'owner_pid':42}),encoding='utf-8')
                status=lease_status(tmp);self.assertEqual(status['restore_required'],phase!='restored')
                self.assertEqual(shutdown_status({'busy':False,'root_sessions':{'host':{'phase':'stopped','ics':status}}})['allowed'],phase=='restored')
    def test_corrupt_lease_is_not_authority_to_start_services(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp)/'ics-lease.json').write_text('partial');self.assertEqual(lease_status(tmp),{})
    def test_restart_hides_stale_ics_conflict_until_fresh_observation(self):
        from rooting import RootManager
        with tempfile.TemporaryDirectory() as tmp:
            private=Path(tmp);folder=private/'root'/'session';folder.mkdir(parents=True);host='192.168.1.20'
            (folder/'session.json').write_text(json.dumps({'host':host,'directory':str(folder),'phase':'prepared','platform':'yandexmini_2','version':CATALOG['models']['yandexmini_2']['version'],'lan_ip':'192.168.1.5'}),encoding='utf-8')
            observed=folder/'observed.json';payload={'pid':999999,'listening':False,'error_type':'OSError','ics_conflict':True,'port_conflicts':[{'protocol':'UDP','port':53,'ics':True}]}
            observed.write_text(json.dumps(payload),encoding='utf-8')
            with patch('rooting.assess',return_value={'process_dead':False}),patch('rooting.reachable',return_value=False):
                manager=RootManager(SimpleNamespace(private=private))
                stale=manager.public()[host];self.assertNotIn('ics_conflict',stale);self.assertNotIn('port_conflicts',stale)
                observed.write_text(json.dumps(payload),encoding='utf-8');stamp=observed.stat().st_mtime_ns+1_000_000_000;os.utime(observed,ns=(stamp,stamp))
                fresh=manager.public()[host];self.assertTrue(fresh['ics_conflict']);self.assertEqual(fresh['port_conflicts'],payload['port_conflicts'])
    def test_service_refusal_exposes_numeric_code_but_no_private_exception(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp)/'launcher-error.json').write_text('\ufeff'+json.dumps({'stage':'ics-stop','error_code':5,'exception':'PRIVATE_FIXTURE'}),encoding='utf-8')
            message=launcher_failure(tmp);self.assertIn('Код Windows: 5',message);self.assertIn('Подготовка остановлена',message);self.assertNotIn('PRIVATE_FIXTURE',message)
    def make_root(self,tmp):
        root=object.__new__(RootManager);model=CATALOG['models']['yandexmini_2']
        root.sessions={'host':{'phase':'prepared','directory':tmp,'kit':str(Path(tmp)/'kit'),'platform':'yandexmini_2','version':model['version']}}
        root.public=lambda:{}
        return root,model
    @unittest.skipUnless(os.name=='nt','Windows launcher')
    def test_only_explicit_boolean_consent_reaches_elevated_launcher(self):
        for consent in [False,True]:
            with self.subTest(consent=consent),tempfile.TemporaryDirectory() as tmp:
                root,model=self.make_root(tmp)
                def launched(*args,**kwargs):
                    (Path(tmp)/'observed.json').write_text('{"listening":true}');return SimpleNamespace(returncode=0)
                with patch('rooting.sha',return_value=model['sha256']),patch('rooting.subprocess.run',side_effect=launched) as run,patch.object(root,'wait_ready'):
                    root.start('host',stop_ics=consent)
                self.assertEqual('-StopICS' in run.call_args.args[0],consent)
    def test_string_consent_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root,_=self.make_root(tmp)
            with self.assertRaises(WizardError):root.start('host',stop_ics='false')
    def test_manual_restore_refuses_live_wrapper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root,_=self.make_root(tmp)
            (Path(tmp)/'ics-lease.json').write_text('{"phase":"stopped","owner_pid":42}')
            with patch('rooting.process_alive',return_value=True),patch('rooting.subprocess.run') as run:
                with self.assertRaisesRegex(WizardError,'Дождитесь'):root.restore_ics('host')
                run.assert_not_called()
    def test_manual_restore_refuses_live_root_even_if_wrapper_died(self):
        with tempfile.TemporaryDirectory() as tmp:
            root,_=self.make_root(tmp);root.public=lambda:{'host':{'pid':123}}
            (Path(tmp)/'ics-lease.json').write_text('{"phase":"stopped","owner_pid":42}')
            with patch('rooting.process_alive',side_effect=[False,True]),patch('rooting.subprocess.run') as run:
                with self.assertRaisesRegex(WizardError,'остановка процесса'):root.restore_ics('host')
                run.assert_not_called()
    @unittest.skipUnless(os.name=='nt','Windows launcher')
    def test_manual_recovery_only_starts_service_after_both_processes_died(self):
        with tempfile.TemporaryDirectory() as tmp:
            root,_=self.make_root(tmp);p=Path(tmp)/'ics-lease.json';p.write_text('{"phase":"restore_failed","owner_pid":42}')
            def recover(*args,**kwargs):
                p.write_text('{"phase":"restored"}');return SimpleNamespace(returncode=0)
            with patch('rooting.process_alive',return_value=False),patch('rooting.subprocess.run',side_effect=recover) as run:
                root.restore_ics('host')
            self.assertIn('-RestoreICS',run.call_args.args[0]);self.assertNotIn('-StopICS',run.call_args.args[0])
    @unittest.skipUnless(os.name=='nt','Windows launcher')
    def test_start_cannot_overwrite_unrestored_lease(self):
        with tempfile.TemporaryDirectory() as tmp:
            root,_=self.make_root(tmp);(Path(tmp)/'ics-lease.json').write_text('{"phase":"stopped","owner_pid":42}')
            with patch('rooting.subprocess.run') as run:
                with self.assertRaisesRegex(WizardError,'восстановите ICS'):root.start('host',stop_ics=True)
                run.assert_not_called()

@unittest.skipUnless(os.name=='nt','PowerShell service mocks')
class PowerShellIcsTests(unittest.TestCase):
    def scenario(self,mode):
        with tempfile.TemporaryDirectory() as tmp:
            # Functions shadow cmdlets: these tests never call real service/network APIs.
            path=str(Path(__file__).parent/'root-ics.ps1').replace("'","''")
            folder=tmp.replace("'","''")
            script="""[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
$ErrorActionPreference='Stop'
$global:svcState='Running';$global:owner=4111;$global:stops=0;$global:starts=0
function Get-CimInstance { if($global:mode -eq 'no-service'){ return $null }; [pscustomobject]@{State=$global:svcState;ProcessId=4111} }
function Get-NetUDPEndpoint { [pscustomobject]@{OwningProcess=$global:owner} }
function Get-Service {
 $s=[pscustomobject]@{Status=$global:svcState}
 $s | Add-Member ScriptMethod WaitForStatus {param($state,$timeout) if($global:svcState -ne $state){throw 'Wrong mock service state'}}
 return $s
}
function Stop-Service { $global:stops++;if($global:mode -eq 'stop-refused'){throw 'Stop refused'};$global:svcState='Stopped';if($global:mode -eq 'stop-fails'){throw 'Stop mock failure'} }
function Start-Service { $global:starts++;if($global:mode -eq 'restore-fails'){throw 'Start mock failure'};$global:svcState='Running' }
"""
            script+=f"\n. '{path}'\n$script:icsLeasePath='{folder}/ics-lease.json'\n$global:mode='{mode}'\n"
            script+="""if($global:mode -eq 'other-owner'){$global:owner=9999}
if($global:mode -eq 'initially-stopped'){$global:svcState='Stopped'}
if($global:mode -eq 'foreign-lease'){'{"phase":"stopped","originally_running":true,"owner_pid":123}' | Set-Content -LiteralPath $script:icsLeasePath}
$failed=$false
try {Suspend-IcsLease;if($global:mode -eq 'root-fails'){throw 'Root mock failure'}} catch {$failed=$true} finally {
 if($script:icsOwnsLease){try {Restore-IcsLease} catch {$failed=$true}}
}
$lease=if(Test-Path -LiteralPath $script:icsLeasePath){Get-Content -LiteralPath $script:icsLeasePath -Raw | ConvertFrom-Json}else{$null}
[pscustomobject]@{state=$global:svcState;stops=$global:stops;starts=$global:starts;failed=$failed;phase=$lease.phase} | ConvertTo-Json -Compress
"""
            encoded=base64.b64encode(script.encode('utf-16le')).decode()
            r=subprocess.run(['powershell','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-EncodedCommand',encoded],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(r.returncode,0,r.stderr);return json.loads(r.stdout)
    def test_stop_then_restore_when_server_exits(self):
        r=self.scenario('normal');self.assertEqual((r['state'],r['stops'],r['starts'],r['phase']),('Running',1,1,'restored'))
    def test_root_start_failure_still_restores_service(self):
        r=self.scenario('root-fails');self.assertTrue(r['failed']);self.assertEqual((r['state'],r['phase']),('Running','restored'))
    def test_partially_failed_stop_restores_original_state(self):
        r=self.scenario('stop-fails');self.assertEqual((r['state'],r['phase']),('Running','restored'))
    def test_refused_stop_does_not_restart_running_service(self):
        r=self.scenario('stop-refused');self.assertTrue(r['failed']);self.assertEqual((r['state'],r['starts'],r['phase']),('Running',0,'restored'))
    def test_start_failure_retains_recovery_marker(self):
        r=self.scenario('restore-fails');self.assertEqual((r['state'],r['phase']),('Stopped','restore_failed'))
    def test_unknown_owner_is_never_stopped(self):
        r=self.scenario('other-owner');self.assertEqual((r['stops'],r['starts']),(0,0));self.assertFalse(r['failed']);self.assertIsNone(r['phase'])
    def test_missing_ics_service_is_not_an_error(self):
        r=self.scenario('no-service');self.assertEqual((r['stops'],r['starts']),(0,0));self.assertFalse(r['failed']);self.assertIsNone(r['phase'])
    def test_previously_stopped_service_is_never_started(self):
        r=self.scenario('initially-stopped');self.assertEqual((r['state'],r['stops'],r['starts']),('Stopped',0,0));self.assertFalse(r['failed'])
    def test_foreign_lease_is_not_restored_by_failed_stop(self):
        r=self.scenario('foreign-lease');self.assertEqual((r['stops'],r['starts'],r['phase']),(0,0,'stopped'))
    def test_privileged_launcher_stops_only_our_own_stale_root_servers(self):
        with tempfile.TemporaryDirectory() as tmp:
            private=Path(tmp)/'StationUpdateWizard';folder=private/'root'/'session1';folder.mkdir(parents=True)
            rows=[{'ProcessId':111,'CommandLine':'"C:\\Python\\python.exe" -u "'+str(private/'root_server.py')+'" --session "'+str(folder/'session.json')+'"'},
                {'ProcessId':222,'CommandLine':'"C:\\Python\\python.exe" -u "'+str(private/'server.py')+'"'},
                {'ProcessId':333,'CommandLine':'"C:\\Python\\python.exe" -u "'+str(Path(tmp)/'other'/'root'/'x'/'session.json')+'" root_server.py'},
                {'ProcessId':444,'CommandLine':'"C:\\Program\\StationUpdateWizard.exe" -u --_root-server --session "'+str(folder/'other.json')+'"'},
                {'ProcessId':555,'CommandLine':None},
                {'ProcessId':666,'CommandLine':'"C:\\Python\\python.exe" --_phone-root --session "'+str(folder/'session.json')+'"'}]
            jsonfile=Path(tmp)/'processes.json';jsonfile.write_text(json.dumps(rows),encoding='utf-8')
            base=str(Path(__file__).parent/'root-ics.ps1').replace("'","''");listing=str(jsonfile).replace("'","''");target=str(folder).replace("'","''")
            script=f"""[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
$ErrorActionPreference='Stop'
$script:stopped=@()
function Get-CimInstance {{ foreach ($item in (Get-Content -LiteralPath '{listing}' -Raw | ConvertFrom-Json)) {{ $item }} }}
function Stop-Process {{ param($Id,[switch]$Force) $script:stopped+=[int]$Id }}
. '{base}'
$count=Stop-StaleRootServers '{target}'
[pscustomobject]@{{count=$count;stopped=@($script:stopped)}} | ConvertTo-Json -Compress
"""
            encoded=base64.b64encode(script.encode('utf-16le')).decode()
            r=subprocess.run(['powershell','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-EncodedCommand',encoded],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(r.returncode,0,r.stderr);result=json.loads(r.stdout)
            self.assertEqual(result['count'],2);self.assertEqual(sorted(result['stopped']),[111,444])

if __name__=='__main__':unittest.main()
