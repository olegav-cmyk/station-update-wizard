import copy,gzip,hashlib,json,os,struct,tarfile,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock,patch
from core import WizardError,Coordinator,MODELS as STABLE
from model_adapters import MODELS,detect,summarize,root_mount,marker_paths,application_identity,catalog
from experimental import ExperimentalModels,ota_disabled
from retail_ca import append_aaa,certificates,system_mtd,AAA_PATH
from root_server import request_policy

ID='FIXTURE123';HOST='192.168.1.20'
def raw(adapter='cucumber'):
 return dict(compatible=MODELS[adapter]['dt'][0]+'\x00amlogic,a5\x00',android='',uid='0',firmware='0.377.1.17.4889504775.20261125.307',cmdline='androidboot.deviceid='+ID,architecture='aarch64',mounts='/dev/system / ext4 ro,relatime 0 0',rcs=True,adb_options='/data/quasar/activate_adb_quasmodrom\n/data/quasar/activate_network_adb',boot_to_recovery='0',boot_id='aaaabbbb-cccc-dddd-eeee-0123456789ab')

class ModelTests(unittest.TestCase):
 def test_existing_firmware_models_are_unchanged(self):self.assertEqual(set(STABLE),{'yandexmini_2','yandexmidi'})
 def test_each_descriptor_has_a_pinned_primary_source_and_no_hardware_claim(self):
  for m in catalog():self.assertIn('/4ada1524e4d730b30e05b3c63179e17f914a6e26/',m['source']);self.assertFalse(m['hardware_tested'])
 def test_cucumber_is_not_station_2(self):self.assertEqual(detect('yandex,cucumber\x00amlogic,a5'),'cucumber');self.assertEqual(detect('yandex,station-midi'),'')
 def test_exact_dt_tokens_prevent_misclassification(self):self.assertEqual(detect('yandex,station-mini2'),'');self.assertEqual(detect('yandex,station-mini'),'yandexmini');self.assertEqual(detect('yandex,station-micro-other'),'')
 def test_street_model_property_is_an_exact_fallback(self):
  self.assertEqual(detect('amlogic,a1',device_model='Yandex Station Mango DVT'),'mango');self.assertEqual(detect('amlogic,a1',device_model='Mango'),'')
 def test_mini1_generic_dt_needs_all_secondary_signals(self):
  r=raw('yandexmini');r.update(compatible='amlogic,axg',device_type='yandexmini',firmware='1.305.4.16.3237824040.20250721');self.assertTrue(summarize(r,'yandexmini',ID)['ssh_ready'])
  for field,value in [('device_type','yandexmini_2'),('firmware','0.377.1.17.4889504775.20261125.307'),('compatible','amlogic,a5')]:
   wrong={**r,field:value}
   with self.assertRaises(WizardError):summarize(wrong,'yandexmini',ID)
 def test_buildroot_ready(self):self.assertTrue(summarize(raw(),'cucumber',ID)['ssh_ready'])
 def test_wrong_selected_model_refuses_before_any_write(self):
  with self.assertRaisesRegex(WizardError,'платформа'):summarize(raw(),'orion',ID)
 def test_device_id_is_required_and_exact(self):
  for value in ['',ID+'2']:
   with self.assertRaisesRegex(WizardError,'Идентификатор'):summarize(raw(),'cucumber',value)
 def test_no_root_is_not_treated_as_ready(self):
  r=raw();r['uid']='2000';self.assertFalse(summarize(r,'cucumber',ID)['ssh_ready'])
 def test_ram_overlay_rw_and_ambiguous_root_are_not_durable(self):
  for mounts in ['rootfs / rootfs rw 0 0','tmpfs / tmpfs ro 0 0','overlay / overlay ro 0 0','/dev/ram0 / ext4 ro 0 0','/dev/loop0 / ext4 ro 0 0','/dev/root / ext4 rw 0 0','a / ext4 ro 0 0\nb / ext4 ro 0 0']:
   r=raw();r['mounts']=mounts;self.assertFalse(summarize(r,'cucumber',ID)['ssh_ready'])
 def test_ext4_root_alias_to_ram_is_not_durable(self):
  r=raw();r['resolved_root']='/dev/ram0';self.assertFalse(summarize(r,'cucumber',ID)['ssh_ready'])
 def test_factory_ram_enables_ca_only_on_correct_models(self):
  r=raw('bergamot');r.update(firmware='0.6.1.4.123456.20241111.factory-6',mounts='rootfs / rootfs rw 0 0');s=summarize(r,'bergamot',ID);self.assertTrue(s['ca_ready']);self.assertFalse(s['ssh_ready'])
 def test_plum_separate_factory_partition_uses_ca_not_ssh(self):
  r=raw('plum');r['firmware']='0.5.1.2.123456.20241021.factory-5';f=summarize(r,'plum',ID);self.assertTrue(f['ca_ready']);self.assertFalse(f['ssh_ready'])
 def test_ordinary_plum_cannot_modify_ca_from_retail(self):self.assertFalse(summarize(raw('plum'),'plum',ID)['ca_ready'])
 def test_markers_are_read_not_guessed(self):
  self.assertEqual(marker_paths('no paths'),[]);both=raw()['adb_options']+' /data/quasar_activate_adb_quasmodrom /data/quasar_activate_network_adb';self.assertEqual(marker_paths(both),[])
 def test_old_underscore_markers_are_supported(self):self.assertEqual(marker_paths('/data/quasar_activate_adb_quasmodrom /data/quasar_activate_network_adb'),['/data/quasar_activate_adb_quasmodrom','/data/quasar_activate_network_adb'])
 def test_pickle_ssh_uses_structural_checks_instead_of_firmware_allowlist(self):
  r=raw('pickle');self.assertTrue(summarize(r,'pickle',ID)['ssh_ready']);r['uid']='2000';self.assertFalse(summarize(r,'pickle',ID)['ssh_ready'])
 def test_street_uses_only_its_32bit_bridge(self):
  r=raw('mango');r['architecture']='armv7l';self.assertTrue(summarize(r,'mango',ID)['ssh_ready'])
  d=MagicMock();d.p={'host':HOST,'experimental_adapter':'mango','experimental_consent':True,'device_id':ID};d.read.return_value=b'{}'
  with patch('model_adapters.collect',return_value=r):self.assertEqual(application_identity(d)['platform'],'mango')
  r['architecture']='aarch64'
  with patch('model_adapters.collect',return_value=r),self.assertRaisesRegex(WizardError,'Архитектура'):application_identity(d)
 def test_hub_cannot_install_voice_assistants(self):
  d=MagicMock();d.p={'experimental_adapter':'saturn','experimental_consent':True,'device_id':ID}
  with patch('model_adapters.collect',return_value=raw('saturn')),self.assertRaisesRegex(WizardError,'голосового'):application_identity(d)
 def test_android_shell_never_uses_buildroot_installation(self):
  r=raw();r.update(compatible='',android='yandexstation_2',uid='2000');f=summarize(r,'max',ID);self.assertFalse(f['ssh_ready']);self.assertTrue(f['android'])
 def test_approval_is_bound_to_boot_and_firmware(self):
  a=raw();first=summarize(a,'cucumber',ID)['probe_id'];self.assertEqual(first,summarize(a,'cucumber',ID)['probe_id']);a['boot_id']='11111111-2222-3333-4444-555555555555';self.assertNotEqual(first,summarize(a,'cucumber',ID)['probe_id'])
 def test_invalid_boot_id_cannot_reach_script_generation(self):
  r=raw();r['boot_id']='x; reboot'
  with self.assertRaises(WizardError):summarize(r,'cucumber',ID)
 def test_experimental_apps_need_explicit_consent(self):
  d=MagicMock();d.p={'experimental_adapter':'cucumber','device_id':ID}
  with patch('model_adapters.collect',return_value=raw()),self.assertRaisesRegex(WizardError,'подтвердите'):application_identity(d)
 def test_experimental_apps_cannot_bypass_ota_block(self):
  d=MagicMock();d.p={'experimental_adapter':'cucumber','device_id':ID,'experimental_consent':True};d.read.return_value=b'{"arg":["--updatesd"]}'
  with patch('model_adapters.collect',return_value=raw()),self.assertRaisesRegex(WizardError,'OTA'):application_identity(d)

