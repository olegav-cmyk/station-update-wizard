import copy,json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from core import WizardError
from openwrt_dns import plan,restore_plan,batch,OpenWrtDNS,section,transaction,verify_staged
from lifecycle import idle,RestartError

HOST='192.168.7.25';PC='192.168.7.10';MAC='02:11:22:33:44:55'
LAN={'up':True,'ipv4-address':[{'address':'192.168.7.1','mask':24}]}
VALUES={'cfg1':{'.type':'dnsmasq'},'lan':{'.type':'dhcp','interface':'lan'},'other':{'.type':'host','mac':'02:22:33:44:55:66','ip':'192.168.7.26'}}

class PlanTests(unittest.TestCase):
    def test_scoped_and_input_unchanged(self):
        original=copy.deepcopy(VALUES);changes=plan(VALUES,HOST,MAC,PC,LAN)
        self.assertEqual(VALUES,original);self.assertEqual(len(changes),2)
        self.assertEqual(changes[1]['after']['dhcp_option'],['6,'+PC])
        self.assertEqual(changes[0]['after']['mac'],MAC)
        self.assertNotIn('dhcp.lan',batch(changes,'uci'))
    def test_keep_existing_reservation_options(self):
        values=copy.deepcopy(VALUES);values['mine']={'.type':'host','.anonymous':False,'ip':HOST,'mac':[MAC],'tag':['old'],'leasetime':'12h','dns':'1'}
        c=plan(values,HOST,MAC,PC,LAN)[0]
        self.assertEqual(c['name'],'mine');self.assertEqual(c['after']['tag'][0],'old');self.assertEqual(c['after']['leasetime'],'12h');self.assertNotIn('.anonymous',c['before'])
    def test_conflicts(self):
        cases=[{'duplicate':{'.type':'host','mac':MAC,'ip':HOST},'duplicate2':{'.type':'host','mac':MAC}}, {'mine':{'.type':'host','mac':[MAC,'02:22:33:44:55:66']}}, {'mine':{'.type':'host','mac':MAC,'ip':'192.168.7.99'}}, {'mine':{'.type':'host','mac':MAC,'enable':'0'}}, {'collision':{'.type':'host','mac':'02:22:33:44:55:66','ip':HOST}}, {'more':{'.type':'dnsmasq'}}]
        for extra in cases:
            with self.subTest(extra=extra),self.assertRaises(WizardError):plan({**VALUES,**extra},HOST,MAC,PC,LAN)
    def test_bad_addresses_and_mac(self):
        for host,m in [(PC,MAC),('192.168.7.1',MAC),('192.168.8.25',MAC),('192.168.7.255',MAC),(HOST,'ff:ff:ff:ff:ff:ff'),(HOST,'00:00:00:00:00:00')]:
            with self.subTest(host=host,m=m),self.assertRaises(WizardError):plan(VALUES,host,m,PC,LAN)
    def test_conflicting_existing_tag(self):
        values={**VALUES,'mine':{'.type':'host','mac':MAC,'tag':'old'},'old':{'.type':'tag','dhcp_option':['6,192.168.7.99']}}
        with self.assertRaises(WizardError):plan(values,HOST,MAC,PC,LAN)
    def test_ipv6_dns_announcement_is_disabled_and_restored(self):
        values=copy.deepcopy(VALUES);values['lan'].update(ra='server',dhcpv6='server')
        original=copy.deepcopy(values);changes=plan(values,HOST,MAC,PC,LAN)
        self.assertEqual(values,original);self.assertEqual(len(changes),3)
        self.assertEqual(changes[2]['name'],'lan');self.assertEqual(changes[2]['after']['dns_service'],'0');self.assertEqual(changes[2]['after']['ra_dns'],'0')
        self.assertNotIn('dns_service',changes[2]['before']);self.assertNotIn('ra_dns',changes[2]['before'])
        current=copy.deepcopy(values)
        for change in changes:current[change['name']]=copy.deepcopy(change['after'])
        reverse=restore_plan(current,changes)
        self.assertEqual(reverse[2]['after'],original['lan'])
        self.assertIn('delete',batch(reverse,'uci'))
        self.assertIn('q delete',batch(reverse,'uci'))
        checked=verify_staged(changes,'uci -c /tmp/config -t /tmp/empty')
        self.assertIn("get dhcp.lan.dns_service)\" = 0",checked);self.assertIn("get dhcp.lan.ra_dns)\" = 0",checked)
    def test_ipv6_dns_already_disabled_or_disabled_services_adds_no_change(self):
        values=copy.deepcopy(VALUES);values['lan'].update(ra='server',dhcpv6='server',dns_service='0',ra_dns='0')
        self.assertEqual(len(plan(values,HOST,MAC,PC,LAN)),2)
        values=copy.deepcopy(VALUES);values['lan'].update(ra='disabled',dhcpv6='disabled')
        self.assertEqual(len(plan(values,HOST,MAC,PC,LAN)),2)
    def test_restore_preserves_unrelated_changes(self):
        c=plan(VALUES,HOST,MAC,PC,LAN);current=copy.deepcopy(VALUES)
        for x in c:current[x['name']]=copy.deepcopy(x['after'])
        current['other']['name']='changed outside wizard'
        reverse=restore_plan(current,c)
        self.assertEqual([x['after'] for x in reverse],[None,None]);self.assertEqual(current['other']['name'],'changed outside wizard')
        current[c[0]['name']]['ip']='192.168.7.90'
        with self.assertRaises(WizardError):restore_plan(current,c)
    def test_batch_quotes_and_lists(self):
        c=plan(VALUES,HOST,MAC,PC,LAN);c[0]['after']['name']="a'; touch /tmp/unwanted; '"
        script=batch(c,'uci -c /tmp/check -P /tmp/state')
        self.assertIn('add_list',script);self.assertIn("'\"'\"'",script)
        c[0]['after']['name']='line\nbreak'
        with self.assertRaises(WizardError):batch(c,'uci')
        c[0]['name']='bad;reboot'
        with self.assertRaises(WizardError):batch(c,'uci')

