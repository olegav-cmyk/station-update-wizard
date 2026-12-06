"""Synthetic GCH V6 protocol fixtures; no real router or credentials."""
import copy,hashlib,html,http.server,json,tempfile,threading,unittest,urllib.parse
from types import SimpleNamespace
from unittest.mock import Mock,patch
from core import WizardError
from pathlib import Path
from zte_legacy import LegacyZTE,TARGET,BASIC,DYNAMIC,DHCP_PAGE,STATUS_PAGE,transfer_values,session_token
from zte_router import ZTE,ZTEDNS

LOGIN='F680; createHiddenInput("Frm_Logintoken", "111"); createHiddenInput("Frm_Loginchecktoken", "222");'
NATIVE={k:'' for k in (*BASIC,*DYNAMIC)}
NATIVE.update(ETHIfNum='4',USBIfNum='0',WLANIfNum='8',Enable='1',BasicIPAddr='172.16.1.1',SubMask='255.255.255.0',AddressingType='Static',ViewName='IGD.LD1.HostCfg',LANDViewName='IGD.LD1',Configurable='1',ServerEnable='1',RelayEnable='0',MinAddress='172.16.1.2',MaxAddress='172.16.1.254',SubnetMask='255.255.255.0',DNSServer1='172.16.1.1',DNSServer2='8.8.8.8',DNSServer3='0.0.0.0',DomainName='lan',IPRouters='172.16.1.1',LeaseTime='86400',DnsServerSource='0')
def transfers(values):return ''.join("Transfer_meaning('"+k+"','"+v.replace('.','\\x2e')+"');\n" for k,v in values.items())
def dhcp_page(native=NATIVE,token='333'):
    return transfers(native)+transfers({'MACAddr0':'02:11:22:33:44:55','IPAddr0':'172.16.1.11','IF_ERRORSTR':'SUCC','IF_ERRORPARAM':'SUCC'})+'var session_token="'+token+'";'
def status(info=TARGET):
    fields={'Frm_ModelName':'F680','Frm_SerialNumber':'SYNTHETIC-FIXTURE','Frm_HardwareVer':info['hardware'],'Frm_SoftwareVer':info['firmware'],'Frm_BootVer':info['bootloader']}
    return ''.join('<td class="tdright" id="'+k+'">'+''.join('&#'+str(ord(c))+';' for c in v)+'</td>' for k,v in fields.items())
def client():
    return LegacyZTE({'address':'172.16.1.1','web_login':'owner','web_password_protected':'fixture'},Mock(),[SimpleNamespace(name='SID',value='fixture')])