class ServerPolicyTests(unittest.TestCase):
 def session(self):return dict(station_ip=HOST,device_id=ID,platform='cucumber',mode='adb-only',approved_factory='accidental-approval')
 def test_adb_only_never_offers_update_even_with_approval(self):
  for path in ['/check_updates?version=factory-9','/allow_update']:
   self.assertEqual(request_policy(self.session(),HOST,path),'no-update')
 def test_ota_is_denied_even_with_approval(self):self.assertEqual(request_policy(self.session(),HOST,'/ota/anything.zip'),'deny')
 def test_other_ip_id_or_platform_is_denied(self):
  for ip,path in [('192.168.1.21','/get_sync_info'),(HOST,'/get_sync_info?device_id=OTHER'),(HOST,'/register?platform=yandexmidi')]:self.assertEqual(request_policy(self.session(),ip,path),'deny')
 def test_selected_sync_is_allowed(self):self.assertEqual(request_policy(self.session(),HOST,'/get_sync_info?device_id='+ID+'&platform=cucumber'),'allow')
 def test_rollback_requires_ack_and_only_selected_station(self):
  for platform,version in [('yandexmicro','0.369.1.46.test'),('yandexmini','1.305.4.16.test'),('cucumber','0.369.1.46.test')]:
   s=dict(station_ip=HOST,device_id=ID,platform=platform,mode='rollback',version=version,rollback_ack=True)
   url='/check_updates?device_id='+ID+'&platform='+platform+'&version='+version.rsplit('.',1)[0]+'.old'
   self.assertEqual(request_policy(s,HOST,url),'allow')
   self.assertEqual(request_policy(s,HOST,'/'+platform+'/ota/'+version+'.zip'),'allow')
   self.assertEqual(request_policy(s,HOST,'/'+platform+'/ota/other.zip'),'deny')
   self.assertEqual(request_policy(s,HOST,'/get_sync_info?device_id='+ID+'&platform='+platform),'allow')
   self.assertEqual(request_policy(s,'192.168.1.21',url),'deny')
   self.assertEqual(request_policy(s,HOST,'/check_updates?device_id=OTHER&platform='+platform+'&version=x'),'deny')
   self.assertEqual(request_policy({**s,'rollback_ack':False},HOST,url),'deny')

class CATests(unittest.TestCase):
 def test_original_bytes_and_all_certificates_are_preserved(self):
  from cryptography import x509
  from cryptography.hazmat.primitives import hashes,serialization
  from cryptography.hazmat.primitives.asymmetric import rsa
  import datetime
  key=rsa.generate_private_key(public_exponent=65537,key_size=2048);name=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,'Offline Test Fixture')]);now=datetime.datetime.now(datetime.timezone.utc)
  cert=x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1).not_valid_before(now-datetime.timedelta(days=1)).not_valid_after(now+datetime.timedelta(days=1)).sign(key,hashes.SHA256()).public_bytes(serialization.Encoding.PEM)
  original=b'# preserve exact original bytes\n'+cert;aaa=AAA_PATH.read_bytes();result=append_aaa(original,aaa)
  self.assertEqual(result,original+aaa);self.assertEqual(certificates(result),certificates(original)+certificates(aaa));self.assertEqual(append_aaa(result,aaa),result)
 def test_bad_root_refuses_without_output(self):
  with self.assertRaises(WizardError):append_aaa(AAA_PATH.read_bytes(),b'not a certificate')
 def test_invalid_original_refuses(self):
  with self.assertRaises(WizardError):append_aaa(b'broken',AAA_PATH.read_bytes())
 def test_different_valid_certificate_is_not_accepted_as_aaa(self):
  from cryptography import x509
  from cryptography.hazmat.primitives import hashes,serialization
  from cryptography.hazmat.primitives.asymmetric import rsa
  import datetime
  key=rsa.generate_private_key(public_exponent=65537,key_size=2048);name=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,'Not AAA')]);now=datetime.datetime.now(datetime.timezone.utc)
  pem=x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(2).not_valid_before(now).not_valid_after(now+datetime.timedelta(days=1)).sign(key,hashes.SHA256()).public_bytes(serialization.Encoding.PEM)
  with self.assertRaisesRegex(WizardError,'Отпечаток'):append_aaa(AAA_PATH.read_bytes(),pem)
 def test_system_mtd_must_be_exact_unique_documented_partition(self):
  self.assertEqual(system_mtd('mtd3: 00010000 00001000 "system"'),3)
  for value in ['mtd4: 00010000 00001000 "system"','mtd3: 00010000 00001000 "bkupgrade"','mtd3: 00010000 00001000 "system"\nmtd3: 00010000 00001000 "system"']:
   with self.assertRaises(WizardError):system_mtd(value)

