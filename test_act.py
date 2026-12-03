import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import applications,core,removal

class ActConfigurationTests(unittest.TestCase):
    def test_mode_switch_preserves_chat_and_custom_configuration(self):
        before={'llm_model':'fixture-model','llm_api':'chatgpt','routing':{'default_route':'yandex','rules':[{'name':'ask_expert','custom':42},{'name':'ask_chat'},{'name':'custom'}]},'other':{'keep':True}}
        original=copy.deepcopy(before);env='GOMEMLIMIT=64MiB\nQUASAR_EXPERT_SESSION=/data/opt/alice-expert/session.json\nOTHER=keep\nQUASAR_EXPERT_MODE=expert\n'
        cfg,changed=applications.configure_expert_mode(before,env,'act');self.assertEqual(before,original);self.assertEqual(cfg['llm_model'],'fixture-model');self.assertEqual(cfg['other'],before['other']);self.assertEqual(cfg['routing']['rules'][1:],before['routing']['rules']);self.assertEqual(changed.count('QUASAR_EXPERT_MODE='),1);self.assertIn('QUASAR_EXPERT_MODE=act',changed);self.assertIn('OTHER=keep',changed);self.assertIn('QUASAR_EXPERT_SESSION=',changed)
        back,changed=applications.configure_expert_mode(cfg,changed,'expert');self.assertEqual(len([r for r in back['routing']['rules'] if r.get('name')=='ask_agent']),1);self.assertIn('QUASAR_EXPERT_MODE=expert',changed)
    def test_mode_validation_before_device_access(self):
        with patch.object(applications,'Device',side_effect=AssertionError('must not connect')):
            with self.assertRaises(core.WizardError):applications.install_act_support(Mock(),'192.168.1.20','act;reboot')
    def test_unverified_bundle_never_reaches_device(self):
        with tempfile.TemporaryDirectory() as t,patch.object(applications,'EXPERT',Path(t)),patch.object(applications,'Device',side_effect=AssertionError('must not connect')):
            app=Mock();app.coordinator.profiles={'192.168.1.20':{}};app.coordinator.jobs={}
            core.save(Path(t)/'manifest.json',{'act_support_revision':0})
            with self.assertRaises(core.WizardError):applications.install_act_support(app,'192.168.1.20','act')
    def test_expert_uninstall_removes_agent_route_and_mode_without_touching_chat(self):
        cfg={'routing':{'rules':[{'name':'ask_agent'},{'name':'ask_expert'},{'name':'ask_chat'}]}}
        cfg,env=removal.without_app(cfg,'QUASAR_EXPERT_MODE=act\nQUASAR_EXPERT_SESSION=path\nOTHER=keep\n','expert')
        self.assertEqual(cfg['routing']['rules'],[{'name':'ask_chat'}]);self.assertNotIn('QUASAR_EXPERT_',env);self.assertIn('OTHER=keep',env)
    def test_expert_update_preserves_current_mode(self):
        app=Mock();app.coordinator.profiles={'192.168.1.20':{}}
        with patch.object(applications,'Device') as device,patch.object(applications,'install_act_support') as upgrade:
            device.return_value.__enter__.return_value.read.return_value=b'OTHER=keep\nQUASAR_EXPERT_MODE=act\n'
            self.assertEqual(applications.update_expert(app,'192.168.1.20'),'act');upgrade.assert_called_once_with(app,'192.168.1.20','act')

if __name__=='__main__':unittest.main()
