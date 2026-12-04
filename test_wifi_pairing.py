import json,tempfile,unittest,wave,sys,types
from pathlib import Path
from unittest.mock import Mock,patch
import wifi_pairing as w
from core import WizardError

P={'host':'192.168.1.20','device_id':'FIXTURE123','model_id':'YNDX-00021','wifi_mac':'aa:bb:cc:dd:ee:ff'}

class WifiTests(unittest.TestCase):
    def setUp(self):
        socket_patch=patch.object(w.socket,'create_connection',side_effect=OSError());socket_patch.start();self.addCleanup(socket_patch.stop)
        arp_patch=patch.object(w,'neighbours',return_value=[]);arp_patch.start();self.addCleanup(arp_patch.stop)
    def test_known_acoustic_vector(self):
        frame=w.codec.build_frame(2,'YaRig','11111111','localpair0000000')
        self.assertEqual(frame.hex(),'02055961526967083131313131313131106c6f63616c7061697230303030303030a86a')
        self.assertEqual(w.codec.decode_for_test(w.codec.build_tones(frame)),frame)
    def test_wave_is_real_pcm_with_expected_length(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'code.wav';w.make_wave('YaRig','11111111',p,token='fixture-code-123')
            with wave.open(str(p)) as f:self.assertEqual((f.getnchannels(),f.getsampwidth(),f.getframerate(),f.getnframes()),(1,2,16000,113280))
    def test_byte_limits_validate_before_writing(self):
        for ssid,password in [('я'*17,'12345678'),('name','short'),('name','я'*32)]:
            with self.assertRaises(WizardError):w.make_wave(ssid,password,'must-not-write.wav')
    def test_audio_gain_and_preroll_are_bounded(self):
        for gain,preroll in [(1,2),(.05,2),(.5,5),(.5,-1)]:
            with self.assertRaises(WizardError):w.make_wave('Home','password','must-not-write.wav',gain,preroll)
    def test_unverified_lan_presence_does_not_skip_sound(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Mock();app.private=Path(tmp);app.coordinator.profiles={P['host']:P};m=w.WifiManager(app);m._account=Mock();m._account.issue_code.return_value='fixture-code-123';m._account.verify.return_value=True;audio=Mock(SND_FILENAME=1,SND_ASYNC=2);found={'host':P['host'],'evidence':'MAC ping only','ssid_verified':False}
            with patch.object(w,'observe',return_value=found),patch.dict(sys.modules,{'winsound':audio}):m.connect(P['host'],'Home','password','192.168.1.0/24')
            self.assertTrue(any(call.args[0] is not None for call in audio.PlaySound.call_args_list))
    def test_account_setup_uses_real_code_and_checks_cloud(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Mock();app.private=Path(tmp);app.coordinator.profiles={P['host']:P};m=w.WifiManager(app);m._account=Mock();m._account.issue_code.return_value='fixture-code-123';m._account.verify.return_value=True;m._account=Mock();m._account.issue_code.return_value='fresh-activation-code';m._account.verify.return_value=True;audio=Mock(SND_FILENAME=1,SND_ASYNC=2);found={'host':P['host'],'evidence':'exact MAC','ssid_verified':False}
            with patch.object(w,'observe',side_effect=[None,found]),patch.dict(sys.modules,{'winsound':audio}),patch.object(w,'make_wave') as wave:m.connect(P['host'],'Home','password','192.168.1.0/24',bind_account=True)
            self.assertEqual(wave.call_args.args[-1],'fresh-activation-code');self.assertTrue(m.public()[P['host']]['account_bound']);m._account.verify.assert_called_once();self.assertNotIn('fresh-activation-code',str(m.public()))
    def test_account_code_failure_does_not_play_lan_placeholder(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Mock();app.private=Path(tmp);app.coordinator.profiles={P['host']:P};m=w.WifiManager(app);m._account=Mock();m._account.issue_code.return_value='fixture-code-123';m._account.verify.return_value=True;m._account=Mock();m._account.issue_code.side_effect=WizardError('No code');audio=Mock(SND_FILENAME=1,SND_ASYNC=2)
            with patch.object(w,'observe',return_value=None),patch.dict(sys.modules,{'winsound':audio}),self.assertRaises(WizardError):m.connect(P['host'],'Home','password','192.168.1.0/24',bind_account=True)
            self.assertEqual(audio.PlaySound.call_args_list, [__import__('unittest.mock',fromlist=['call']).call(None,0)]);self.assertFalse(list(Path(tmp).rglob('*.wav')))
    def test_scan_is_private_bounded_ipv4(self):
        for subnet in ['0.0.0.0/0','8.8.8.0/24','192.168.0.0/16','::/120','bad']:
            with self.assertRaises(WizardError):w.network(subnet)
    def test_unknown_identity_cannot_be_probed(self):
        with patch.object(w,'Device') as d:
            with self.assertRaises(WizardError):w.observe({**P,'device_id':''},'Home','192.168.1.0/24')
            d.assert_not_called()
    def test_open_port_and_wrong_mdns_are_not_success(self):
        with patch.object(w,'Device',side_effect=OSError()),patch.object(w,'discover_mdns',return_value=[{'device_id':'OTHER','host':P['host']}]),patch.object(w,'neighbours',return_value=[]):
            self.assertIsNone(w.observe(P,'Home','192.168.1.0/24'))
    def test_exact_mdns_in_selected_network(self):
        with patch.object(w,'Device',side_effect=OSError()),patch.object(w,'discover_mdns',return_value=[{'device_id':P['device_id'],'host':'192.168.1.27'}]):
            found=w.observe(P,'Home','192.168.1.0/24');self.assertEqual(found['host'],'192.168.1.27');self.assertFalse(found['ssid_verified'])
    def test_matching_id_on_other_subnet_is_rejected(self):
        with patch.object(w,'Device',side_effect=OSError()),patch.object(w,'discover_mdns',return_value=[{'device_id':P['device_id'],'host':'192.168.2.27'}]),patch.object(w,'neighbours',return_value=[]):
            self.assertIsNone(w.observe(P,'Home','192.168.1.0/24'))
    def test_root_confirms_actual_ssid(self):
        with patch.object(w,'Device') as device:
            d=device.return_value.__enter__.return_value;d.identity.return_value={'device_id':P['device_id']};d.run.return_value=b'wpa_state=COMPLETED\nssid=Home\n'
            self.assertTrue(w.observe(P,'Home','192.168.1.0/24')['ssid_verified'])
    def test_known_wrong_ssid_is_not_hidden_by_mdns(self):
        with patch.object(w,'Device') as device,patch.object(w,'discover_mdns') as mdns:
            d=device.return_value.__enter__.return_value;d.identity.return_value={'device_id':P['device_id']};d.run.return_value=b'wpa_state=COMPLETED\nssid=Other\n'
            self.assertIsNone(w.observe(P,'Home','192.168.1.0/24'));mdns.assert_not_called()
    def test_already_connected_still_requires_real_code_for_acoustic_activation(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Mock();app.private=Path(tmp);app.coordinator.profiles={P['host']:P};m=w.WifiManager(app);m._account=Mock();m._account.issue_code.return_value='fixture-code-123';m._account.verify.return_value=True;audio=Mock(SND_FILENAME=1)
            with patch.object(w,'observe',return_value={'host':P['host'],'evidence':'fixture','ssid_verified':True}),patch.object(w,'make_wave') as encoder,patch.dict(sys.modules,{'winsound':audio}):m.connect(P['host'],'Home','password','192.168.1.0/24')
            encoder.assert_called_once();m._account.issue_code.assert_called_once();self.assertTrue(m.public()[P['host']]['account_bound']);self.assertNotIn('password',json.dumps(m.public()))
    def test_unconfirmed_check_never_marks_success(self):
        app=Mock();app.coordinator.profiles={P['host']:P};m=w.WifiManager(app);m._account=Mock();m._account.issue_code.return_value='fixture-code-123';m._account.verify.return_value=True
        with patch.object(w,'observe',return_value=None):m.check(P['host'],'Home','192.168.1.0/24')
        self.assertEqual(m.public()[P['host']]['status'],'not_found')
    def test_timeout_does_not_claim_connection_and_removes_credentials_wave(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Mock();app.private=Path(tmp);app.coordinator.profiles={P['host']:P};m=w.WifiManager(app);m._account=Mock();m._account.issue_code.return_value='fixture-code-123';m._account.verify.return_value=True;audio=Mock(SND_FILENAME=1,SND_ASYNC=2);clock=iter(range(0,1000,30))
            with patch.object(w,'observe',return_value=None),patch.dict(sys.modules,{'winsound':audio}),patch.object(w.time,'monotonic',side_effect=lambda:next(clock)),patch.object(w.time,'sleep'):
                with self.assertRaises(WizardError):m.connect(P['host'],'Home','password','192.168.1.0/24')
            self.assertEqual(m.public()[P['host']]['status'],'error');self.assertFalse(list(Path(tmp).rglob('*.wav')));audio.PlaySound.assert_called_with(None,0)
    def test_connection_requires_fresh_target_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Mock();app.private=Path(tmp);app.coordinator.profiles={P['host']:P};m=w.WifiManager(app);m._account=Mock();m._account.issue_code.return_value='fixture-code-123';m._account.verify.return_value=True;audio=Mock(SND_FILENAME=1,SND_ASYNC=2)
            found={'host':'192.168.1.29','evidence':'fresh exact device_id','ssid_verified':False}
            with patch.object(w,'observe',side_effect=[None,found]),patch.dict(sys.modules,{'winsound':audio}):m.connect(P['host'],'Home','password','192.168.1.0/24')
            self.assertEqual(m.public()[P['host']]['status'],'connected');self.assertEqual(m.public()[P['host']]['host'],found['host']);self.assertFalse(list(Path(tmp).rglob('*.wav')))
    def test_cancel_stops_audio_and_never_reports_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Mock();app.private=Path(tmp);app.coordinator.profiles={P['host']:P};m=w.WifiManager(app);m._account=Mock();m._account.issue_code.return_value='fixture-code-123';m._account.verify.return_value=True;audio=Mock(SND_FILENAME=1,SND_ASYNC=2)
            def event(*args):m.sessions[P['host']]['cancel']=True
            app.event.side_effect=event
            with patch.object(w,'observe',return_value=None),patch.dict(sys.modules,{'winsound':audio}):
                with self.assertRaises(WizardError):m.connect(P['host'],'Home','password','192.168.1.0/24')
            self.assertEqual(m.public()[P['host']]['status'],'error');self.assertFalse(list(Path(tmp).rglob('*.wav')));audio.PlaySound.assert_called_with(None,0)

    def test_elapsed_time_never_repeats_sound(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Mock();app.private=Path(tmp);app.coordinator.profiles={P['host']:P};m=w.WifiManager(app);m._account=Mock();m._account.issue_code.return_value='fixture-code-123';m._account.verify.return_value=True;audio=Mock(SND_FILENAME=1);found={'host':P['host'],'evidence':'MAC','ssid_verified':False}
            with patch.object(w,'observe',side_effect=[None,None,None,found]),patch.object(w.time,'monotonic',side_effect=[0,25,50,75,100,100,101]),patch.object(w.time,'sleep'),patch.dict(sys.modules,{'winsound':audio}):m.connect(P['host'],'Home','password','192.168.1.0/24')
            plays=[c for c in audio.PlaySound.call_args_list if c.args[0] is not None];self.assertEqual(len(plays),1);self.assertEqual(plays[0].args[1],1)
    def test_manual_repeat_during_account_wait_gets_fresh_code_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Mock();app.private=Path(tmp);app.coordinator.profiles={P['host']:P};m=w.WifiManager(app);m._account=Mock();m._account.issue_code.return_value='fixture-code-123';m._account.verify.return_value=True;m._account=Mock();m._account.issue_code.side_effect=['first-code','second-code'];audio=Mock(SND_FILENAME=1);found={'host':P['host'],'evidence':'MAC','ssid_verified':False}
            def verify(*args):
                if m.sessions[P['host']].get('attempts')==1:m.repeat(P['host']);return False
                return True
            m._account.verify.side_effect=verify
            with patch.object(w,'observe',return_value=found),patch.object(w.time,'sleep'),patch.object(w,'make_wave') as wave,patch.dict(sys.modules,{'winsound':audio}):m.connect(P['host'],'Home','password','192.168.1.0/24',bind_account=True)
            self.assertEqual([c.args[-1] for c in wave.call_args_list],['first-code','second-code']);self.assertEqual(len([c for c in audio.PlaySound.call_args_list if c.args[0] is not None]),2);self.assertNotIn('repeat',str(m.public()));self.assertTrue(m.public()[P['host']]['account_bound'])
    def test_repeat_refuses_sending_finished_and_duplicate_requests(self):
        m=w.WifiManager(Mock())
        for status in ['sending','connected','error']:
            m.sessions[P['host']]={'status':status}
            with self.assertRaises(WizardError):m.repeat(P['host'])
        m.sessions[P['host']]={'status':'waiting'};m.repeat(P['host'])
        with self.assertRaises(WizardError):m.repeat(P['host'])

    def test_startup_loss_leaves_lead_tone_and_complete_preamble(self):
        import array,math
        def energy(samples,frequency):
            real=sum(x*math.cos(2*math.pi*frequency*i/16000) for i,x in enumerate(samples));imag=sum(x*math.sin(2*math.pi*frequency*i/16000) for i,x in enumerate(samples));return real*real+imag*imag
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'code.wav';w.make_wave('YaRig','11111111',path,token='fixture-code-123')
            with wave.open(str(path)) as audio:samples=array.array('h',audio.readframes(audio.getnframes()))
            # Simulate losing the first second while the output device wakes up.
            retained=samples[16000:];lead=retained[:640];self.assertGreater(energy(lead,440),energy(lead,6192)*100)
            self.assertTrue(all(x==0 for x in retained[16000:20800]))
            header=retained[20800:21440];self.assertGreater(energy(header,6192),energy(header,440)*100)
            self.assertTrue(all(x==0 for x in retained[-4800:]))

    def test_sound_without_account_mode_is_rejected_before_generation(self):
        app=Mock();app.coordinator.profiles={P['host']:P};m=w.WifiManager(app)
        with patch.object(w,'make_wave') as encoder,self.assertRaisesRegex(WizardError,'без настоящего кода'):m.connect(P['host'],'Home','password','192.168.1.0/24',bind_account=False)
        encoder.assert_not_called();self.assertFalse(m.sessions)
    def test_encoder_rejects_missing_and_old_placeholder_codes(self):
        for code in [None,'',w.codec.DEFAULT_TOKEN]:
            with tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp)/'code.wav'
                with self.assertRaisesRegex(WizardError,'настоящий код'):w.make_wave('Home','password',path,token=code)
                self.assertFalse(path.exists())
    def test_factory_can_release_wait_without_claiming_cloud_account_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Mock();app.private=Path(tmp);app.coordinator.profiles={P['host']:P};app.rooting.public.return_value={P['host']:{'listening':True,'factory_supported':True,'device_id':P['device_id'],'last_station_request':200}}
            m=w.WifiManager(app);m._account=Mock();m._account.issue_code.return_value='real-issued-code';m._account.verify.return_value=False;audio=Mock(SND_FILENAME=1);found={'host':P['host'],'evidence':'MAC','ssid_verified':False}
            with patch.object(w,'observe',return_value=found),patch.object(w.time,'time',return_value=100),patch.object(w,'make_wave') as encoder,patch.dict(sys.modules,{'winsound':audio}):m.connect(P['host'],'Home','password','192.168.1.0/24')
            result=m.public()[P['host']];self.assertEqual(result['status'],'network_ready');self.assertFalse(result['account_bound']);self.assertTrue(result['real_code_sent']);self.assertEqual(encoder.call_args.args[-1],'real-issued-code')
    def test_factory_hint_must_be_fresh_and_for_exact_device(self):
        app=Mock();m=w.WifiManager(app)
        for device,stamp in [(P['device_id'],99),('OTHER',200)]:
            app.rooting.public.return_value={P['host']:{'listening':True,'factory_supported':True,'device_id':device,'last_station_request':stamp}}
            self.assertFalse(m.fresh_factory_request(P,100))

if __name__=='__main__':unittest.main()
