import json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import setup_account as a
from core import WizardError

class AccountTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.account=a.SetupAccount(self.tmp.name)
    def device(self,**changes):return {'device_code':'private-device-code','user_code':'ABCD-EFGH','verification_url':'https://ya.ru/device','expires_in':300,'interval':1,**changes}
    def token(self):return {'access_token':'private-master-token','expires_in':3600}
    def test_login_keeps_secrets_out_of_public_state_and_file(self):
        responses=[self.device(),self.token(),{'access_token':'private-quasar-token','expires_in':300},{'login':'fixture-account'}]
        with patch.object(a,'request',side_effect=responses),patch.object(a,'protect',return_value='opaque-encrypted-box'),patch.object(a,'unprotect',return_value='private-master-token'),patch.object(self.account.cancel,'wait',return_value=False):self.account.login()
        public=json.dumps(self.account.public());stored=self.account.path.read_text()
        self.assertEqual(self.account.public()['status'],'authorized');self.assertEqual(self.account.public()['login'],'fixture-account')
        for secret in ['private-master-token','private-device-code','private-quasar-token']:
            self.assertNotIn(secret,public);self.assertNotIn(secret,stored)
        self.assertNotIn('user_code',self.account.public());self.assertNotIn('url',self.account.public())
    def test_login_cannot_redirect_user_to_other_service(self):
        with patch.object(a,'request',return_value=self.device(verification_url='https://evil.example/device')),self.assertRaises(WizardError):self.account.login()
        self.assertFalse(self.account.path.exists());self.assertEqual(self.account.public()['status'],'error')
    def test_cancel_does_not_exchange_or_store_token(self):
        with patch.object(a,'request',return_value=self.device()) as request,patch.object(self.account.cancel,'wait',return_value=True),self.assertRaises(WizardError):self.account.login()
        self.assertEqual(request.call_count,1);self.assertFalse(self.account.path.exists());self.assertNotIn('user_code',self.account.public())
    def test_pending_and_slow_down_are_polled(self):
        responses=[self.device(),{'error':'slow_down'},{'error':'authorization_pending'},self.token(),{'access_token':'other'},{'login':'fixture'}]
        with patch.object(a,'request',side_effect=responses),patch.object(a,'protect',return_value='opaque'),patch.object(a,'unprotect',return_value='master'),patch.object(self.account.cancel,'wait',return_value=False) as wait:self.account.login()
        self.assertEqual([call.args[0] for call in wait.call_args_list],[1,6,6]);self.assertTrue(self.account.public()['saved'])
    def test_fresh_code_is_not_persisted_or_exposed(self):
        self.account.saved={'token_protected':'opaque'}
        with patch.object(a,'unprotect',return_value='master'),patch.object(a,'request',return_value={'code':'fresh-private-code'}) as request:self.assertEqual(self.account.issue_code(),'fresh-private-code')
        self.assertEqual(request.call_args.args,(a.CODE,a.QUASAR,'master'));self.assertNotIn('fresh-private-code',json.dumps(self.account.public()));self.assertFalse(self.account.path.exists())
    def test_failed_code_request_never_uses_placeholder(self):
        self.account.saved={'token_protected':'opaque'}
        with patch.object(a,'unprotect',return_value='master'),patch.object(a,'request',return_value={'status':'error'}),self.assertRaises(WizardError):self.account.issue_code()
    def test_expired_token_requires_login(self):
        self.account.saved={'token_protected':'opaque','expires_at':time.time()-1}
        with patch.object(a,'request') as request,self.assertRaises(WizardError):self.account.issue_code()
        request.assert_not_called()
    def test_cloud_verification_requires_exact_fresh_network_evidence(self):
        record={'id':'FIXTURE','networkInfo':{'wifi_ssid':'Home','ip_addresses':['192.168.1.20'],'ts':101}}
        self.assertTrue(a.binding_matches(record,'FIXTURE','Home','192.168.1.20',100))
        for name,value in [('id','OTHER'),('ssid','Other'),('ip','192.168.1.21'),('time',102)]:
            args=['FIXTURE','Home','192.168.1.20',100];args[{'id':0,'ssid':1,'ip':2,'time':3}[name]]=value
            self.assertFalse(a.binding_matches(record,*args))
    def test_logout_only_removes_local_copy(self):
        self.account.path.write_text('{"token_protected":"opaque"}');self.account.saved={'token_protected':'opaque'}
        with patch.object(a,'request') as request:self.account.logout()
        request.assert_not_called();self.assertFalse(self.account.path.exists());self.assertFalse(self.account.public()['saved'])
    def test_request_rejects_non_allowlisted_url_without_network(self):
        with patch.object(a.urllib.request,'build_opener') as opener,self.assertRaises(WizardError):a.request('https://evil.example/',token='secret')
        opener.assert_not_called()
    def test_http_error_body_is_not_leaked(self):
        response=Mock();response.code=403;response.read.return_value=b'{"error":"private-token-must-not-leak"}';response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        with patch.object(a.urllib.request,'build_opener') as opener:
            opener.return_value.open.return_value=response
            with self.assertRaises(WizardError) as error:a.request(a.CODE,{},'secret')
        self.assertNotIn('private-token',str(error.exception));self.assertIn('403',str(error.exception))

    def test_expired_login_hides_code_and_can_be_started_again(self):
        responses=[self.device(),{'error':'expired_token'}]
        with patch.object(a,'request',side_effect=responses),patch.object(self.account.cancel,'wait',return_value=False):self.account.login()
        self.assertEqual(self.account.public()['status'],'expired');self.assertNotIn('user_code',self.account.public());self.assertNotIn('url',self.account.public());self.assertFalse(self.account.public()['saved'])
    def test_public_hides_code_at_expiry_even_before_next_poll(self):
        self.account.state={'status':'waiting_login','user_code':'OLD-CODE','url':'https://ya.ru/device','expires_at':time.time()-1}
        public=self.account.public();self.assertEqual(public['status'],'expired');self.assertNotIn('OLD-CODE',json.dumps(public));self.assertIn('новый код',public['message'])
    def test_saved_expired_account_is_not_marked_ready(self):
        self.account.saved={'token_protected':'opaque','expires_at':time.time()-1};self.account.state={'status':'authorized'}
        self.assertFalse(self.account.public()['saved']);self.assertEqual(self.account.public()['status'],'expired')
    def test_renewal_uses_new_device_code_without_polling_old_one(self):
        responses=[self.device(),self.device(device_code='new-private-device-code',user_code='NEW-CODE'),self.token(),{'access_token':'other'},{'login':'fixture'}]
        waits=0
        def tick(interval):
            nonlocal waits
            waits+=1
            if waits==1:self.account.request_new_code()
            return False
        with patch.object(a,'request',side_effect=responses) as request,patch.object(self.account.cancel,'wait',side_effect=tick),patch.object(a,'protect',return_value='opaque'),patch.object(a,'unprotect',return_value='master'):self.account.login()
        polls=[c for c in request.call_args_list if c.args[0]==a.TOKEN];self.assertEqual(len(polls),1);self.assertEqual(polls[0].args[1]['code'],'new-private-device-code');self.assertTrue(self.account.public()['saved'])
    def test_deadline_is_checked_after_wait_before_token_request(self):
        with patch.object(a,'request',return_value=self.device(expires_in=1)) as request,patch.object(a.time,'monotonic',side_effect=[100,100,102]),patch.object(self.account.cancel,'wait',return_value=False):self.account.login()
        self.assertEqual(request.call_count,1);self.assertEqual(self.account.public()['status'],'expired')

if __name__=='__main__':unittest.main()
