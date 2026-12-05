import copy,json,socket,struct,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from core import WizardError
from target_dhcp import COOKIE,reply
from xiaomi_router import MiWiFi,XiaomiDNS,dhcp_settings,station_mac

PC='192.168.31.45';HOST='192.168.31.237';MAC='02:11:22:33:44:55'
CONFIG={'pc':PC,'host':HOST,'mac':MAC,'gateway':'192.168.31.1','mask':'255.255.255.0'}
INFO={'lanIp':[{'ip':'192.168.31.1'}],'start':5,'limit':245,'ignore':'0','leasetime':'12h'}
def packet(kind=1,hardware=MAC,options=b'',ciaddr='0.0.0.0'):
    head=bytearray(236);head[:3]=b'\x01\x01\x06';head[4:8]=b'abcd';head[12:16]=socket.inet_aton(ciaddr);head[28:34]=bytes.fromhex(hardware.replace(':',''))
    return bytes(head)+COOKIE+bytes([53,1,kind])+options+b'\xff'
def options(data):
    out={};i=240
    while data[i]!=255:
        k,n=data[i:i+2];out[k]=data[i+2:i+2+n];i+=2+n
    return out

class DhcpTests(unittest.TestCase):
    def runtime(self,enabled,kind=3,hardware=MAC):
        from target_dhcp import start
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'session.json';p.write_text(json.dumps({'target_dhcp':CONFIG,'dhcp_enabled':enabled}))
            sock=Mock();state={};worker={}
            def receive(*args):
                (Path(tmp)/'dhcp-stop.request').touch()
                return packet(kind,hardware=hardware,ciaddr=HOST),('0.0.0.0',68)
            sock.recvfrom.side_effect=receive
            def capture(**kwargs):worker.update(kwargs);return Mock()
            with patch('target_dhcp.socket.socket',return_value=sock),patch('target_dhcp.subprocess.run',return_value=SimpleNamespace(returncode=0,stdout='12')),patch('target_dhcp.threading.Thread',side_effect=capture):
                start(p,lambda **values:state.update(values));self.assertTrue(state['dhcp_ready']);worker['target']()
            self.assertFalse(state['dhcp_ready']);sock.close.assert_called_once();return sock,state
    def test_runtime_reserves_port_but_does_not_answer_before_router_disabled(self):
        sock,_=self.runtime(False);sock.sendto.assert_not_called()
    def test_runtime_uses_limited_broadcast_and_records_ack(self):
        sock,state=self.runtime(True);self.assertEqual(sock.sendto.call_args.args[1],('255.255.255.255',68));self.assertTrue(state['dhcp_ack'])
    def test_runtime_does_not_answer_other_macs_even_when_enabled(self):
        sock,_=self.runtime(True,hardware='02:22:33:44:55:66');sock.sendto.assert_not_called()
    def test_selected_discover_offers_pinned_ip_gateway_and_direct_dns(self):
        data=reply(packet(),CONFIG);o=options(data);self.assertEqual(o[53],b'\x02');self.assertEqual(data[4:8],b'abcd');self.assertEqual(data[16:20],socket.inet_aton(HOST));self.assertEqual(o[6],socket.inet_aton(PC));self.assertEqual(o[3],socket.inet_aton(CONFIG['gateway']));self.assertEqual(struct.unpack('!I',o[51])[0],120)
    def test_foreign_mac_is_never_answered(self):self.assertIsNone(reply(packet(hardware='02:22:33:44:55:66'),CONFIG))
    def test_selected_request_gets_ack(self):
        data=reply(packet(3,options=b'\x32\x04'+socket.inet_aton(HOST)+b'\x36\x04'+socket.inet_aton(PC)),CONFIG);self.assertEqual(options(data)[53],b'\x05')
    def test_request_for_another_server_is_ignored(self):self.assertIsNone(reply(packet(3,options=b'\x36\x04'+socket.inet_aton('192.168.31.1')),CONFIG))
    def test_wrong_requested_ip_is_ignored(self):self.assertIsNone(reply(packet(3,options=b'\x32\x04'+socket.inet_aton('192.168.31.99')),CONFIG))
    def test_renew_requires_pinned_ciaddr(self):
        self.assertIsNotNone(reply(packet(3,ciaddr=HOST),CONFIG));self.assertIsNone(reply(packet(3,ciaddr=PC),CONFIG))
    def test_release_decline_and_unknown_are_not_acknowledged(self):
        for kind in [2,4,5,6,7,255]:self.assertIsNone(reply(packet(kind),CONFIG))
    def test_relay_and_wrong_ethernet_type_are_rejected(self):
        for offset,value in [(1,2),(2,5),(24,1),(236,0)]:
            data=bytearray(packet());data[offset]=value;self.assertIsNone(reply(bytes(data),CONFIG))
    def test_malformed_duplicate_truncated_and_oversize_packets(self):
        for data in [b'',packet()[:239],packet(options=b'\x35\x01\x01'),packet(options=b'\x32\xff'),packet()+b'x'*4097]:self.assertIsNone(reply(data,CONFIG))
    def test_inform_preserves_address_and_has_no_new_lease(self):
        data=reply(packet(8,ciaddr=HOST),CONFIG);self.assertEqual(data[16:20],b'\0'*4);self.assertNotIn(51,options(data))