class ManagerTests(unittest.TestCase):
 def manager(self,root):
  c=Coordinator(root);c.profile(dict(host=HOST,name='Fixture',device_id=ID,experimental_adapter='cucumber',experimental_consent=True))
  app=SimpleNamespace(private=Path(root),coordinator=c,event=lambda *a:None,settings={'adb':'adb'},rooting=SimpleNamespace(public=lambda:{}),router_dns=SimpleNamespace(sessions={}))
  return ExperimentalModels(app)
 def test_no_confirmation_means_no_device_connection(self):
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp)
   with patch.object(m,'adb') as adb,self.assertRaisesRegex(WizardError,'Подтвердите'):m.install_ssh(HOST,'anything',False)
   adb.assert_not_called()
 def test_probe_saves_json_snapshot_when_collect_returns_bytes(self):
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);r=raw();r.update(launch=b'{"nodes":[]}',ota_script=b'#!/bin/sh\nexit 1\n')
   with patch.object(m,'adb',return_value=SimpleNamespace(shell=MagicMock(return_value=b''))),patch('experimental.collect',return_value=r):
    facts=m.probe(HOST)
   self.assertTrue(facts['ssh_ready'])
   files=list((Path(tmp)/'experimental-probes').glob('*.PRIVATE.json'));self.assertEqual(len(files),1)
   saved=json.loads(files[0].read_text(encoding='utf-8'));self.assertEqual(saved['launch'],'{"nodes":[]}');self.assertEqual(saved['ota_script'],'#!/bin/sh\nexit 1\n')
 def test_changed_boot_revokes_write_confirmation(self):
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);m.sessions[HOST]={'facts':{'probe_id':'old'}}
   with patch.object(m,'probe',return_value={'probe_id':'new'}),self.assertRaisesRegex(WizardError,'изменилось'):m.confirmed(HOST,'old',True)
 def test_report_never_exports_identifiers_or_arbitrary_private_state(self):
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);m.sessions[HOST]={'phase':'probed','facts':{**summarize(raw(),'cucumber',ID),'mount':{'source':'192.168.1.99:/private','type':'ext4','readonly':True},'password':'SECRET'},'message':'Authorization Bearer SECRET','ca_folder':'C:/private/SECRET'}
   report=json.dumps(m.report(HOST),ensure_ascii=False)
   for value in ['SECRET',HOST,ID,'192.168.1.99','C:/private']:self.assertNotIn(value,report)
   self.assertIn('cucumber',report)
 def test_missing_adb_probe_starts_background_wait(self):
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp)
   with patch.object(m,'adb',side_effect=WizardError('device not found')),patch.object(m,'watch_adb') as watch,self.assertRaisesRegex(WizardError,'Подготовить ADB'):
    m.probe(HOST)
   watch.assert_called_once_with(HOST);self.assertEqual(m.sessions[HOST]['phase'],'waiting_adb')
 def test_initial_root_watcher_waits_for_uid_zero_then_probes_once(self):
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);m.sessions[HOST]={'phase':'server_ready'}
   with patch.object(m,'_initial_root_active',return_value=True),patch.object(m,'_adb_root_uid',side_effect=[False,True]) as uid,patch.object(m,'probe',return_value={'probe_id':'p'}) as probe,patch('experimental.time.sleep') as sleep:
    m._wait_for_adb(HOST,interval=0)
   self.assertEqual(uid.call_count,2);probe.assert_called_once_with(HOST);self.assertEqual(sleep.call_count,2)
 def test_initial_root_watcher_stops_when_server_is_not_listening(self):
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp)
   with patch.object(m,'_initial_root_active',return_value=False),patch.object(m,'_adb_root_uid') as uid,patch.object(m,'probe') as probe,patch('experimental.time.sleep'):
    m._wait_for_adb(HOST,interval=0);m.watch_adb(HOST)
   uid.assert_not_called();probe.assert_not_called();self.assertEqual(m.watchers,{})
 def test_android_without_confirmed_dns_route_cannot_start_local_server(self):
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);m.app.coordinator.profiles[HOST]['experimental_adapter']='station1'
   with patch('experimental.urllib.request.urlopen') as download,self.assertRaisesRegex(WizardError,'Android'):m.prepare_server(HOST,'192.168.1.2')
   download.assert_not_called()
 def test_max_local_server_route_is_enabled_for_adb_shell_only(self):
  from rooting import CATALOG
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);m.app.coordinator.profiles[HOST]['experimental_adapter']='max'
   adb=Path(tmp)/'adb.exe';adb.touch();m.app.settings['adb']=str(adb);m.app.networks=[{'address':'172.16.1.5'}];m.app.rooting.sessions={};m.app.rooting.start=MagicMock();m.app.router_dns.check=MagicMock();m.app.router_dns.apply=MagicMock()
   with patch('experimental.download_asset') as download,patch('rooting.extract_checked'),patch('experimental.sha',return_value=CATALOG['oauth_sha256']):m.prepare_server(HOST,'172.16.1.5',manual_dns=True)
   self.assertEqual(download.call_count,2);self.assertNotIn('target_dhcp',m.app.rooting.sessions[HOST]);self.assertEqual(m.app.rooting.sessions[HOST]['platform'],'max')
 def test_full_cycle_flags_match_theoretical_routes(self):
  from model_adapters import MODELS
  for key in ['yandexmicro','yandexmini','cucumber','plum','bergamot','pickle','mango']:
   self.assertTrue(MODELS[key].get('full_cycle'),key);self.assertTrue(MODELS[key].get('full_cycle_warning'))
  for key in ['orion','saturn','max','station1']:
   self.assertFalse(MODELS[key].get('full_cycle'),key);self.assertTrue(MODELS[key].get('full_cycle_warning'))
 def test_rollback_requires_ack_and_rejects_models_without_image(self):
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);m.app.coordinator.profiles[HOST]['experimental_adapter']='yandexmicro'
   with patch('experimental.download_asset') as download,self.assertRaisesRegex(WizardError,'кирпич'):m.prepare_rollback(HOST,'172.16.1.5',manual_dns=True,ack=False)
   download.assert_not_called()
   m.app.coordinator.profiles[HOST]['experimental_adapter']='plum'
   with patch('experimental.download_asset') as download,self.assertRaisesRegex(WizardError,'образ отката'):m.prepare_rollback(HOST,'172.16.1.5',manual_dns=True,ack=True)
   download.assert_not_called()
 def test_rollback_manifest_entries_have_official_urls_and_hashes(self):
  from rooting import CATALOG,image_urls
  for key,prefix in [('yandexmicro','0.369.1.46.'),('yandexmini','1.305.4.16.'),('cucumber','0.369.1.46.')]:
   rb=CATALOG['rollback'][key]
   self.assertTrue(rb['version'].startswith(prefix));self.assertGreater(rb['bytes'],50000000);self.assertRegex(rb['sha256'],r'^[0-9a-f]{64}$');self.assertTrue(rb.get('warning'));self.assertTrue(rb.get('title'));self.assertTrue(rb.get('ack'))
   urls=image_urls(rb);self.assertTrue(urls);from core import mirror_url;self.assertTrue(all(mirror_url(u)==u for u in urls));self.assertTrue(any('yandex.net' in u for u in urls))
 def test_rollback_prepares_pinned_images_for_lite1_mini1_and_midi(self):
  from rooting import CATALOG
  for key in ['yandexmicro','yandexmini','cucumber']:
   with tempfile.TemporaryDirectory() as tmp:
    m=self.manager(tmp);m.app.coordinator.profiles[HOST]['experimental_adapter']=key
    adb=Path(tmp)/'adb.exe';adb.touch();m.app.settings={'adb':str(adb),'router':{'address':''}};m.app.networks=[{'address':'172.16.1.5'}];m.app.rooting.sessions={};m.app.rooting.start=MagicMock();m.app.rooting.public=lambda:{};m.app.router_dns.sessions={}
    def fake(fw,platform,model,host='',event=None,verify=True):
     Path(fw).parent.mkdir(parents=True,exist_ok=True);Path(fw).write_bytes(b'fixture');return model['url']
    with patch('experimental.download_asset'),patch('rooting.extract_checked'),patch('experimental.sha',return_value=CATALOG['oauth_sha256']),patch('rooting.download_image',side_effect=fake) as download,patch.object(m,'watch_adb') as watch:
     m.prepare_rollback(HOST,'172.16.1.5',manual_dns=True,ack=True)
    rb=CATALOG['rollback'][key];s=m.app.rooting.sessions[HOST]
    self.assertEqual(s['mode'],'rollback');self.assertEqual(s['platform'],key);self.assertEqual(s['version'],rb['version']);self.assertTrue(s['rollback_ack']);self.assertEqual(s['approved_factory'],'');self.assertEqual(s['rollback_warning'],rb['warning'])
    self.assertEqual(download.call_args.kwargs,{'verify':False});m.app.rooting.start.assert_called_once_with(HOST);watch.assert_called_once_with(HOST)
    folder=Path(s['directory']);manifest=json.loads((folder/'kit/firmware'/key/'manifest.json').read_text(encoding='utf-8'))
    self.assertEqual(manifest['platform'],key);self.assertEqual(manifest['version'],rb['version']);self.assertEqual(manifest['sha256'],rb['sha256']);self.assertEqual(manifest['size'],rb['bytes']);self.assertTrue((folder/'kit/run/downgrade').exists())
    self.assertEqual(m.sessions[HOST]['phase'],'rollback_ready');self.assertIn(rb['warning'],m.sessions[HOST]['message'])
 def test_station1_root_boot_probe_and_write_guard_are_exact(self):
  from android_root import probe,write_script,STOCK_SHA,ROOT_SHA,IMAGE_SIZE
  adb=MagicMock()
  def shell(command,**kw):
   values={'getprop ro.board.platform':'tulip','getprop ro.product.device':'yandexstation','getprop ro.product.name':'yandexstation','getprop ro.build.version.sdk':'23','id -u':'2000','getprop ro.debuggable':'0','getprop ro.build.fingerprint':'Yandex/yandexstation/yandexstation:6/MOB30J/20261013:user/release-keys','getprop ro.build.display.id':'MOB30J.20261013','cat /proc/sys/kernel/random/boot_id':'aaaabbbb-cccc-dddd-eeee-0123456789ab','/system/bin/busybox-smp cat /sys/class/block/mmcblk0p6/size':'32768','su 0 /system/bin/id -u':'0'}
   if command in values:return values[command].encode()
   if 'dd if=/dev/block/mmcblk0p6 bs=4096 count=4096 2>/dev/null | /system/bin/busybox-smp sha256sum' in command:return (STOCK_SHA+'  -'+chr(10)).encode()
   raise AssertionError(command)
  adb.shell.side_effect=shell;m=MagicMock();m.adb.return_value=adb
  facts=probe(m,HOST);self.assertTrue(facts['stock_boot']);self.assertFalse(facts['root_ready']);self.assertEqual(facts['boot_sha256'],STOCK_SHA)
  script=write_script(ROOT_SHA,STOCK_SHA,image_path='/data/local/tmp/boot-root.img');self.assertIn('sha256sum /data/local/tmp/boot-root.img',script);self.assertLess(script.index('sha256sum /data/local/tmp/boot-root.img'),script.index('dd if=/data/local/tmp/boot-root.img'));self.assertIn(STOCK_SHA,script);self.assertIn(ROOT_SHA,script);self.assertIn('sync',script)
  adb.shell.side_effect=lambda c,**kw: b'other' if c=='getprop ro.board.platform' else shell(c,**kw)
  with self.assertRaisesRegex(WizardError,'Станции 1'):probe(m,HOST)
 def test_station1_root_boot_requires_confirmation_before_any_adb(self):
  from android_root import install
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);m.app.coordinator.profiles[HOST]['experimental_adapter']='station1';m.sessions[HOST]={'facts':{'probe_id':'old'}}
   with patch.object(m,'adb') as adb,self.assertRaisesRegex(WizardError,'Подтвердите'):install(m,HOST,'wrong',True)
   adb.assert_not_called()
 def test_station1_root_boot_rejects_unknown_stock_boot_before_upload(self):
  from android_root import install,STOCK_SHA
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);m.app.coordinator.profiles[HOST]['experimental_adapter']='station1';m.sessions[HOST]={'facts':{'probe_id':'p'}}
   facts={'probe_id':'p','stock_boot':False,'root_boot':False,'root_ready':False,'su_root':True}
   with patch.object(m,'adb') as adb,patch('android_root.probe',return_value=facts),patch('android_root.image_file') as image,self.assertRaisesRegex(WizardError,'boot'):install(m,HOST,'p',True)
   adb.assert_called_once();image.assert_not_called()
 def test_manual_dns_preparation_is_persisted_without_router_calls(self):
  from rooting import CATALOG
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);m.app.coordinator.profiles[HOST]['experimental_adapter']='bergamot'
   adb=Path(tmp)/'adb.exe';adb.touch();m.app.settings['adb']=str(adb);m.app.networks=[{'address':'172.16.1.5'}]
   m.app.rooting.sessions={};m.app.rooting.start=MagicMock();m.app.router_dns.check=MagicMock();m.app.router_dns.apply=MagicMock()
   with patch('experimental.download_asset') as download,patch('rooting.extract_checked'),patch('experimental.sha',return_value=CATALOG['oauth_sha256']):m.prepare_server(HOST,'172.16.1.5',manual_dns=True)
   self.assertEqual(download.call_count,2);m.app.rooting.start.assert_called_once_with(HOST);m.app.router_dns.check.assert_not_called();m.app.router_dns.apply.assert_not_called()
   session=m.app.rooting.sessions[HOST];self.assertTrue(session['manual_dns']);self.assertNotIn('target_dhcp',session)
   self.assertTrue(json.loads((Path(session['directory'])/'session.json').read_text())['manual_dns']);self.assertTrue(m.public()['sessions'][HOST]['manual_dns'])
 def test_bad_pc_address_is_rejected_before_download_or_router(self):
  for address in [HOST,'172.16.1.99']:
   with self.subTest(address=address),tempfile.TemporaryDirectory() as tmp:
    m=self.manager(tmp);m.app.networks=[{'address':'172.16.1.5'}]
    with patch('experimental.download_asset') as download,self.assertRaisesRegex(WizardError,'адрес'):m.prepare_server(HOST,address,manual_dns=True)
    download.assert_not_called()
 def test_pc_validation_never_blames_station_for_missing_or_malformed_pc_ip(self):
  for address in ['', '172.16.1.5\u200b']:
   with self.subTest(address=address),tempfile.TemporaryDirectory() as tmp:
    m=self.manager(tmp);m.app.networks=[{'address':'172.16.1.5'}]
    with patch('experimental.download_asset') as download,self.assertRaisesRegex(WizardError,'этого ПК') as raised:m.prepare_server(HOST,address,manual_dns=True)
    self.assertNotIn('колонки',str(raised.exception));download.assert_not_called()
 def test_reported_zte_addresses_reach_root_launcher_without_router_access(self):
  import os
  if os.name!='nt':self.skipTest('Windows Root launcher')
  from rooting import CATALOG,RootManager
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);host='172.16.1.11';m.app.coordinator.profile({'host':host,'device_id':ID,'experimental_adapter':'bergamot','experimental_consent':True})
   adb=Path(tmp)/'adb.exe';adb.touch();m.app.settings={'adb':str(adb),'router':{'type':'zte-stock','address':''}};m.app.networks=[{'address':'172.16.1.5'}]
   root=RootManager(m.app);m.app.rooting=root;root.wait_ready=MagicMock();m.app.router_dns.plan_helper=MagicMock(side_effect=AssertionError('Router must not be accessed'))
   with patch('experimental.download_asset'),patch('rooting.extract_checked'),patch('experimental.sha',return_value=CATALOG['oauth_sha256']),patch('rooting.subprocess.run',return_value=SimpleNamespace(returncode=0)) as launcher:m.prepare_server(host,'172.16.1.5',manual_dns=True)
   launcher.assert_called_once();m.app.router_dns.plan_helper.assert_not_called();root.wait_ready.assert_called_once_with(host)
   self.assertEqual(root.sessions[host]['station_ip'],host);self.assertEqual(root.sessions[host]['lan_ip'],'172.16.1.5');self.assertTrue(root.sessions[host]['manual_dns'])
 def test_adb_or_router_network_failure_names_correct_stage(self):
  import urllib.error
  from rooting import CATALOG
  for stage in ['adb','router']:
   with self.subTest(stage=stage),tempfile.TemporaryDirectory() as tmp:
    m=self.manager(tmp);m.app.networks=[{'address':'172.16.1.5'}];m.app.settings['router']={'address':'172.16.1.1'}
    adb=Path(tmp)/'adb.exe'
    if stage=='router':adb.touch()
    m.app.settings['adb']=str(adb);m.app.install_tools=MagicMock(side_effect=urllib.error.URLError('PRIVATE_FIXTURE'))
    m.app.rooting.sessions={};m.app.rooting.start=MagicMock(side_effect=urllib.error.URLError('PRIVATE_FIXTURE'))
    with patch('experimental.download_asset'),patch('rooting.extract_checked'),patch('experimental.sha',return_value=CATALOG['oauth_sha256']),self.assertRaises(WizardError) as raised:m.prepare_server(HOST,'172.16.1.5',manual_dns=stage=='adb')
    message=str(raised.exception);self.assertNotIn('PRIVATE_FIXTURE',message);self.assertIn('dl.google.com' if stage=='adb' else '172.16.1.1',message)
    self.assertIn('Android Platform Tools' if stage=='adb' else 'роутера',message)
    self.assertEqual(m.app.rooting.start.call_count,0 if stage=='adb' else 1)
 def test_ca_write_requires_its_own_plan_confirmation_before_connection(self):
  from retail_ca import apply
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp)
   with patch.object(m,'adb') as adb,self.assertRaisesRegex(WizardError,'Подтвердите'):apply(m,HOST,'unrelated',False)
   adb.assert_not_called()
 def test_ca_boot_requires_a_completed_plan_before_connection(self):
  from retail_ca import boot_retail
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);m.sessions[HOST]={'ca_plan':{'id':'plan','applied':False}}
   with patch.object(m,'adb') as adb,self.assertRaisesRegex(WizardError,'Сначала'):boot_retail(m,HOST,'plan',True)
   adb.assert_not_called()
 def test_unknown_abi_stops_before_rootfs_script(self):
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);facts=summarize(raw(),'cucumber',ID);p=m.app.coordinator.profiles[HOST];m.app.configuration=SimpleNamespace(data={'default_ssh':{'key':str(Path(tmp)/'key')}});Path(tmp,'key').write_text('fixture')
   originals={'launch.json':b'{"nodes":[{"tasks":[{"arg":["--updatesd"]}]}]}','ota_script.pub':b'public','device_ota_update.sh':b'apply_packed_ota'}
   a=MagicMock()
   def shell(command,**kw):
    for name,data in originals.items():
     if command=='if test -f /system/vendor/quasar/'+name+'; then cat /system/vendor/quasar/'+name+'; fi':return data
    return b''
   a.shell.side_effect=shell;k=MagicMock();k.get_name.return_value='ssh-rsa';k.get_base64.return_value='fixture'
   with patch.object(m,'confirmed',return_value=(p,facts)),patch.object(m,'adb',return_value=a),patch('experimental.paramiko.PKey.from_path',return_value=k),self.assertRaisesRegex(WizardError,'ABI'):m.install_ssh(HOST,facts['probe_id'],True)
   self.assertFalse(any('/setup.sh' in c.args[0] for c in a.shell.call_args_list));self.assertFalse(any('reboot' in c.args[0] for c in a.shell.call_args_list))
   folder=next((Path(tmp)/'experimental-backups').iterdir());self.assertTrue((folder/'launch.original.PRIVATE').is_file())
 def test_collect_reads_existing_marker_files_as_well_as_text_configs(self):
  from model_adapters import collect
  def run(command,*args,**kwargs):
   if command.startswith('for p in /data/quasar'):return b'/data/quasar_activate_adb_quasmodrom\n/data/quasar_activate_network_adb\n'
   return b''
  collected=collect(run);self.assertEqual(marker_paths(collected['marker_files']),['/data/quasar_activate_adb_quasmodrom','/data/quasar_activate_network_adb'])
 def test_summarize_detects_ota_disabled_by_external_script(self):
  stub=b'#!/bin/sh\n# disabled by yandex-noupdate.sh\nlogger -t noupdate "OTA apply blocked" 2>/dev/null\nexit 0\n'
  r=raw('orion');r.update(cmdline='androidboot.serialno='+ID,firmware='0.379.1.20.4952217272.20261215.86.EXP',boot_to_recovery='')
  r['launch']=b'{"nodes":[{"tasks":[{"arg":["--platformd"]}]}]}';r['ota_script']=stub
  self.assertTrue(summarize(r,'orion',ID)['ota_blocked'])
  r['launch']=b'{"nodes":[{"tasks":[{"arg":["--platformd"]}]}]}';r['ota_script']=b'#!/bin/sh\nyandex-apply-ota -b 255 "$1"\n'
  self.assertTrue(summarize(r,'orion',ID)['ota_blocked'])
  r['launch']=b'{"nodes":[{"tasks":[{"arg":["--platformd"]},{"arg":["--updatesd"]}]}]}';r['ota_script']=b'#!/bin/sh\nyandex-apply-ota -b 255 "$1"\n'
  self.assertFalse(summarize(r,'orion',ID)['ota_blocked'])
  r['launch']=b'';r['ota_script']=b'';self.assertFalse(summarize(r,'orion',ID)['ota_blocked'])
 def test_collect_reads_ota_files_for_probe(self):
  from model_adapters import collect
  seen=[]
  def run(command,*args,**kwargs):
   seen.append(command)
   if command=='if test -r /system/vendor/quasar/launch.json; then cat /system/vendor/quasar/launch.json; fi':return b'{"nodes":[{"tasks":[{"arg":["--platformd"]}]}]}'
   if command=='if test -r /system/vendor/quasar/device_ota_update.sh; then cat /system/vendor/quasar/device_ota_update.sh; fi':return b'#!/bin/sh\nexit 1\n'
   return b''
  collected=collect(run);self.assertEqual(collected['launch'],b'{"nodes":[{"tasks":[{"arg":["--platformd"]}]}]}');self.assertEqual(collected['ota_script'],b'#!/bin/sh\nexit 1\n')
  f=summarize({**collected,**raw('orion'),'cmdline':'androidboot.serialno='+ID},'orion',ID);self.assertTrue(f['ota_blocked'])
 def test_orion_marker_sources_do_not_conflict(self):
  r=raw('orion');r['cmdline']='androidboot.serialno='+ID;r['firmware']='0.379.1.20.4952217272.20261215.86.EXP';r['boot_to_recovery']=''
  r['adb_options']='/data/quasar/activate_adb_quasmodrom\n/data/quasar/activate_network_adb'
  r['marker_files']='/data/quasar_activate_adb_quasmodrom\n/data/quasar_activate_network_adb'
  f=summarize(r,'orion',ID);self.assertTrue(f['ssh_ready']);self.assertEqual(f['markers'],['/data/quasar_activate_adb_quasmodrom','/data/quasar_activate_network_adb'])
  r['marker_files']='';r['adb_options']='/data/quasar/activate_adb_quasmodrom\n/data/quasar/activate_network_adb\n/data/quasar_activate_adb_quasmodrom\n/data/quasar_activate_network_adb'
  self.assertFalse(summarize(r,'orion',ID)['ssh_ready'])
 def test_orion_serialno_and_ota_only_without_ssh(self):
  r=raw('orion');r['cmdline']='androidboot.serialno='+ID;r['adb_options']='/data/quasar_activate_adb_quasmodrom\n/data/quasar_activate_network_adb';r['firmware']='0.379.1.20.4952217272.20261215.86.EXP';r['boot_to_recovery']=''
  f=summarize(r,'orion',ID);self.assertTrue(f['ssh_ready']);self.assertTrue(f['ota_ready']);self.assertEqual(f['markers'],['/data/quasar_activate_adb_quasmodrom','/data/quasar_activate_network_adb'])
  r['adb_options']='quasar_activate markers not found';self.assertTrue(summarize(r,'orion',ID)['ota_ready']);self.assertFalse(summarize(r,'orion',ID)['ssh_ready'])
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);p=m.app.coordinator.profiles[HOST];p['experimental_adapter']='orion'
   originals={'launch.json':b'{"nodes":[{"tasks":[{"arg":["--platformd"]},{"arg":["--updatesd"]}]}]}','ota_script.pub':b'public','device_ota_update.sh':b'#!/bin/sh\nyandex-apply-ota -b 255 "$1"\n'}
   a=MagicMock()
   def shell(command,**kw):
    for name,data in originals.items():
     if command=='if test -f /system/vendor/quasar/'+name+'; then cat /system/vendor/quasar/'+name+'; fi':return data
    if 'setup.sh' in command:return b'EXPERIMENTAL_OTA_WRITTEN'
    return b''
   a.shell.side_effect=shell
   with patch.object(m,'confirmed',return_value=(p,f)),patch.object(m,'adb',return_value=a):m.disable_ota(HOST,f['probe_id'],True)
   calls=[c.args[0] for c in a.shell.call_args_list]
   self.assertTrue(any('setup.sh' in c for c in calls))
   self.assertFalse(any('dropbear' in c or 'S99zdropbear' in c or 'reboot' in c for c in calls))
   script=next((Path(tmp)/'experimental-backups').iterdir())
   script=(script/'setup.sh').read_text()
   self.assertIn('EXPERIMENTAL_OTA_WRITTEN',script);self.assertIn('/data/quasar_activate_adb_quasmodrom',script);self.assertIn('chattr +i',script);self.assertIn('mount -o remount,rw /',script)
   folder=next((Path(tmp)/'experimental-backups').iterdir());self.assertTrue((folder/'ota_script.pub').read_bytes().startswith(b'-----BEGIN RSA PUBLIC KEY-----'))
   self.assertEqual(m.sessions[HOST]['phase'],'ota_disabled')
 def test_orion_uses_64bit_musl_ssh_package_with_loader_and_passwd_mount(self):
  r=raw('orion');r['cmdline']='androidboot.serialno='+ID;r['adb_options']='/data/quasar_activate_adb_quasmodrom\n/data/quasar_activate_network_adb';r['firmware']='0.379.1.20.4952217272.20261215.86.EXP';r['boot_to_recovery']=''
  facts=summarize(r,'orion',ID);self.assertTrue(facts['ssh_ready'])
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);p=m.app.coordinator.profiles[HOST];p['experimental_adapter']='orion';m.app.configuration=SimpleNamespace(data={'default_ssh':{'key':str(Path(tmp)/'key')}});Path(tmp,'key').write_text('fixture')
   originals={'launch.json':b'{"nodes":[{"tasks":[{"arg":["--platformd"]},{"arg":["--updatesd"]}]}]}','ota_script.pub':b'public','device_ota_update.sh':b'#!/bin/sh\nyandex-apply-ota -b 255 "$1"\n'}
   a=MagicMock()
   def shell(command,**kw):
    if command=='cat /etc/passwd':return b'root:x:0:0:root:/root:/bin/sh\nnobody:x:65534:65534:nobody:/:/bin/false\n'
    for name,data in originals.items():
     if command=='if test -f /system/vendor/quasar/'+name+'; then cat /system/vendor/quasar/'+name+'; fi':return data
    if 'ABI_OK' in command:return b'ABI_OK'
    if 'setup.sh' in command:return b'EXPERIMENTAL_SSH_WRITTEN'
    if 'dropbearkey -y' in command:return b'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJ7XUPIi6NmffiiJ9x9FUW/YMv2zR3qYh8Sbd0jQR5xf fixture\n'
    return b''
   a.shell.side_effect=shell;d=MagicMock();d.__enter__.return_value=d;d.run.return_value=b'0';k=MagicMock();k.get_name.return_value='ssh-rsa';k.get_base64.return_value='fixture'
   with patch.object(m,'confirmed',return_value=(p,facts)),patch.object(m,'adb',return_value=a),patch('experimental.paramiko.PKey.from_path',return_value=k),patch('experimental.Device',return_value=d),patch.object(m,'verify_boot') as vb:m.install_ssh(HOST,facts['probe_id'],True)
   vb.assert_called_once();calls=[c.args[0] for c in a.shell.call_args_list]
   self.assertTrue(any('ld-musl-aarch64.so.1 --library-path' in c for c in calls));self.assertFalse(any('/data/opt/bin/' in c for c in calls))
   folder=next((Path(tmp)/'experimental-backups').iterdir())
   for name in ['dropbear','dropbearkey','ld-musl-aarch64.so.1','libutmps.so.0.1','libskarnet.so.2.15','libz.so.1','S99zdropbear']:
    self.assertTrue((folder/name).is_file(),name)
   self.assertEqual((folder/'dropbear').read_bytes()[:4],b'\x7fELF');self.assertTrue((folder/'ota_script.pub').read_bytes().startswith(b'-----BEGIN RSA PUBLIC KEY-----'))
   self.assertIn(b'root:x:0:0:root:/data/dropbear-pkg:/bin/sh',(folder/'passwd').read_bytes())
   self.assertIn(b'ld-musl-aarch64.so.1',(folder/'S99zdropbear').read_bytes());self.assertIn(b'mount --bind',(folder/'S99zdropbear').read_bytes())
   script=(folder/'setup.sh').read_text();self.assertIn('/data/dropbear-pkg/bin/dropbear',script);self.assertIn('libc.musl-aarch64.so.1',script);self.assertIn('/etc/init.d/S99zdropbear',script);self.assertNotIn('/root/.ssh',script);self.assertNotIn('/data/opt/bin',script)
   self.assertEqual(m.sessions[HOST]['phase'],'rebooting');self.assertTrue(m.sessions[HOST]['expected_ota_key'])
 def test_existing_yandex_noupdate_stub_is_accepted_for_midi_ssh(self):
  stub=b'#!/bin/sh\n# disabled by yandex-noupdate.sh\nlogger -t noupdate "OTA apply blocked" 2>/dev/null\nexit 0\n'
  self.assertTrue(ota_disabled(stub));self.assertFalse(ota_disabled(b'#!/bin/sh\nlogger x\nexit 0\n'));self.assertFalse(ota_disabled(b''))
  with tempfile.TemporaryDirectory() as tmp:
   m=self.manager(tmp);facts=summarize(raw(),'cucumber',ID);p=m.app.coordinator.profiles[HOST];m.app.configuration=SimpleNamespace(data={'default_ssh':{'key':str(Path(tmp)/'key')}});Path(tmp,'key').write_text('fixture')
   originals={'launch.json':b'{"nodes":[{"tasks":[{"arg":["--platformd"]}]}]}','ota_script.pub':b'public','device_ota_update.sh':stub}
   a=MagicMock()
   def shell(command,**kw):
    if 'ABI_OK' in command:return b'ABI_OK'
    for name,data in originals.items():
     if command=='if test -f /system/vendor/quasar/'+name+'; then cat /system/vendor/quasar/'+name+'; fi':return data
    return b''
   a.shell.side_effect=shell;k=MagicMock();k.get_name.return_value='ssh-rsa';k.get_base64.return_value='fixture'
   with patch.object(m,'confirmed',return_value=(p,facts)),patch.object(m,'adb',return_value=a),patch('experimental.paramiko.PKey.from_path',return_value=k),self.assertRaisesRegex(WizardError,'требуют проверки') as raised:m.install_ssh(HOST,facts['probe_id'],True)
   self.assertNotIn('OTA-applier',str(raised.exception));folder=next((Path(tmp)/'experimental-backups').iterdir());self.assertIn(b'sync; mount -o remount,ro / || true',(folder/'setup.sh').read_bytes())

