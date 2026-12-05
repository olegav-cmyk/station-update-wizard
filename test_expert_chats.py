import json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import expert_chats,core

class ExpertChatSettingsTests(unittest.TestCase):
 def test_all_four_settings_and_unused_title_removed(self):
  for mode in ['new','station','account','named']:
   value=expert_chats.settings(mode,'  Мой чат  ');self.assertEqual(value['mode'],mode);self.assertEqual(value.get('title'),'Мой чат' if mode=='named' else None)
 def test_unknown_or_missing_name_rejected_before_device(self):
  for mode,title in [('bad',''),('named',''),('named','x'*513),('station',None)]:
   with self.assertRaises(core.WizardError):expert_chats.settings(mode,title)
 def scenario(self,t):
  root=Path(t);package=root/'package';package.mkdir();(package/'manifest.json').write_text(json.dumps({'expert_chat_revision':1,'binary_sha256':'known'}));app=SimpleNamespace(private=root,coordinator=SimpleNamespace(profiles={'host':{}}));d=Mock();d.run.side_effect=lambda cmd:b'0' if 'fw_printenv' in cmd else b'known binary' if cmd.endswith('/app/bin/quasar-bridge') else b'';d.read.return_value=b'blocked';return app,package,d
 def test_save_is_atomic_and_does_not_restart_or_touch_auth(self):
  with tempfile.TemporaryDirectory() as t:
   app,p,d=self.scenario(t)
   def run(cmd):
    if 'fw_printenv' in cmd:return b'0'
    if cmd.startswith('sha256sum /data/opt/quasar-bridge/app/bin'):return b'known binary'
    if cmd.startswith('sha256sum /data/opt/alice-expert/chats-settings.json'):return (core.sha(next((Path(t)/'application-backups').glob('*/expert-chats.new.PRIVATE.json')))+' settings').encode()
    return b''
   d.run.side_effect=run
   with patch.object(expert_chats,'package_for',return_value=p),patch.object(expert_chats,'Device') as factory:
    factory.return_value.__enter__.return_value=d;self.assertEqual(expert_chats.configure(app,'host','named','Мой чат'),{'mode':'named','title':'Мой чат'})
   commands=[x.args[0] for x in d.run.call_args_list];self.assertTrue(any('chmod 600' in x and 'mv ' in x for x in commands));self.assertFalse(any('control.sh' in x or 'auth.json' in x for x in commands))
 def test_old_bundle_requires_update(self):
  with tempfile.TemporaryDirectory() as t:
   app,p,d=self.scenario(t);(p/'manifest.json').write_text('{}')
   with patch.object(expert_chats,'package_for',return_value=p),patch.object(expert_chats,'Device') as device:
    with self.assertRaisesRegex(core.WizardError,'Сначала обновите'):expert_chats.configure(app,'host','station')
    device.assert_not_called()
 def test_ota_or_wrong_binary_prevents_save(self):
  for ota in [True,False]:
   with tempfile.TemporaryDirectory() as t:
    app,p,d=self.scenario(t);d.read.return_value=b'--updatesd' if ota else b'blocked';d.run.side_effect=lambda cmd:b'0' if 'fw_printenv' in cmd else b'other binary'
    with patch.object(expert_chats,'package_for',return_value=p),patch.object(expert_chats,'Device') as device:
     device.return_value.__enter__.return_value=d
     with self.assertRaises(core.WizardError):expert_chats.configure(app,'host','station')
    d.put.assert_not_called()

if __name__=='__main__':unittest.main()
