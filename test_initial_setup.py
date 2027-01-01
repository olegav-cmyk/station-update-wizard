import json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from core import WizardError
from initial_setup import InitialSetup,CATALOG

HOST='192.168.1.20';PC='192.168.1.10';ID='FIXTURE123';TARGET=CATALOG['models']['yandexmini_2']['version']

class InitialSetupTests(unittest.TestCase):
    def test_xiaomi_restarts_a_reused_http_helper_without_dhcp(self):
        self.app.settings['router']['type']='xiaomi-stock';self.session['phase']='running';self.live.update(listening=True,dhcp_ready=False)
        self.root.restart_observation.side_effect=lambda h:self.live.update(dhcp_ready=True)
        self.flow.prepare(HOST);self.root.restart_observation.assert_called_once_with(HOST);self.router.apply.assert_called_once_with(HOST)
    def test_xiaomi_helper_without_dhcp_is_not_prepared_or_installable(self):
        self.app.settings['router']['type']='xiaomi-stock';self.enabled();self.live['dhcp_ready']=False
        status=self.flow.public()[HOST];self.assertFalse(status['prepared']);self.assertFalse(status['can_install']);self.assertIn('DHCP',status['install_reason'])
    def test_xiaomi_ready_dhcp_helper_is_reused(self):
        self.app.settings['router']['type']='xiaomi-stock';self.session['phase']='running';self.live.update(listening=True,dhcp_ready=True)
        self.router.sessions[HOST]={'status':'configured'}
        self.flow.prepare(HOST);self.root.restart_observation.assert_not_called();self.root.start.assert_not_called();self.router.apply.assert_not_called()
    def test_ics_consent_is_forwarded_only_on_explicit_request(self):
        self.root.start.side_effect=lambda h,**kw:(self.session.update(phase='running'),self.live.update(listening=True))
        self.flow.prepare(HOST,stop_ics=True);self.root.start.assert_called_once_with(HOST,stop_ics=True)
        self.root.approve.assert_not_called()
    def test_invalid_ics_consent_never_starts_or_changes_dns(self):
        with self.assertRaises(WizardError):self.flow.prepare(HOST,stop_ics='true')
        self.root.start.assert_not_called();self.router.apply.assert_not_called()
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);private=Path(self.tmp.name)
        adb=private/'adb.exe';adb.write_bytes(b'fixture')
        self.root=Mock();self.session={'host':HOST,'device_id':ID,'platform':'yandexmini_2','version':TARGET,'lan_ip':PC,'phase':'stopped'}
        self.root.sessions={HOST:self.session};self.live={'phase':'stopped','listening':False,'helper_current':True,'factory':'factory'}
        self.root.public.side_effect=lambda:{HOST:dict(self.live)}
        self.root.start.side_effect=lambda h:(self.session.update(phase='running'),self.live.update(phase='running',listening=True,factory=''))
        self.router=Mock();self.router.sessions={}
        self.app=SimpleNamespace(private=private,rooting=self.root,router_dns=self.router,networks=[{'address':PC,'cidr':'192.168.1.0/24','physical':True}],settings={'adb':str(adb),'router':{'address':'192.168.1.1'}},coordinator=SimpleNamespace(profiles={HOST:{'host':HOST,'model_id':'YNDX-00021','device_id':ID}},devices={}),install_tools=Mock(),event=Mock(),refresh=Mock())
        self.flow=InitialSetup(self.app)
    def enabled(self):self.live.update(phase='running',listening=True,factory='factory',factory_supported=True)
    def test_nonroot_platform_only_detection_can_prepare_without_guessing_clock_variant(self):
        self.app.coordinator.profiles[HOST]['model_id']=''
        self.app.coordinator.devices[HOST]={'platform':'yandexmini_2','root':None,'ssh_connected':False}
        state=self.flow.public()[HOST]
        self.assertTrue(state['supported']);self.assertTrue(state['can_prepare']);self.assertEqual(state['target'],TARGET)
        self.assertEqual(self.app.coordinator.profiles[HOST]['model_id'],'')
    def test_unknown_explicit_model_does_not_fall_back_to_stable_platform(self):
        self.app.coordinator.profiles[HOST]['model_id']='UNKNOWN'
        self.app.coordinator.devices[HOST]={'platform':'yandexmini_2'}
        self.assertFalse(self.flow.public()[HOST]['can_prepare'])
    def test_factory_install_does_not_require_root_or_ssh_first(self):
        self.enabled();s=self.flow.public()[HOST];self.assertTrue(s['can_install']);self.assertEqual(s['target'],TARGET);self.assertFalse(s['done'])
    def test_stopped_server_with_old_factory_gives_actionable_reason(self):
        s=self.flow.public()[HOST];self.assertFalse(s['can_install']);self.assertIn('шаге 1',s['install_reason']);self.assertTrue(s['can_prepare'])
    def test_prepare_reuses_verified_package_and_never_approves_write(self):
        self.flow.prepare(HOST)
        self.root.prepare.assert_not_called();self.root.start.assert_called_once_with(HOST);self.router.check.assert_called_once_with(HOST);self.router.apply.assert_called_once_with(HOST)
        self.root.approve.assert_not_called();self.root.finish.assert_not_called();self.assertEqual(self.flow.plans[HOST]['phase'],'prepared')
    def test_manual_dns_requires_no_router_credentials_and_does_not_change_router(self):
        self.app.settings['router']={};self.flow.prepare(HOST,manual_dns=True);self.router.check.assert_not_called();self.router.apply.assert_not_called();self.assertIn(PC,self.flow.plans[HOST]['message'])
    def test_prepare_refuses_to_interrupt_approved_installation(self):
        self.enabled();self.live['approved_factory']='factory'
        with self.assertRaisesRegex(WizardError,'уже разрешена'):self.flow.prepare(HOST)
        self.root.start.assert_not_called();self.router.apply.assert_not_called()
    def test_wrong_computer_address_is_rejected_before_network_changes(self):
        with self.assertRaisesRegex(WizardError,'LAN-адрес'):self.flow.prepare(HOST,'192.168.1.99')
        self.root.start.assert_not_called();self.router.apply.assert_not_called()
    def test_unsupported_model_has_explanation_and_cannot_install(self):
        self.app.coordinator.profiles[HOST]['model_id']='UNKNOWN';self.enabled();s=self.flow.public()[HOST];self.assertFalse(s['supported']);self.assertFalse(s['can_install']);self.assertTrue(s['install_reason'])
    def test_explicit_install_passes_exact_confirmation_before_waiting(self):
        self.enabled()
        with patch.object(self.flow,'wait_and_finish') as wait:self.flow.install(HOST,'factory',TARGET,True)
        self.root.approve.assert_called_once_with(HOST,'factory',TARGET,True,False);wait.assert_called_once_with(HOST)
    def test_rejected_confirmation_never_starts_wait_or_finish(self):
        self.enabled();self.root.approve.side_effect=WizardError('Подтвердите установку')
        with patch.object(self.flow,'wait_and_finish') as wait,self.assertRaises(WizardError):self.flow.install(HOST,'factory','wrong',False)
        wait.assert_not_called();self.root.finish.assert_not_called()
    def test_resume_never_authorizes_another_write(self):
        self.enabled();self.live['approved_factory']='factory'
        with patch.object(self.flow,'wait_and_finish') as wait:self.flow.resume(HOST)
        wait.assert_called_once_with(HOST);self.root.approve.assert_not_called()
    def test_wait_finishes_only_after_stream_ends_and_exact_image_is_ready(self):
        self.enabled();self.live['adb_available']=True
        self.root.public.side_effect=[{HOST:{**self.live,'streaming':True}},{HOST:{**self.live,'streaming':False}}]
        with patch.object(self.flow,'ready',return_value=True) as ready,patch('initial_setup.time.sleep'):self.flow.wait_and_finish(HOST)
        ready.assert_called_once_with(HOST);self.root.finish.assert_called_once_with(HOST);self.app.refresh.assert_called_once_with([HOST]);self.assertEqual(self.flow.plans[HOST]['phase'],'complete')
    def test_timeout_preserves_state_and_does_not_stop_server_or_reflash(self):
        with patch('initial_setup.time.monotonic',side_effect=[0,721]),self.assertRaisesRegex(WizardError,'Продолжить установку'):self.flow.wait_and_finish(HOST)
        self.root.stop.assert_not_called();self.root.approve.assert_not_called();self.root.finish.assert_not_called();self.assertEqual(self.flow.plans[HOST]['phase'],'interrupted')
    def test_ready_rejects_other_firmware_and_other_device(self):
        for version,identity in [('other',ID),(TARGET,'OTHER')]:
            with patch('initial_setup.ADB') as adb:
                adb.return_value.shell.side_effect=[version.encode(),('androidboot.deviceid='+identity).encode()]
                self.assertFalse(self.flow.ready(HOST))
        self.root.finish.assert_not_called()
    def test_restart_only_reports_interrupted_flow_without_device_operations(self):
        self.flow.path.write_text(json.dumps({HOST:{'phase':'installing'}}))
        loaded=InitialSetup(self.app);self.assertEqual(loaded.plans[HOST]['phase'],'interrupted');self.root.approve.assert_not_called();self.root.finish.assert_not_called()

    def test_manual_dns_completion_keeps_explicit_return_instruction(self):
        self.enabled();self.live['adb_available']=True;self.flow.plans[HOST]={'manual_dns':True}
        with patch.object(self.flow,'ready',return_value=True):self.flow.wait_and_finish(HOST)
        self.assertIn('ручную настройку DNS',self.flow.plans[HOST]['message']);self.assertNotIn('DNS возвращён',self.flow.plans[HOST]['message'])
    def test_boot_recovery_must_finish_before_ssh_installation(self):
        with patch('initial_setup.ADB') as adb:
            adb.return_value.shell.side_effect=[TARGET.encode(),('androidboot.deviceid='+ID).encode(),b'1']
            self.assertFalse(self.flow.ready(HOST))
        self.root.finish.assert_not_called()

    def test_fresh_factory_request_overrides_old_cached_root_after_reset(self):
        self.enabled();self.live['version']=TARGET;self.app.coordinator.devices[HOST]={'root':True,'ssh_connected':True}
        state=self.flow.public()[HOST];self.assertFalse(state['done']);self.assertTrue(state['can_install'])

if __name__=='__main__':unittest.main()