class ARMv7PackageTests(unittest.TestCase):
 def test_package_and_compiled_fixtures_are_bound_to_correct_abi(self):
  folder=Path('vendor/armv7');m=json.loads((folder/'manifest.json').read_text());binary=(folder/m['binary']).read_bytes()
  self.assertEqual((binary[:4],binary[4],struct.unpack('<H',binary[18:20])[0]),(b'\x7fELF',1,40));self.assertEqual(hashlib.sha256(binary).hexdigest(),m['binary_sha256'])
  self.assertEqual(hashlib.sha256((folder/m['archive']).read_bytes()).hexdigest(),m['install_archive_sha256'])
  with tarfile.open(folder/m['archive']) as archive:
   self.assertEqual(archive.extractfile('ARCH').read(),b'armv7\n');self.assertEqual(archive.extractfile('bin/quasar-bridge').read(),binary)
  fixture=gzip.decompress((folder/m['test_fixture']).read_bytes());self.assertEqual(hashlib.sha256(fixture).hexdigest(),m['test_binary_sha256']);self.assertEqual((fixture[4],struct.unpack('<H',fixture[18:20])[0]),(1,40))
  self.assertFalse(m['hardware_tested']);self.assertFalse(m['host_fixture_tests_passed'])
 def test_armv7_selection_is_model_specific(self):
  from applications import package_for,EXPERT
  app=SimpleNamespace(private=Path('fixture'),coordinator=SimpleNamespace(profiles={HOST:{'experimental_adapter':'mango'}}))
  self.assertEqual(package_for(app,HOST).name,'armv7')
  app.coordinator.profiles[HOST]={'experimental_adapter':'cucumber'}
  with patch('bridge_build.selected_package',return_value=None):self.assertEqual(package_for(app,HOST),EXPERT)
 def test_inventory_recognizes_installed_armv7_integration(self):
  from inventory import read_device
  manifest=json.loads(Path('vendor/armv7/manifest.json').read_text());d=MagicMock();d.p={'experimental_adapter':'mango'}
  def command(text,*args,**kwargs):
   if text=='id -u':return b'0'
   if text=='uname -m':return b'armv7l'
   if text=='df -k /data':return b'Filesystem 1K-blocks Used Available Use% Mounted\nubi1 100000 1000 99000 1% /data\n'
   if text=='cat /proc/device-tree/compatible':return b'yandex,mango\x00'
   if text=='cat /system/vendor/quasar/version_full':return b'0.377.1.17.4889504775.20261125.307'
   if text=='cat /proc/cmdline':return ('androidboot.deviceid='+ID).encode()
   if text=='cat /proc/mounts':return b'ubi0:rootfs / ubifs ro,relatime 0 0'
   if 'sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge' in text:return (manifest['binary_sha256']+' binary').encode()
   if '/app/VERSION' in text:return b'0.8.2'
   return b'{}' if '.json' in text or 'quasar.cfg' in text else b''
  d.run.side_effect=command;d.read.side_effect=lambda path:command('cat '+path)
  with tempfile.TemporaryDirectory() as tmp,patch('model_adapters.application_identity',return_value={'platform':'mango'}),patch('bridge_build.selected_package',return_value=None),patch('cleanup.preview',return_value={}),patch('inventory.socket.create_connection',side_effect=OSError):
   info=read_device(d,{'host':HOST},private=Path(tmp))
  self.assertTrue(info['act_supported']);self.assertFalse(info['expert_update_available']);self.assertEqual(info['expert_integration_version'],manifest['package_version']);self.assertTrue(info['expert_chat_supported'])