class XiaomiTests(unittest.TestCase):
    def test_tester_rd05_4a_gigabit_uses_sha256_login(self):
        client=MiWiFi({'address':'192.168.31.1','web_password_protected':'fixture'});calls=[]
        def request(path,data=None,raw=False):
            calls.append((path,data))
            if raw:return "key: 'public'; deviceId='02:00:00:00:00:01';"
            if path.endswith('init_info'):return {'hardware':'RD05','model':'xiaomi.router.rd05','displayName':'Xiaomi路由器4A千兆版','romversion':'1.0.34','newEncryptMode':1}
            return {'token':'a'*32}
        client.request=request
        with patch('xiaomi_router.unprotect',return_value='fixture'):client.login()
        self.assertEqual(len(calls[-1][1]['password']),64)
    def test_unknown_rd_model_is_not_accepted_by_similarity(self):
        client=MiWiFi({'address':'192.168.31.1'});client.request=Mock(side_effect=["key:'key';deviceId='id';",{'hardware':'RD05','model':'xiaomi.router.rd08'}])
        with self.assertRaises(WizardError):client.login()
    def test_web_password_is_encrypted_and_not_returned_or_exported(self):
        from configuration import Configuration
        config=object.__new__(Configuration);config.data={'router':{'address':'','port':22,'lan_interface':'lan'},'default_ssh':{'port':2222}}
        with patch('configuration.protect',return_value='dpapi:FIXTURE') as encrypt:config.merge({'router':{'type':'xiaomi-stock','web_password':'PRIVATE_PASS'}})
        encrypt.assert_called_once_with('PRIVATE_PASS');self.assertNotIn('PRIVATE_PASS',str(config.data));self.assertNotIn('dpapi:',str(config.public()));self.assertTrue(config.public()['router']['web_password_saved']);self.assertNotIn('web_password_saved',config.export()['router'])
    def test_xiaomi_consent_rejects_strings_and_false_before_router_changes(self):
        from router_dns import RouterDNS
        r=object.__new__(RouterDNS);r.app=SimpleNamespace(settings={'router':{'type':'xiaomi-stock'}});r.xiaomi=SimpleNamespace(consent=set());r.openwrt=Mock()
        for ack in [None,False,'true',1]:
            with self.assertRaises(WizardError):r.authorize(HOST,ack)
        self.assertEqual(r.xiaomi.consent,set());r.authorize(HOST,True);self.assertEqual(r.xiaomi.consent,{HOST})
    def test_read_dhcp_normalizes_hours_and_preserves_pool(self):
        self.assertEqual(dhcp_settings(INFO),{'gateway':'192.168.31.1','start':5,'end':249,'ignore':'0','leasetime':'720m'})
    def test_unsupported_dhcp_layout_is_rejected(self):
        for info in [{},{**INFO,'limit':500},{**INFO,'ignore':'9'},{**INFO,'leasetime':'7d'}]:
            with self.assertRaises(WizardError):dhcp_settings(info)
    def test_mac_only_from_matching_online_ip(self):
        row={'online':1,'mac':MAC,'ip':[{'ip':HOST}]};self.assertEqual(station_mac([row],HOST),MAC)
        for rows in [[],[{**row,'online':0}],[row,{**row,'mac':'02:22:33:44:55:66'}]]:
            with self.assertRaises(WizardError):station_mac(rows,HOST)
    def test_known_mac_mismatch_is_rejected(self):
        with self.assertRaises(WizardError):station_mac([{'online':1,'mac':MAC,'ip':[{'ip':HOST}]}],HOST,'02:22:33:44:55:66')
    def test_login_uses_challenge_and_no_plain_password_in_wire_data(self):
        client=MiWiFi({'address':'192.168.31.1','web_password_protected':'fixture'});calls=[]
        def request(path,data=None,raw=False):
            calls.append((path,data))
            if raw:return "key: 'public-key'; deviceId = '02:00:00:00:00:01';"
            if path.endswith('init_info'):return {'hardware':'R4AC','newEncryptMode':0}
            return {'token':'a'*32}
        client.request=request
        with patch('xiaomi_router.unprotect',return_value='PRIVATE_PASS'):client.login()
        self.assertNotIn('PRIVATE_PASS',str(calls));self.assertEqual(calls[-1][1]['username'],'admin');self.assertEqual(len(calls[-1][1]['password']),40)
    def test_unknown_hardware_blocks_login_before_credentials(self):
        client=MiWiFi({'address':'192.168.31.1'});client.request=Mock(side_effect=["key: 'key'; deviceId='id';",{'hardware':'RD08'}])
        with patch('xiaomi_router.unprotect') as password:
            with self.assertRaises(WizardError):client.login()
            password.assert_not_called()
    def test_http_redirect_is_never_followed(self):
        from xiaomi_router import NoRedirect
        self.assertIsNone(NoRedirect().redirect_request(None,None,302,'',{},'http://foreign/'))
    def test_login_page_cross_origin_redirect_is_rejected(self):
        import urllib.error
        client=MiWiFi({'address':'192.168.31.1'});client.opener=Mock()
        client.opener.open.side_effect=urllib.error.HTTPError(client.base,302,'redirect',{'Location':'http://foreign/cgi-bin/luci/web'},None)
        with self.assertRaisesRegex(WizardError,'другой адрес'):client.request('/cgi-bin/luci/web',raw=True)
        self.assertEqual(client.opener.open.call_count,1)
    def test_mutating_request_never_follows_redirects(self):
        import urllib.error
        client=MiWiFi({'address':'192.168.31.1'});client.opener=Mock()
        client.opener.open.side_effect=urllib.error.HTTPError(client.base,302,'redirect',{'Location':'/cgi-bin/luci/web'},None)
        with self.assertRaises(WizardError):client.request('/cgi-bin/luci/api/xqsystem/login',{'password':'PROOF'})
        self.assertEqual(client.opener.open.call_count,1)

class XiaomiTransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.folder=Path(self.tmp.name)
        self.live={'listening':True,'helper_current':True,'dhcp_ready':True,'streaming':False}
        root={'directory':self.tmp.name,'lan_ip':PC,'target_dhcp':CONFIG};self.root=root
        self.app=SimpleNamespace(private=self.folder,rooting=SimpleNamespace(sessions={HOST:root},public=lambda:{HOST:self.live}),settings={'router':{'type':'xiaomi-stock','address':'192.168.31.1'}})
        self.manager=XiaomiDNS(self.app);self.before=dhcp_settings(INFO);self.client=Mock();self.client.identity='router'
        self.manager.sessions[HOST]={'status':'ready','mac':MAC,'pc_ip':PC,'station_ip':HOST,'identity':'router','router_address':'192.168.31.1','before':copy.deepcopy(self.before)}
        self.client.dhcp.return_value=self.before
        self.client.disabled.side_effect=lambda before:{**before,'ignore':'1'}
        self.client.disable.side_effect=lambda before:self.client.api('xqnetwork/set_lan_dhcp',{'ignore':'1'})
        self.client.restore.side_effect=lambda before:self.client.api('xqnetwork/set_lan_dhcp',{k:v for k,v in before.items() if k!='gateway'})
        self.factory=patch('xiaomi_router.MiWiFi');f=self.factory.start();self.addCleanup(self.factory.stop);f.return_value.login.return_value=self.client
        self.manager.check=Mock()
    def test_no_consent_means_no_router_write(self):
        with self.assertRaises(WizardError):self.manager.apply(HOST)
        self.client.api.assert_not_called()
    def test_no_live_dhcp_means_no_router_write(self):
        self.manager.consent.add(HOST);self.live['dhcp_ready']=False
        with self.assertRaises(WizardError):self.manager.apply(HOST)
        self.client.api.assert_not_called()
    def test_dns_failure_is_explained_instead_of_blaming_udp67(self):
        self.manager.consent.add(HOST);self.live.update(listening=False,message='На ПК не отвечает DNS UDP 53')
        with self.assertRaisesRegex(WizardError,'DNS UDP 53'):self.manager.apply(HOST)
        self.client.api.assert_not_called()
    def test_old_helper_is_identified_before_any_router_write(self):
        self.manager.consent.add(HOST);self.live['helper_current']=False
        with self.assertRaisesRegex(WizardError,'версия локального сервера устарела'):self.manager.apply(HOST)
        self.client.api.assert_not_called()
    def test_disable_is_backed_up_and_enabled_only_after_confirmation(self):
        self.manager.consent.add(HOST);self.client.dhcp.side_effect=[self.before,{**self.before,'ignore':'1'}]
        def write(*args):
            self.assertEqual(json.loads(self.manager.path.read_text()) [HOST]['status'],'applying');self.assertFalse(self.root.get('dhcp_enabled',False));return {'code':0}
        self.client.api.side_effect=write;self.manager.apply(HOST)
        self.assertTrue(self.root['dhcp_enabled']);self.assertEqual(self.manager.sessions[HOST]['status'],'configured');self.client.api.assert_called_once_with('xqnetwork/set_lan_dhcp',{'ignore':'1'})
    def test_unconfirmed_disable_requires_restore_and_dhcp_stays_off(self):
        self.manager.consent.add(HOST)
        with self.assertRaises(WizardError):self.manager.apply(HOST)
        self.assertEqual(self.manager.sessions[HOST]['status'],'restore_required');self.assertFalse(self.root.get('dhcp_enabled',False))
    def test_restore_reenables_original_pool_without_wan_dns_changes(self):
        self.manager.sessions[HOST]['status']='configured';self.live['dhcp_ready']=False;self.client.dhcp.side_effect=[{**self.before,'ignore':'1'},self.before]
        self.manager.restore_if_active(HOST);self.assertEqual(self.manager.sessions[HOST]['status'],'restored')
        self.client.api.assert_called_once_with('xqnetwork/set_lan_dhcp',{'start':5,'end':249,'leasetime':'720m','ignore':'0'})
    def test_external_router_edit_blocks_restore(self):
        self.manager.sessions[HOST]['status']='configured';self.live['dhcp_ready']=False;self.client.dhcp.return_value={**self.before,'end':200}
        with self.assertRaises(WizardError):self.manager.restore_if_active(HOST)
        self.client.api.assert_not_called()
    def test_streaming_blocks_router_restore(self):
        self.manager.sessions[HOST]['status']='configured';self.live['streaming']=True
        with self.assertRaises(WizardError):self.manager.restore_if_active(HOST)
        self.client.api.assert_not_called()
    def test_restart_loads_pending_restoration_without_passwords_in_public(self):
        self.manager.sessions[HOST]['status']='restore_required';self.manager.persist();again=XiaomiDNS(self.app)
        self.assertEqual(again.public()[HOST]['status'],'restore_required');self.assertNotIn('before',again.public()[HOST]);self.assertNotIn('identity',again.public()[HOST])

if __name__=='__main__':unittest.main()