class LegacyTests(unittest.TestCase):
    def test_protocol_autodetection_retains_existing_lua_route(self):
        c=ZTE({'address':'172.16.1.1'});c.send=Mock(return_value=LOGIN)
        with patch('zte_legacy.LegacyZTE.login',return_value='legacy') as login:self.assertEqual(c.login(),'legacy')
        login.assert_called_once_with(LOGIN);self.assertEqual(c.send.call_count,1)
    def test_login_uses_gch_random_digest_and_reads_exact_versions(self):
        c=client();c.send=Mock(side_effect=['accepted',status()])
        with patch('zte_legacy.unprotect',return_value='PRIVATE_PASSWORD'),patch('zte_legacy.secrets.randbelow',return_value=123):self.assertIs(c.login(LOGIN),c)
        form=urllib.parse.parse_qs(c.send.call_args_list[0].args[1].decode())
        self.assertEqual(form['Password'],[hashlib.sha256(b'PRIVATE_PASSWORD10000123').hexdigest()]);self.assertEqual(form['Username'],['owner']);self.assertEqual(form['Frm_Logintoken'],['111']);self.assertNotIn('PRIVATE_PASSWORD',str(c.send.call_args_list))
        self.assertEqual(c.info,TARGET);self.assertEqual(len(c.identity),64);self.assertEqual(c.send.call_args_list[1].args[0],STATUS_PAGE)
    def test_locked_login_and_missing_tokens_do_not_send_password(self):
        for page in [LOGIN+'Math.min(60, 50 + 60 - 51)',LOGIN.replace('Frm_Logintoken','other')]:
            with self.subTest(page=page),patch('zte_legacy.unprotect') as password:
                c=client();c.send=Mock()
                with self.assertRaises(WizardError):c.login(page)
                password.assert_not_called();c.send.assert_not_called()
    def test_wrong_login_cookie_or_firmware_cannot_reach_dhcp_writes(self):
        for wrong in ['cookie','version']:
            with self.subTest(wrong=wrong),patch('zte_legacy.unprotect',return_value='fixture'):
                c=client();c.cookies=[] if wrong=='cookie' else c.cookies;c.send=Mock(side_effect=['accepted',status({**TARGET,'firmware':'V6.0.10P2N99'})])
                with self.assertRaises(WizardError):c.login(LOGIN)
                self.assertFalse(any(call.args[0]==DHCP_PAGE for call in c.send.call_args_list))
    def test_transfer_decodes_ip_preserves_blank_dns_and_rejects_conflicts(self):
        values=transfer_values("Transfer_meaning('DNSServer2','');"+transfers(NATIVE))
        self.assertEqual(values,NATIVE)
        with self.assertRaisesRegex(WizardError,'Неоднозначные'):transfer_values(transfers({'ServerEnable':'1'})+transfers({'ServerEnable':'0'}))
    def test_full_snapshot_and_mac_lookup_preserve_existing_dns(self):
        c=client();c.send=Mock(return_value=dhcp_page());before=c.dhcp()
        self.assertEqual(before['native'],NATIVE);self.assertEqual(before['gateway'],'172.16.1.1');self.assertEqual(before['ignore'],'0')
        self.assertEqual(c.disabled(before)['native'],{**NATIVE,'ServerEnable':'0'});self.assertEqual(c.devices()[0]['ip'][0]['ip'],'172.16.1.11')
    def test_unknown_readonly_or_invalid_pool_schema_is_rejected(self):
        for change in [{'Configurable':'0'},{'MinAddress':'172.17.1.2'},{'MaxAddress':'172.16.1.0'},{'SubnetMask':'255.255.0.0'},{'BasicIPAddr':''}]:
            with self.subTest(change=change):
                c=client();c.send=Mock(return_value=dhcp_page({**NATIVE,**change}))
                with self.assertRaises(WizardError):c.dhcp()
    def test_write_fetches_fresh_token_and_changes_only_enable(self):
        c=client();c.send=Mock(return_value=dhcp_page());before=c.dhcp();target=c.disabled(before)
        c.read_dhcp=Mock(return_value=(before,dhcp_page(token='444'),{}));c.dhcp=Mock(return_value=target);c.send=Mock(return_value=transfers({'IF_ERRORSTR':'SUCC','IF_ERRORPARAM':'SUCC'}))
        c.write(target['native']);form=urllib.parse.parse_qs(c.send.call_args.args[1].decode(),keep_blank_values=True)
        self.assertEqual(form['_SESSION_TOKEN'],['444']);self.assertEqual(form['ServerEnable'],['0']);self.assertEqual(form['DNSServer1'],['172.16.1.1']);self.assertEqual(form['DNSServer2'],['8.8.8.8']);self.assertEqual(form['ViewName'],['NULL']);self.assertEqual(form['IF_ACTION'],['apply'])
    def test_external_change_or_bad_token_prevents_post(self):
        for case in ['changed','token']:
            with self.subTest(case=case):
                c=client();c.send=Mock(return_value=dhcp_page());before=c.dhcp();target=c.disabled(before)['native']
                current=copy.deepcopy(before)
                if case=='changed':current['native']['LeaseTime']='3600'
                c.read_dhcp=Mock(return_value=(current,dhcp_page() if case=='changed' else '',{}));c.send=Mock()
                with self.assertRaises(WizardError):c.write(target)
                c.send.assert_not_called()
    def test_negative_response_and_unconfirmed_readback_never_report_success(self):
        for case in ['error','readback']:
            with self.subTest(case=case):
                c=client();c.send=Mock(return_value=dhcp_page());before=c.dhcp();target=c.disabled(before)
                c.read_dhcp=Mock(return_value=(before,dhcp_page(),{}));c.dhcp=Mock(return_value=before)
                c.send=Mock(return_value=transfers({'IF_ERRORSTR':'FAIL' if case=='error' else 'SUCC','IF_ERRORPARAM':'SUCC'}))
                with self.assertRaises(WizardError):c.write(target['native'])
    def test_arbitrary_endpoints_and_partial_forms_are_denied(self):
        c=client()
        with self.assertRaises(WizardError):c.send('/factory_reset')
        with self.assertRaises(WizardError):c.write({'ServerEnable':'0'})
        c.http.open.assert_not_called()
    def test_loopback_http_login_disable_restore_roundtrip(self):
        native=copy.deepcopy(NATIVE);posts=[];token=[100]
        class Router(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def reply(self,text,cookie=False):
                data=text.encode();self.send_response(200)
                if cookie:self.send_header('Set-Cookie','SID=fixture; Path=/')
                self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_GET(self):
                if self.path=='/':return self.reply(LOGIN)
                if self.path==STATUS_PAGE:return self.reply(status())
                if self.path==DHCP_PAGE:token[0]+=1;return self.reply(dhcp_page(native,str(token[0])))
                self.send_error(404)
            def do_POST(self):
                form=urllib.parse.parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode(),keep_blank_values=True);posts.append((self.path,form))
                if self.path=='/':return self.reply('accepted',True)
                if self.path==DHCP_PAGE and form['_SESSION_TOKEN']==[str(token[0])]:
                    for key in native:
                        if form.get(key,['NULL'])[0]!='NULL':native[key]=form[key][0]
                    return self.reply(transfers({'IF_ERRORSTR':'SUCC','IF_ERRORPARAM':'SUCC'}))
                self.send_error(403)
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Router);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            c=ZTE({'address':'172.16.1.1','web_login':'owner','web_password_protected':'fixture'})
            from zte_legacy import LegacyZTE
            legacy=LegacyZTE(c.settings,c.http,c.cookies);legacy.base='http://127.0.0.1:'+str(server.server_port)
            with patch('zte_legacy.unprotect',return_value='fixture'):legacy.login(legacy.send('/'))
            before=legacy.dhcp();legacy.disable(before);self.assertEqual(legacy.dhcp(),legacy.disabled(before));legacy.restore(before);self.assertEqual(legacy.dhcp(),before);self.assertEqual(native,NATIVE)
            self.assertEqual([path for path,_ in posts],['/',DHCP_PAGE,DHCP_PAGE])
        finally:server.shutdown();server.server_close();thread.join(2)

class LegacyTransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);folder=Path(self.tmp.name);self.host='172.16.1.11'
        c=client();c.send=Mock(return_value=dhcp_page());self.before=c.dhcp();self.current=copy.deepcopy(self.before)
        self.client=Mock(identity='fixture-router',protocol='gch-v6',info=TARGET)
        self.client.dhcp.side_effect=lambda:copy.deepcopy(self.current);self.client.devices.return_value=[{'online':1,'mac':'02:11:22:33:44:55','ip':[{'ip':self.host}]}]
        self.client.disabled.side_effect=c.disabled
        self.client.disable.side_effect=lambda before:self.current.update(copy.deepcopy(c.disabled(before)))
        self.client.restore.side_effect=lambda before:self.current.update(copy.deepcopy(before))
        self.live={'listening':True,'helper_current':True,'dhcp_ready':True,'streaming':False}
        self.root={'directory':str(folder),'lan_ip':'172.16.1.5'}
        app=SimpleNamespace(private=folder,settings={'router':{'address':'172.16.1.1','type':'zte-stock'}},networks=[{'address':'172.16.1.5','cidr':'172.16.1.0/24'}],coordinator=SimpleNamespace(profiles={self.host:{}}),rooting=SimpleNamespace(sessions={self.host:self.root},public=lambda:{self.host:self.live}))
        self.manager=ZTEDNS(app);self.manager.connect=Mock(return_value=self.client)
        guard=patch('xiaomi_router.pc_address_stable',return_value=True);guard.start();self.addCleanup(guard.stop)
        self.manager.plan_helper(self.host)
    def test_plan_backup_apply_and_restore_preserve_original_dns(self):
        saved=json.loads(self.manager.path.read_text());self.assertEqual(saved[self.host]['before'],self.before);self.client.disable.assert_not_called()
        self.assertEqual(self.root['target_dhcp']['mac'],'02:11:22:33:44:55');self.assertEqual(self.manager.public()[self.host]['router_info'],TARGET)
        self.manager.consent.add(self.host);self.manager.apply(self.host)
        self.assertEqual(self.current['native']['ServerEnable'],'0');self.assertTrue(self.root['dhcp_enabled']);self.assertEqual(self.manager.sessions[self.host]['status'],'configured')
        self.manager.restore_if_active(self.host);self.assertEqual(self.current,self.before);self.assertFalse(self.root['dhcp_enabled']);self.assertEqual(self.manager.sessions[self.host]['status'],'restored')
    def test_not_ready_dhcp_or_no_consent_never_disables_router(self):
        with self.assertRaises(WizardError):self.manager.apply(self.host)
        self.manager.consent.add(self.host);self.live['dhcp_ready']=False
        with self.assertRaises(WizardError):self.manager.apply(self.host)
        self.client.disable.assert_not_called();self.assertEqual(self.current,self.before)
    def test_external_change_blocks_automatic_restore(self):
        self.manager.consent.add(self.host);self.manager.apply(self.host);self.current['native']['LeaseTime']='3600'
        with self.assertRaisesRegex(WizardError,'вне мастера'):self.manager.restore_if_active(self.host)
        self.client.restore.assert_not_called();self.assertEqual(self.manager.sessions[self.host]['status'],'restore_required')

if __name__=='__main__':unittest.main()