class ApplicationBoundaryTests(unittest.TestCase):
 def test_direct_application_request_cannot_skip_experimental_guard(self):
  from server import Application
  with tempfile.TemporaryDirectory() as tmp,patch('server.subnets',return_value=[]),patch('configuration.Configuration.autofill'),patch('configuration.Configuration.write'),patch('server.secure_directory'):
   app=Application(tmp);app.coordinator.profile(dict(host=HOST,device_id=ID,experimental_adapter='cucumber',experimental_consent=True))
   with patch('core.Device'),patch('model_adapters.application_identity',side_effect=WizardError('Fixture model guard')),patch('app_install.install_application') as install:
    app.work({'action':'install-application','host':HOST,'application':'chatgpt'})
   install.assert_not_called();self.assertIn('Fixture model guard',app.error)
 def test_tester_report_endpoint_requires_local_token(self):
  import http.server,threading,urllib.request,urllib.error
  from server import handler
  report=MagicMock(return_value={'schema':1,'adapter':'cucumber'})
  app=SimpleNamespace(token='fixture-token',experimental=SimpleNamespace(report=report))
  server=http.server.ThreadingHTTPServer(('127.0.0.1',0),handler(app));thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();url='http://127.0.0.1:'+str(server.server_port)+'/api/test-report?host='+HOST
  try:
   with self.assertRaises(urllib.error.HTTPError):urllib.request.urlopen(url,timeout=3)
   report.assert_not_called()
   with urllib.request.urlopen(urllib.request.Request(url,headers={'X-Wizard-Token':'fixture-token'}),timeout=3) as response:self.assertEqual(json.load(response),{'schema':1,'adapter':'cucumber'})
   report.assert_called_once_with(HOST)
  finally:server.shutdown();server.server_close();thread.join(2)