class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.observed={'listening':True,'streaming':False,'last_station_request':10}
        self.app=SimpleNamespace(private=Path(self.temp.name),rooting=SimpleNamespace(public=lambda:{HOST:self.observed}),settings={'router':{'address':'192.168.7.1','port':22}})
        self.m=OpenWrtDNS(self.app)
        self.info={'station_ip':HOST,'pc_ip':PC,'mac':MAC,'warnings':[],'changes':plan(VALUES,HOST,MAC,PC,LAN),'router_address':'192.168.7.1','router_port':22,'router_fingerprint':'abc'}
    def test_check_never_destroys_active_rollback(self):
        self.m.sessions[HOST]={**self.info,'status':'configured'}
        with patch.object(self.m,'inspect',return_value=self.info) as inspect,self.assertRaises(WizardError):self.m.check(HOST)
        inspect.assert_not_called();self.assertEqual(self.m.sessions[HOST]['changes'],self.info['changes'])
    def test_public_no_private_backups_or_router_secret(self):
        self.m.sessions[HOST]={**self.info,'status':'configured','applied_at':9,'directory':'private'}
        public=self.m.public()[HOST];self.assertTrue(public['request_observed'])
        self.assertNotIn('changes',public);self.assertNotIn('directory',public);self.assertNotIn('router_fingerprint',public)
        self.observed['last_station_request']=8;self.assertFalse(self.m.public()[HOST]['request_observed'])
    def test_apply_requires_observation(self):
        for change in [{'listening':False},{'streaming':True},{'approved_factory':'factory'}]:
            old=self.observed.copy();self.observed.update(change)
            with self.subTest(change=change),patch.object(self.m,'inspect') as inspect,self.assertRaises(WizardError):self.m.apply(HOST)
            inspect.assert_not_called();self.observed.clear();self.observed.update(old)
    def test_router_identity_must_match(self):
        for fp in ['changed','abc']:
            if fp=='changed':
                with self.assertRaises(WizardError):self.m.verify_router(SimpleNamespace(fingerprint=fp),self.info)
            else:self.m.verify_router(SimpleNamespace(fingerprint=fp),self.info)
    def test_apply_failure_persists_recovery_data(self):
        with patch.object(self.m,'inspect',return_value=self.info),patch('openwrt_dns.Router',side_effect=OSError('offline')),self.assertRaises(OSError):self.m.apply(HOST)
        stored=json.loads(self.m.path.read_text());self.assertEqual(stored[HOST]['status'],'restore_required');self.assertEqual(stored[HOST]['changes'],self.info['changes'])
    def test_restart_blocked_until_restore(self):
        with self.assertRaises(RestartError):idle({'busy':False,'router_dns':{HOST:{'status':'restore_required'}}})
    def test_stop_restores_before_stopping_helper(self):
        from rooting import RootManager
        folder=Path(self.temp.name);s={'directory':str(folder),'phase':'running'}
        m=object.__new__(RootManager);m.sessions={HOST:s};m.public=lambda:{HOST:{'streaming':False}};m.app=SimpleNamespace(router_dns=SimpleNamespace(restore_if_active=lambda h:(_ for _ in ()).throw(WizardError('router offline'))))
        with self.assertRaises(WizardError):m.stop(HOST)
        self.assertEqual(s['phase'],'running');self.assertFalse((folder/'stop.request').exists())
    def test_transaction_stages_and_guards_live_config(self):
        changes=self.info['changes'];calls=[]
        def run(command,**kwargs):
            calls.append(command)
            if command=='uci changes dhcp':return b''
            if command=='cat /etc/config/dhcp':return b'original config'
            if command.startswith('sh '):return b'DNS_CONFIG_APPLIED\n'
            return b''
        current={c['name']:c['after'] for c in changes}
        router=SimpleNamespace(run=run,write=lambda path,data:None,config=lambda name:current)
        folder=Path(self.temp.name)/'backup';transaction(router,changes,folder)
        script=(folder/'apply.sh').read_text()
        self.assertEqual((folder/'dhcp.before.PRIVATE').read_bytes(),b'original config')
        self.assertIn('trap finish EXIT',script);self.assertIn('sha256sum /etc/config/dhcp',script)
        self.assertIn('test -z "$(uci changes dhcp)"',script);self.assertIn('pidof dnsmasq',script)
        self.assertIn('/etc/init.d/odhcpd restart',script)
        self.assertNotIn(' -P ',script);self.assertIn('/overrides -t /tmp/station-wizard-dns-',script)
        self.assertIn('/verify get dhcp.sw_host_',script);self.assertIn('test ! -s ',script)
    def test_persisted_verification_precedes_live_copy(self):
        changes=self.info['changes'];checks=verify_staged(changes,'uci -c /tmp/config -t /tmp/empty')
        self.assertIn('/empty get dhcp.'+changes[0]['name']+'.mac',checks)
        self.assertIn(MAC,checks);self.assertIn('6,'+PC,checks)
        reverse=[{'name':c['name'],'before':c['after'],'after':None} for c in changes]
        self.assertIn('then exit 1; fi',verify_staged(reverse,'uci'))
    def test_restore_no_changes_if_already_restored(self):
        self.m.sessions[HOST]={**self.info,'status':'restore_required'}
        router=SimpleNamespace(fingerprint='abc',config=lambda name:VALUES)
        with patch('openwrt_dns.Router') as cls,patch('openwrt_dns.transaction') as write:
            cls.return_value.__enter__.return_value=router;self.m.restore_if_active(HOST);write.assert_not_called()
        self.assertEqual(self.m.sessions[HOST]['status'],'restored')
    def test_restart_observation_clears_flash_authorization(self):
        import rooting
        folder=Path(self.temp.name);(folder/'stop.request').touch()
        m=object.__new__(rooting.RootManager);m.sessions={HOST:{'directory':str(folder),'kit':str(folder/'kit'),'platform':'yandexmini_2','version':rooting.CATALOG['models']['yandexmini_2']['version'],'phase':'stopped','approved_factory':'previous'}};m.public=lambda:{HOST:{'listening':False}}
        def launch(*args,**kwargs):
            self.assertFalse((folder/'stop.request').exists());self.assertEqual(json.loads((folder/'session.json').read_text())['approved_factory'],'')
            (folder/'observed.json').write_text('{"listening":true}');return SimpleNamespace(returncode=0)
        with patch('rooting.sha',return_value=rooting.CATALOG['models']['yandexmini_2']['sha256']),patch('rooting.subprocess.run',side_effect=launch),patch.object(m,'wait_ready'):m.start(HOST)
        self.assertEqual(m.sessions[HOST]['phase'],'running');self.assertEqual(m.sessions[HOST]['approved_factory'],'')
    def test_restart_rejects_modified_image(self):
        import rooting
        folder=Path(self.temp.name);m=object.__new__(rooting.RootManager);m.sessions={HOST:{'directory':str(folder),'kit':str(folder),'platform':'yandexmini_2','version':'fixture','phase':'stopped'}};m.public=lambda:{}
        with patch('rooting.sha',return_value='bad'),patch('rooting.subprocess.run') as process,self.assertRaises(WizardError):m.start(HOST)
        process.assert_not_called()

if __name__=='__main__':unittest.main()
