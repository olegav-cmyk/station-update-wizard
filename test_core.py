import tempfile,unittest,json,hashlib,threading,urllib.request,urllib.error,http.server
from pathlib import Path
from unittest.mock import patch,Mock
from Crypto.PublicKey import RSA
from Crypto.Signature import pss
from Crypto.Hash import SHA256
import core

def cpio(path,rows):
    with Path(path).open('wb') as f:
        for i,(name,data) in enumerate([*rows,('TRAILER!!!',b'')]):
            raw=name.encode()+b'\0';fields=[i,0o100644,0,0,1,0,len(data),0,0,0,0,len(raw),sum(data)&0xffffffff]
            f.write(b'070702'+b''.join(f'{v:08x}'.encode() for v in fields)+raw);f.write(b'\0'*((-110-len(raw))%4));f.write(data);f.write(b'\0'*((-len(data))%4))
        f.write(b'\0'*((-f.tell())%512))
class PackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.key=RSA.generate(2048)
    def fixture(self,root,change=None,extra=False):
        (root/'keys').mkdir();(root/'keys/yandexmini_2.pem').write_bytes(self.key.public_key().export_key())
        data={n:(n*30).encode() for n in ['boot.img.encrypt','dt.img.encrypt','flash-nand-copies.sh','rootfs.ubifs','u-boot.bin.encrypt.usb.bl2','u-boot.bin.encrypt.usb.tpl']}
        desc='software={images:('+','.join('{filename="'+n+'";sha256="'+hashlib.sha256(b).hexdigest()+'";}' for n,b in data.items())+'); volume="rootfs";device="/dev/mtd2";device="/dev/dtb";path="/tmp/u-boot.bin.encrypt.usb.bl2";path="/tmp/u-boot.bin.encrypt.usb.tpl";type="shellscript";type="shellscript";};'
        sig=pss.new(self.key,salt_bytes=222).sign(SHA256.new(desc.encode()))
        if change=='signature':sig=bytes([sig[0]^1])+sig[1:]
        if change=='component':data['rootfs.ubifs']+=b'changed'
        rows=[('sw-description',desc.encode()),('sw-description.sig',sig),*data.items()]
        if extra:rows.append(('recovery.img',b'new recovery'))
        p=root/'test.swu';cpio(p,rows);return p
    def test_signed_known_layout_accepted(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=self.fixture(root)
            with patch.object(core,'PACKAGE',root):self.assertIn('проверена',core.verify_package(p,'yandexmini_2')['signature'])
    def test_signature_tamper_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=self.fixture(root,'signature')
            with patch.object(core,'PACKAGE',root),self.assertRaisesRegex(core.WizardError,'Подпись'):core.verify_package(p,'yandexmini_2')
    def test_component_tamper_rejected_even_with_valid_description_signature(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=self.fixture(root,'component')
            with patch.object(core,'PACKAGE',root),self.assertRaisesRegex(core.WizardError,'Хеши'):core.verify_package(p,'yandexmini_2')
    def test_new_recovery_component_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=self.fixture(root,extra=True)
            with patch.object(core,'PACKAGE',root),self.assertRaisesRegex(core.WizardError,'Состав'):core.verify_package(p,'yandexmini_2')
    def test_truncated_package_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=self.fixture(root);p.write_bytes(p.read_bytes()[:-1024])
            with patch.object(core,'PACKAGE',root),self.assertRaises(core.WizardError):core.verify_package(p,'yandexmini_2')
    def test_wrong_crc_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=self.fixture(root)
            with patch.object(core,'PACKAGE',root),self.assertRaisesRegex(core.WizardError,'CRC32'):core.verify_package(p,'yandexmini_2',0)
    def test_experimental_full_cycle_package_skips_pc_signature_with_warning(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=self.fixture(root)
            proof=core.verify_package(p,'cucumber')
            self.assertIn('не проверена',proof['signature']);self.assertEqual(proof['bytes'],p.stat().st_size)
    def test_experimental_full_cycle_rejects_tampered_component_and_non_full_model(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=self.fixture(root,'component')
            with self.assertRaisesRegex(core.WizardError,'Хеши'):core.verify_package(p,'cucumber')
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=self.fixture(root)
            with self.assertRaisesRegex(core.WizardError,'поддерживается'):core.verify_package(p,'orion')
    def test_experimental_identity_uses_profile_adapter_and_accepts_mini1_version(self):
        d=core.Device.__new__(core.Device);d.p={'host':'192.168.1.20','experimental_adapter':'yandexmini','device_id':'DEV0001'}
        values={'id -u':b'0','/proc/device-tree/compatible':b'yandex,station-mini\x00amlogic,axg\x00','/proc/cmdline':b'console=ttyS0 androidboot.deviceid=DEV0001','/system/vendor/quasar/version_full':b'1.305.4.16.3237824040.20250721','if test -f /data/opt/quasar-bridge/app/VERSION; then cat /data/opt/quasar-bridge/app/VERSION; fi':b''}
        d.run=lambda cmd,timeout=40:values[cmd];d.read=lambda path:values[path]
        info=d.identity();self.assertEqual(info['platform'],'yandexmini');self.assertEqual(info['device_id'],'DEV0001');self.assertEqual(info['firmware'],'1.305.4.16.3237824040.20250721')

class GuardTests(unittest.TestCase):
    def test_urls_deny_non_https_credentials_other_domains(self):
        for u in ['http://quasar.yandex.net/a','https://example.org/a','https://yandex.net.evil.org/a','https://user@quasar.yandex.net/a','https://127.0.0.1/a','https://quasar.yandex.net:444/a']:
            with self.subTest(u=u),self.assertRaises(core.WizardError):core.official_url(u)
        self.assertEqual(core.official_url('https://quasar.s3.yandex.net/test'),'https://quasar.s3.yandex.net/test')
    def test_private_hosts_only(self):
        for host in ['127.0.0.1','8.8.8.8','example.com','169.254.1.1','::1']:
            with self.assertRaises(core.WizardError):core.validate_host(host)
        self.assertEqual(core.validate_host('192.168.1.20'),'192.168.1.20')
    def test_address_validation_names_the_actual_field(self):
        for field in ['колонки','этого ПК','роутера ZTE','начала диапазона DHCP роутера ZTE']:
            for value in ['', '172.16.1.5\u200b','https://172.16.1.5','8.8.8.8','::1']:
                with self.subTest(field=field,value=value),self.assertRaisesRegex(core.WizardError,field):core.validate_host(value,field)
        self.assertEqual(core.validate_host('172.16.1.5','этого ПК'),'172.16.1.5')
    def test_launch_preserves_all_other_tasks(self):
        before={'nodes':[{'tasks':[{'arg':['--updatesd']},{'arg':['--platformd'],'custom':42}],'extra':'keep'}]}
        after=json.loads(core.disable_launch(json.dumps(before)));self.assertEqual(after['nodes'][0],{'tasks':[before['nodes'][0]['tasks'][1]],'extra':'keep'})
    def test_endpoint_preserves_new_system_settings(self):
        fresh={'common':{'softwareVersion':'new'},'aliced':{'other':'new','uniProxyUrl':'cloud'}};old={'aliced':{'uniProxyUrl':'ws://127.0.0.1:8443/uni.ws','uniProxyQuicUrl':''}}
        after=json.loads(core.restore_endpoint(json.dumps(fresh),json.dumps(old)));self.assertEqual(after['common'],fresh['common']);self.assertEqual(after['aliced']['other'],'new')
    def test_install_requires_confirmation_before_device_access(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);c.jobs['job']={'phase':'prepared','target':'new'}
            with patch.object(core,'Device',side_effect=AssertionError('Device must not be opened')),self.assertRaisesRegex(core.WizardError,'полную'):c.install('job','wrong')
    def test_install_does_not_accept_repeated_job(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);c.jobs['job']={'phase':'installing'}
            with self.assertRaisesRegex(core.WizardError,'подготовьте'):c.install('job','anything')
    def test_recovery_failure_does_not_loop_or_reboot_repeatedly(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);c.jobs['job']={'id':'job','phase':'installing','host':'192.168.1.20','adb':'adb','target':'0.377.1.17.4889504775.20261125.307'}
            adb=Mock();adb.shell.side_effect=lambda command: c.jobs['job']['target'].encode() if 'version_full' in command else b'0'
            with patch.object(c,'record'),patch.object(c,'assert_adb_identity'),patch.object(c,'recover',side_effect=core.WizardError('restore-failed')) as recover,patch.object(core,'ADB',return_value=adb),patch.object(core.time,'time',side_effect=[0,0,0,2000]),patch.object(core.time,'sleep'):
                with self.assertRaisesRegex(core.WizardError,'restore-failed'):c.resume('job')
                self.assertEqual(recover.call_count,1)

class StorageTests(unittest.TestCase):
    def test_archive_whitelist_excludes_working_files(self):
        self.assertTrue(core.archival_binary('/data/opt/quasar-bridge/upgrade082/previous/quasar-bridge'))
        self.assertTrue(core.archival_binary('/data/opt/quasar-bridge/listen-fix-backup-20261130/quasar-bridge'))
        for path in ['/data/opt/quasar-bridge/app/bin/quasar-bridge','/data/opt/quasar-bridge/config.json','/root/.ssh/authorized_keys','/data/opt/amnezia/awg','/data/opt/quasar-bridge/../app/bin/quasar-bridge','/data/opt/quasar-bridge/upgrade082/previous/quasar-bridge\n']:
            self.assertFalse(core.archival_binary(path),path)
    def upload(self,folder,physical=80,corrupt=False):
        local=Path(folder)/'ota';local.write_bytes(b'x'*128);d=core.Device({});d.client=Mock();stored=bytearray();commands=[];progress=[]
        def run(command):
            commands.append(command)
            if command=='df -k /data':return f'Filesystem 1K-blocks Used Available Use% Mounted\nfake 100 20 {physical-len(stored)//4096} 20% /data'.encode()
            if command.startswith('sha256sum'):return (('wrong' if corrupt else hashlib.sha256(stored).hexdigest())+' file').encode()
            return b''
        def execute(command,**kwargs):
            commands.append(command);stdin=Mock();stdin.write.side_effect=stored.extend;out=Mock();out.channel.recv_exit_status.return_value=0
            return stdin,out,Mock()
        d.run=run;d.client.exec_command.side_effect=execute
        return d,local,commands,progress
    def test_compressed_upload_can_exceed_initial_physical_free(self):
        with tempfile.TemporaryDirectory() as t:
            d,p,commands,progress=self.upload(t)
            # df is KiB: logical file is larger than initial free in this fixture.
            p.write_bytes(b'x'*(128*1024))
            with patch.object(core,'UPLOAD_CHUNK',32*1024),patch.object(core,'SPACE_RESERVE',16*1024):
                d.put_firmware(p,'/data/opt/pc-ota-'+('a'*32)+'/update.swu',lambda *args:progress.append(args))
            self.assertEqual(progress[-1][0],p.stat().st_size);self.assertTrue(any(c.startswith('mv ') for c in commands))
            self.assertFalse(any(c.startswith('rm ') for c in commands))
    def test_low_space_removes_only_partial_before_any_chunk(self):
        with tempfile.TemporaryDirectory() as t:
            d,p,commands,_=self.upload(t,physical=7)
            with patch.object(core,'SPACE_RESERVE',8192),self.assertRaises(core.WizardError):d.put_firmware(p,'/data/opt/pc-ota-'+('b'*32)+'/update.swu')
            self.assertFalse(any(c.startswith('cat >>') for c in commands));removed=[c for c in commands if c.startswith('rm ')]
            self.assertEqual(len(removed),1);self.assertTrue(removed[0].endswith('/update.swu.partial; sync'))
    def test_corrupt_upload_is_not_promoted(self):
        with tempfile.TemporaryDirectory() as t:
            d,p,commands,_=self.upload(t,corrupt=True)
            with patch.object(core,'SPACE_RESERVE',1024),self.assertRaisesRegex(core.WizardError,'SHA-256'):d.put_firmware(p,'/data/opt/pc-ota-'+('c'*32)+'/update.swu')
            self.assertFalse(any(c.startswith('mv ') for c in commands));self.assertTrue(any(c.startswith('rm ') for c in commands))
    def test_verified_cached_ota_reused_without_writes(self):
        with tempfile.TemporaryDirectory() as t:
            d,p,_,_=self.upload(t);d.run=Mock(side_effect=[(core.sha(p)+' file').encode(),b'header\nfake 10000 1 7168 1% /data'])
            d.put_firmware(p,'/data/opt/pc-ota-'+('d'*32)+'/update.swu');d.client.exec_command.assert_not_called()
            self.assertEqual(d.run.call_count,2)
    def test_archiving_blocked_during_firmware_recovery(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);c.jobs['job']={'host':'192.168.1.2','phase':'recovering'}
            with patch.object(c,'storage',side_effect=AssertionError('Must not inspect or delete')),self.assertRaisesRegex(core.WizardError,'восстановление'):c.archive_space('192.168.1.2')
    def test_archive_copy_verified_and_manifest_saved_before_delete(self):
        self.archive_scenario(False)
    def test_archive_corrupt_local_copy_never_deletes_remote(self):
        self.archive_scenario(True)
    def archive_scenario(self,corrupt):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);host='192.168.1.2';c.profiles[host]={};c.devices[host]={'device_id':'FIXTURE','firmware':'fixture'}
            path='/data/opt/quasar-bridge/upgrade082/previous/quasar-bridge';data=b'old binary';digest=hashlib.sha256(data).hexdigest()
            c.storage=Mock(return_value={'free_bytes':42,'candidates':[{'path':path,'bytes':len(data),'sha256':digest}]})
            d=Mock();d.identity.return_value={'device_id':'FIXTURE'};d.read.return_value=b'corrupt' if corrupt else data;deleted=[]
            def run(command):
                if '\nrm -f ' in command:
                    manifest=json.loads(next((Path(t)/'space-archives').glob('*/*/manifest.json')).read_text(encoding='utf-8'))
                    entry=manifest['files'][0];self.assertFalse(entry['removed'])
                    copy=next((Path(t)/'space-archives').glob('*/*/'+entry['local_file']));self.assertEqual(copy.read_bytes(),data)
                    self.assertIn('/proc/[0-9]*/exe',command);self.assertIn('test ! -L',command);self.assertIn(digest,command);deleted.append(path)
                return b'header\nfake 100 1 99 1% /data'
            d.run.side_effect=run
            with patch.object(core,'Device') as factory:
                factory.return_value.__enter__.return_value=d
                if corrupt:
                    with self.assertRaisesRegex(core.WizardError,'не совпала'):c.archive_space(host)
                    self.assertEqual(deleted,[])
                else:
                    c.archive_space(host);self.assertEqual(deleted,[path])
    def test_retry_still_requires_exact_confirmation(self):
        with tempfile.TemporaryDirectory() as t:
            c=core.Coordinator(t);c.jobs['job']={'phase':'upload_failed','target':'new'}
            with patch.object(core,'Device',side_effect=AssertionError('Device must not be opened')),self.assertRaisesRegex(core.WizardError,'полную'):c.install('job','wrong')

class HttpTests(unittest.TestCase):
    def setUp(self):
        from server import handler
        class App:
            token='test-secret-token';session_token='test-session-token'
            def __init__(self):self.codes=set()
            def issue_login(self):self.codes.add('fixture-login-code');return 'fixture-login-code'
            def login_url(self,port):return 'http://127.0.0.1:'+str(port)+'/login/'+self.issue_login()
            def consume_login(self,code):return code in self.codes and not self.codes.discard(code)
            def state(self):return {'devices':[]}
        self.app=App();self.app.codes.add('fixture-login-code');self.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),handler(self.app));threading.Thread(target=self.server.serve_forever,daemon=True).start();self.base=f'http://127.0.0.1:{self.server.server_port}'
    def tearDown(self):self.server.shutdown();self.server.server_close()
    def test_state_requires_token_or_session(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:urllib.request.urlopen(self.base+'/api/state')
        self.assertEqual(ctx.exception.code,403)
    def test_cross_origin_rejected_even_with_token(self):
        r=urllib.request.Request(self.base+'/api/state',headers={'X-Wizard-Token':'test-secret-token','Origin':'https://example.com'})
        with self.assertRaises(urllib.error.HTTPError):urllib.request.urlopen(r)
    def test_authenticated_state(self):
        r=urllib.request.Request(self.base+'/api/state',headers={'X-Wizard-Token':'test-secret-token'})
        with urllib.request.urlopen(r) as response:self.assertEqual(json.load(response),{'devices':[]})
    def login(self):
        import http.client
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=3);conn.request('GET','/login/fixture-login-code');response=conn.getresponse();body=response.read();headers=dict(response.getheaders());conn.close();return response.status,headers,body
    def test_login_code_sets_http_only_cookie_and_redirects_without_token(self):
        status,headers,body=self.login();self.assertEqual(status,303);self.assertEqual(headers['Location'],'/')
        cookie=headers['Set-Cookie'];self.assertIn('wizard_session=test-session-token',cookie);self.assertIn('HttpOnly',cookie);self.assertIn('SameSite=Strict',cookie)
        self.assertNotIn('test-secret-token',headers['Location']+body.decode())
        status2,_,_=self.login();self.assertEqual(status2,403)
    def test_root_requires_cookie_and_contains_no_token(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:urllib.request.urlopen(self.base+'/')
        self.assertEqual(ctx.exception.code,403)
        self.login()
        r=urllib.request.Request(self.base+'/',headers={'Cookie':'wizard_session=test-session-token'})
        with urllib.request.urlopen(r) as response:html=response.read().decode()
        self.assertIn('window.WIZARD_VERSION',html);self.assertNotIn('WIZARD_TOKEN',html);self.assertNotIn('test-secret-token',html);self.assertNotIn('test-session-token',html)
    def test_cookie_authenticates_state_and_rejects_other_cookie(self):
        r=urllib.request.Request(self.base+'/api/state',headers={'Cookie':'wizard_session=test-session-token'})
        with urllib.request.urlopen(r) as response:self.assertEqual(json.load(response),{'devices':[]})
        with self.assertRaises(urllib.error.HTTPError) as ctx:urllib.request.urlopen(urllib.request.Request(self.base+'/api/state',headers={'Cookie':'wizard_session=wrong'}))
        self.assertEqual(ctx.exception.code,403)

class RecoveryTests(unittest.TestCase):
    def test_parked_binary_returns_before_control_reboot_and_finishes_after_checks(self):
        with tempfile.TemporaryDirectory() as t:
            c,j,f,native,adb,device=self.scenario(t);j['bridge_parking']={'state':'parked'}
            def returned(*args,**kw):
                self.assertEqual(kw,{'adb':True,'start':False});self.assertTrue(any(x.args[0].startswith('sh ') for x in adb.shell.call_args_list));self.assertFalse(any('sync; reboot' in x.args[0] for x in adb.shell.call_args_list));j['bridge_parking']['state']='returned'
            with patch.object(core,'Device',device),patch.object(core.time,'sleep'),patch.object(c,'verify_providers',return_value=([{'provider':'fixture','answer':'ok'}],[])),patch('bridge_parking.restore',side_effect=returned) as restore:c.recover(j,adb)
            self.assertEqual(j['phase'],'complete');self.assertEqual(j['bridge_parking']['state'],'restored');self.assertEqual(restore.call_count,1)
    def test_parked_binary_transfer_failure_prevents_reboot(self):
        with tempfile.TemporaryDirectory() as t:
            c,j,f,native,adb,device=self.scenario(t);j['bridge_parking']={'state':'parked'}
            with patch('bridge_parking.restore',side_effect=core.WizardError('copy-failed')):
                with self.assertRaisesRegex(core.WizardError,'copy-failed'):c.recover(j,adb)
            self.assertFalse(any('sync; reboot' in x.args[0] for x in adb.shell.call_args_list))
    def test_provider_failure_is_a_warning_after_successful_recovery(self):
        with tempfile.TemporaryDirectory() as t:
            c,j,f,native,adb,device=self.scenario(t);j['bridge_parking']={'state':'parked'}
            def returned(*a,**kw):j['bridge_parking']['state']='returned'
            with patch.object(core,'Device',device),patch.object(core.time,'sleep'),patch.object(c,'verify_providers',return_value=([],[{'provider':'chatgpt','error':'provider'}])),patch('bridge_parking.restore',side_effect=returned):
                c.recover(j,adb)
            self.assertEqual(j['phase'],'complete');self.assertEqual(j['checks_failed'][0]['provider'],'chatgpt');self.assertEqual(j['bridge_parking']['state'],'restored');self.assertIn('chatgpt',j['message'])
    def test_resumed_verify_failed_job_finishes_without_reboot(self):
        with tempfile.TemporaryDirectory() as t:
            c,j,f,native,adb,device=self.scenario(t);j.update(phase='verify_failed',recovery_stage='/data/opt/x',verify_providers=['chatgpt'],bridge_present=True,method='native-ota');c.jobs[j['id']]=j;(f/'launch.disabled.json').write_bytes(b'{"nodes":[]}')
            with patch.object(core,'Device',device),patch.object(core.time,'sleep'),patch.object(c,'verify_providers',return_value=([],[{'provider':'chatgpt','error':'no subscription'}])):
                c.resume(j['id'])
            self.assertEqual(j['phase'],'complete');self.assertFalse(any('sync; reboot' in x.args[0] for x in adb.shell.call_args_list))
    def scenario(self,root,marker=True):
        c=core.Coordinator(root);job={'id':'offline-test','host':'192.168.1.20','device_id':'FIXTURE','platform':'yandexmini_2','before':'0.376.1.28.4868566943.20261118.306','target':'0.377.1.17.4889504775.20261125.307','bridge_sha256':'abc','created':0}
        folder=c.jobdir(job);folder.mkdir(parents=True);c.profiles[job['host']]={}
        old={'aliced':{'uniProxyUrl':'ws://127.0.0.1:8443/uni.ws','uniProxyQuicUrl':''}}
        for name,data in {'ssh.init':b'#!/bin/sh\nexit 0\n','bridge.init':b'#!/bin/sh\nexit 0\n','authorized_keys':b'fixture-key','ota.blocked.pub':b'fixture-public-key','bridge.config.json':b'{}','quasar.before.cfg':json.dumps(old).encode()}.items():(folder/name).write_bytes(data)
        native={'launch.json':json.dumps({'nodes':[{'tasks':[{'arg':['--updatesd']},{'arg':['--platformd']}]}]}).encode(),'quasar.cfg':json.dumps({'common':{'softwareVersion':job['target'],'newSetting':42},'aliced':{'uniProxyUrl':'cloud','keepNew':'yes'}}).encode(),'device_ota_update.sh':b'original new OTA script','ota_script.pub':b'new OEM key','apply_packed_ota':b'new native applier','version_full':job['target'].encode()}
        adb=Mock()
        def shell(command,**kwargs):
            if command.startswith('cat '):return native[command.rsplit('/',1)[-1]]
            if 'fw_printenv' in command:return b'0'
            if command.startswith('sh '):return b'RECOVERY_WRITTEN' if marker else b'failed'
            return b''
        adb.shell.side_effect=shell
        class FakeDevice:
            def __init__(self,*args):pass
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def identity(self):return {'firmware':job['target']}
            def run(self,cmd):return b'abc binary' if cmd.startswith('sha256sum') else b'Bridge healthy\nubi0:rootfs / ubifs (ro,relatime)'
            def read(self,path):return (folder/'launch.disabled.json').read_bytes() if path.endswith('launch.json') else b'{}'
        return c,job,folder,native,adb,FakeDevice
    def test_recover_preserves_fresh_configuration_and_originals(self):
        with tempfile.TemporaryDirectory() as t:
            c,j,f,native,adb,device=self.scenario(t)
            with patch.object(core,'Device',device),patch.object(core.time,'sleep'),patch.object(c,'verify_providers',return_value=([{'provider':'fixture','answer':'ok'}],[])):c.recover(j,adb)
            self.assertEqual(j['phase'],'complete');fresh=json.loads((f/'quasar.bridge.cfg').read_bytes());self.assertEqual(fresh['common']['newSetting'],42);self.assertEqual(fresh['aliced']['keepNew'],'yes');self.assertEqual((f/'native-new/ota_script.pub').read_bytes(),native['ota_script.pub'])
            self.assertNotIn(b'--updatesd',(f/'launch.disabled.json').read_bytes());self.assertIn(b'--platformd',(f/'launch.disabled.json').read_bytes())
            reboot_calls=[x for x in adb.shell.call_args_list if 'sync; reboot' in x.args[0]];self.assertEqual(len(reboot_calls),1)
    def test_missing_recovery_marker_does_not_reboot(self):
        with tempfile.TemporaryDirectory() as t:
            c,j,f,native,adb,device=self.scenario(t,False)
            with self.assertRaisesRegex(core.WizardError,'Восстановление не подтверждено'):c.recover(j,adb)
            self.assertFalse(any('sync; reboot' in x.args[0] for x in adb.shell.call_args_list))
if __name__=='__main__':unittest.main()
