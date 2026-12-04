"""A new station must be discoverable and prepare DNS before it exposes ADB/SSH."""
import json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,MagicMock,patch
import core,inventory
from core import WizardError,mdns_record,scan_subnet
from openwrt_dns import OpenWrtDNS,station_mac_from_leases
from initial_setup import InitialSetup,CATALOG
from experimental import ExperimentalModels
HOST='192.168.1.20';PC='192.168.1.10';MAC='02:11:22:33:44:55';ID='FIXTURE-COLD'
LEASE='0 '+MAC+' '+HOST+' station *'
VALUES={'dns':{'.type':'dnsmasq'},'lan':{'.type':'dhcp','interface':'lan','ignore':'0'}}
LAN={'up':True,'ipv4-address':[{'address':'192.168.1.1','mask':24}]}

class DiscoveryTests(unittest.TestCase):
    def test_stock_glagol_port_discovers_station_with_adb_and_ssh_closed(self):
        def connect(address,timeout):
            if address==(HOST,1961):return MagicMock()
            raise ConnectionRefusedError()
        with patch('core.socket.create_connection',side_effect=connect) as tcp:
            found=scan_subnet(HOST+'/32')
        self.assertEqual([d['host'] for d in found],[HOST]);self.assertEqual(found[0]['source'],'TCP 1961')
        self.assertNotIn('device_id',found[0]);self.assertIn('идентификация',found[0]['name']);self.assertEqual(tcp.call_count,1)
    def test_existing_adb_only_station_still_discovered(self):
        def connect(address,timeout):
            if address[1]==5555:return MagicMock()
            raise ConnectionRefusedError()
        with patch('core.socket.create_connection',side_effect=connect):self.assertEqual(scan_subnet(HOST+'/32')[0]['source'],'TCP 5555')
    def test_no_open_port_does_not_invent_station(self):
        with patch('core.socket.create_connection',side_effect=OSError):self.assertEqual(scan_subnet(HOST+'/32'),[])
    def test_mdns_normalizes_property_names_without_adb(self):
        record=mdns_record(HOST,'station._yandexio._tcp.local.',{b'device_id':ID.encode(),b'MODEL_ID':b'yndx00020',b'platform':b'yandexmini_2',b'software_version':b'factory',b'name':b'Network station'})
        self.assertEqual(record['device_id'],ID);self.assertEqual(record['model_id'],'YNDX-00020');self.assertEqual(record['firmware'],'factory')
    def test_mdns_does_not_treat_friendly_model_name_or_bad_identity_as_verified_id(self):
        record=mdns_record(HOST,'station._yandexio._tcp.local.',{'model':'Station Mini','deviceId':'bad id with spaces'})
        self.assertEqual(record['model_id'],'');self.assertEqual(record['device_id'],'')

class LeaseTests(unittest.TestCase):
    def test_mac_comes_from_matching_router_lease_without_saved_profile(self):self.assertEqual(station_mac_from_leases(HOST,'',[LEASE]),MAC)
    def test_other_ip_is_not_used(self):
        with self.assertRaisesRegex(WizardError,'MAC этого IP'):station_mac_from_leases(HOST,'',[LEASE.replace(HOST,'192.168.1.21')])
    def test_conflicting_leases_are_rejected(self):
        with self.assertRaisesRegex(WizardError,'разные MAC'):station_mac_from_leases(HOST,'',[LEASE,LEASE.replace(MAC,'02:11:22:33:44:66')])
    def test_saved_mac_is_not_overridden(self):
        with self.assertRaisesRegex(WizardError,'другому MAC'):station_mac_from_leases(HOST,MAC,[LEASE.replace(MAC,'02:11:22:33:44:66')])
    def test_duplicates_of_same_lease_are_unambiguous(self):self.assertEqual(station_mac_from_leases(HOST,'',[LEASE,LEASE]),MAC)
    def test_known_mac_does_not_require_live_lease_after_reset(self):self.assertEqual(station_mac_from_leases(HOST,MAC,[]),MAC)
    def test_multicast_and_zero_mac_are_rejected(self):
        for invalid in ['01:11:22:33:44:55','00:00:00:00:00:00']:
            with self.subTest(mac=invalid),self.assertRaises(WizardError):station_mac_from_leases(HOST,'',[LEASE.replace(MAC,invalid)])

class ColdPreparationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);private=Path(self.tmp.name)
        self.live={'phase':'prepared','listening':False,'helper_current':True,'adb_available':False}
        rooting=Mock();rooting.sessions={HOST:{'host':HOST,'device_id':ID,'platform':'yandexmini_2','version':CATALOG['models']['yandexmini_2']['version'],'lan_ip':PC,'phase':'prepared'}};rooting.public.side_effect=lambda:{HOST:dict(self.live)}
        rooting.start.side_effect=lambda host:self.live.update(listening=True,phase='running')
        adb=private/'adb.exe';adb.write_bytes(b'fixture')
        self.app=SimpleNamespace(private=private,rooting=rooting,settings={'adb':str(adb),'router':{'address':'192.168.1.1','port':22,'lan_interface':'lan'}},networks=[{'address':PC,'cidr':'192.168.1.0/24','physical':True}],coordinator=SimpleNamespace(profiles={HOST:{'host':HOST,'device_id':ID,'model_id':'YNDX-00020'}},devices={HOST:{'root':None,'ssh_connected':False,'model_id':'YNDX-00020','platform':'yandexmini_2'}}),event=Mock(),refresh=Mock(),install_tools=Mock())
        self.dns=OpenWrtDNS(self.app);self.app.router_dns=self.dns
        self.router=Mock();self.router.fingerprint='fixture-router';self.router.config.side_effect=lambda name:VALUES if name=='dhcp' else {}
        self.router.run.side_effect=lambda cmd:json.dumps(LAN).encode() if cmd.startswith('ubus ') else LEASE.encode()
    def test_dns_inspection_without_device_mac_uses_only_router(self):
        with patch('openwrt_dns.Router') as router,patch('core.ADB') as adb,patch('core.Device') as device:
            router.return_value.__enter__.return_value=self.router;result=self.dns.inspect(HOST)
        self.assertEqual(result['mac'],MAC);self.assertEqual(result['changes'][0]['after']['ip'],HOST);adb.assert_not_called();device.assert_not_called()
    def test_checked_lease_is_pinned_for_subsequent_apply(self):
        with patch('openwrt_dns.Router') as router:
            router.return_value.__enter__.return_value=self.router;self.dns.check(HOST)
            self.router.run.side_effect=lambda cmd:json.dumps(LAN).encode() if cmd.startswith('ubus ') else LEASE.replace(MAC,'02:11:22:33:44:66').encode()
            with self.assertRaisesRegex(WizardError,'другому MAC'):self.dns.inspect(HOST)
    def test_preparation_and_factory_approval_do_not_require_prior_adb(self):
        flow=InitialSetup(self.app);self.app.router_dns=Mock()
        with patch('initial_setup.ADB') as adb:
            self.assertTrue(flow.public()[HOST]['can_prepare']);flow.prepare(HOST)
            self.live.update(factory='factory-fixture',factory_supported=True)
            self.assertTrue(flow.public()[HOST]['can_install']);adb.assert_not_called()
        self.app.rooting.finish.assert_not_called();self.app.rooting.approve.assert_not_called()
    def test_missing_lease_never_changes_router(self):
        self.router.run.side_effect=lambda cmd:json.dumps(LAN).encode() if cmd.startswith('ubus ') else b''
        with patch('openwrt_dns.Router') as router,patch('openwrt_dns.transaction') as write:
            router.return_value.__enter__.return_value=self.router
            with self.assertRaisesRegex(WizardError,'Включать ADB заранее не требуется'):self.dns.check(HOST)
            write.assert_not_called()
    def test_experimental_closed_adb_directs_to_preparation_without_write(self):
        self.app.coordinator.profiles[HOST].update(experimental_adapter='cucumber',experimental_consent=True)
        manager=ExperimentalModels(self.app)
        with patch.object(manager,'adb',side_effect=WizardError('connection refused')):
            with self.assertRaisesRegex(WizardError,'Подготовить ADB без прошивки'):manager.probe(HOST)
        self.assertEqual(manager.sessions[HOST]['phase'],'waiting_adb')

if __name__=='__main__':unittest.main()