if __name__=='__main__':unittest.main()

class MidiSerialIdentityTests(unittest.TestCase):
 def test_midi_serialno_is_validated_against_saved_identity(self):
  r=raw();r['cmdline']='console=no_console androidboot.serialno='+ID
  self.assertTrue(summarize(r,'cucumber',ID)['ssh_ready'])
 def test_wrong_saved_serial_is_rejected(self):
  r=raw();r['cmdline']='androidboot.serialno='+ID
  with self.assertRaises(WizardError):summarize(r,'cucumber','OTHER123')
 def test_other_models_do_not_accept_serialno(self):
  r=raw('plum');r['cmdline']='androidboot.serialno='+ID
  with self.assertRaises(WizardError):summarize(r,'plum',ID)
 def test_explicit_deviceid_is_authoritative(self):
  from model_adapters import identity
  self.assertEqual(identity('androidboot.deviceid=OTHER123 androidboot.serialno='+ID,'cucumber'),'OTHER123')
 def test_malformed_explicit_deviceid_does_not_fall_back(self):
  from model_adapters import identity
  self.assertEqual(identity('androidboot.deviceid=bad! androidboot.serialno='+ID,'cucumber'),'')
 def test_ambiguous_serials_are_rejected(self):
  from model_adapters import identity
  self.assertEqual(identity('androidboot.serialno='+ID+' androidboot.serialno=OTHER123','cucumber'),'')
 def test_serial_token_boundaries_and_format(self):
  from model_adapters import identity
  for cmd in ['other.androidboot.serialno='+ID,'androidboot.serialno=bad!','androidboot.serialno=','androidboot.serialno=abc']:
   self.assertEqual(identity(cmd,'cucumber'),'')
 def test_ssh_connection_checks_same_midi_identity(self):
  from core import Device
  with tempfile.TemporaryDirectory() as td:
   key=Path(td)/'key';key.touch();known=Path(td)/'known';known.touch()
   for adapter,expected,allowed in [('cucumber',ID,True),('cucumber','OTHER123',False),('plum',ID,False),('',ID,False)]:
    p={'host':HOST,'key':str(key),'known_hosts':str(known),'device_id':expected,'experimental_adapter':adapter}
    with patch('core.paramiko.SSHClient'),patch('core.socket.create_connection'),patch.object(Device,'run',return_value=('androidboot.serialno='+ID).encode()):
     if allowed:
      with Device(p):pass
     else:
      with self.assertRaises(WizardError):
       with Device(p):pass
