import copy,hashlib,html,json,unittest,tempfile
from pathlib import Path
from unittest.mock import Mock,patch
from Crypto.PublicKey import RSA
from Crypto.Cipher import PKCS1_v1_5
from core import WizardError
from zte_router import ZTE,ZTEDNS,DHCP,FIELDS,instances
from xiaomi_router import XiaomiDNS

NATIVE={'ServerEnable':'1','IPAddr':'192.168.1.1','SubnetMask':'255.255.255.0','SubMask':'255.255.255.0','MinAddress':'192.168.1.2','MaxAddress':'192.168.1.254','DNSServer1':'192.168.1.1','DNSServer2':'','DnsServerSource':'0','LeaseTime':'86400','_InstID':'IGD'}
def xml(row):return '<root><Instance>'+''.join('<ParaName>'+k+'</ParaName><ParaValue>'+html.escape(v)+'</ParaValue>' for k,v in row.items())+'</Instance></root>'

class ZteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.key=RSA.generate(1024)
    def client(self):return ZTE({'address':'192.168.1.1','web_login':'owner','web_password_protected':'fixture'})
    def test_xml_multiple_instances_and_namespaces(self):
        self.assertEqual(instances(xml(NATIVE)),[NATIVE]);self.assertEqual(instances('<root/>'),[])
    def test_dhcp_snapshot_retains_all_original_fields_and_dns(self):
        c=self.client();c.send=Mock();c.rows=Mock(return_value=[NATIVE,{'Ipv4DnsOrigin':'0'}]);before=c.dhcp();disabled=c.disabled(before)
        self.assertEqual(before['native'],NATIVE);self.assertEqual(disabled['native'],{**NATIVE,'ServerEnable':'0'});self.assertEqual(disabled['ignore'],'1');self.assertEqual(before['ignore'],'0')
    def test_ambiguous_or_unknown_schema_is_rejected(self):
        c=self.client();c.send=Mock()
        for rows in [[],[NATIVE,NATIVE],[{'ServerEnable':'1'}]]:
            c.rows=Mock(return_value=rows)
            with self.assertRaises(WizardError):c.dhcp()
    def test_login_hash_and_form_signature_use_rotating_token(self):
        c=self.client();calls=[];page='F680; var pubKey = '+json.dumps(self.key.public_key().export_key().decode())+'; var _sessionTmpToken="rotated";'
        responses=iter(['<title>&#70;&#54;&#56;&#48;</title>',json.dumps({'sess_token':'entry','lockingTime':0}),'<nonce>salt</nonce>',json.dumps({'login_need_refresh':True,'sess_token':'login'}),page])
        def send(path,data=None,extra=None):calls.append((path,data,extra));return next(responses)
        c.send=send
        with patch('zte_router.unprotect',return_value='PRIVATE_PASS'):c.login()
        from urllib.parse import parse_qs
        params=parse_qs(calls[3][1].decode());self.assertEqual(params['Password'],[hashlib.sha256(b'PRIVATE_PASSsalt').hexdigest()]);self.assertNotIn('PRIVATE_PASS',str(calls));self.assertEqual(params['Username'],['owner'])
        c.token='rotated';sent=[]
        c.send=lambda path,data=None,extra=None:(sent.append((path,data,extra)) or '<root><IF_ERRORSTR>SUCC</IF_ERRORSTR></root>')
        c.write(NATIVE);body=sent[0][1]
        import base64
        decoded=PKCS1_v1_5.new(self.key).decrypt(base64.b64decode(sent[0][2]['Check']),b'bad')
        self.assertEqual(decoded,hashlib.sha256(body).hexdigest().encode());self.assertIn(b'_sessionTOKEN=rotated',body)
    def test_locked_account_does_not_send_password(self):
        c=self.client();c.send=Mock(side_effect=['F680',json.dumps({'lockingTime':10})])
        with patch('zte_router.unprotect') as password:
            with self.assertRaises(WizardError):c.login()
            password.assert_not_called();self.assertEqual(c.send.call_count,2)
    def test_other_models_rejected_before_login(self):
        c=self.client();c.send=Mock(return_value='F660')
        with self.assertRaises(WizardError):c.login()
        self.assertEqual(c.send.call_count,1)
    def test_unknown_endpoint_cannot_be_used(self):
        c=self.client();c.http=Mock()
        with self.assertRaises(WizardError):c.send('/factory_reset')
        c.http.open.assert_not_called()
    def test_only_exact_dhcp_form_can_be_signed(self):
        c=self.client();c.send=Mock()
        with self.assertRaises(WizardError):c.write({**NATIVE,'MacFilterEnable':'1'})
        c.send.assert_not_called()
    def test_failed_write_is_not_success(self):
        c=self.client();c.key=self.key;c.send=Mock(return_value='<root><IF_ERRORSTR>FAIL</IF_ERRORSTR></root>')
        with self.assertRaises(WizardError):c.write(NATIVE)
    def test_zte_state_is_separate_from_xiaomi(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            app=SimpleNamespace(private=Path(tmp));x=XiaomiDNS(app);z=ZTEDNS(app)
            self.assertNotEqual(x.path,z.path);self.assertEqual(z.mode,'zte-stock')
    def test_facade_prepares_and_restores_correct_adapter(self):
        from router_dns import RouterDNS
        from types import SimpleNamespace
        r=object.__new__(RouterDNS);r.app=SimpleNamespace(settings={'router':{'type':'zte-stock'}});r.xiaomi=Mock();r.openwrt=Mock();r.zte=Mock()
        r.plan_helper('host');r.zte.plan_helper.assert_called_once_with('host');r.xiaomi.plan_helper.assert_not_called()
        r.xiaomi.sessions={};r.zte.sessions={'host':{'status':'configured'}};r.app.settings['router']['type']='openwrt';r.restore_if_active('host');r.zte.restore_if_active.assert_called_once_with('host');r.openwrt.restore_if_active.assert_not_called()

if __name__=='__main__':unittest.main()
