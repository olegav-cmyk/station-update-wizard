import datetime
import tempfile
import time
import unittest
from pathlib import Path

import root_server
from core import WizardError

HOST = '192.168.1.20'
ID = 'FIXTURE'


class UpdateControlTests(unittest.TestCase):
    def test_update_control_payload(self):
        self.assertEqual(root_server.update_control_payload('/allow_update'), b'{"allow":true}')
        self.assertEqual(root_server.update_control_payload('/confirm_update?x=1'), b'true')
        self.assertIsNone(root_server.update_control_payload('/check_updates'))

    def test_allow_and_confirm_require_authorization(self):
        s = dict(station_ip=HOST, device_id=ID, platform='yandexmini_2', mode='normal', approved_factory='')
        for path in ('/allow_update', '/confirm_update'):
            s['approved_factory'] = ''
            self.assertEqual(root_server.request_policy(s, HOST, path), 'no-update')
            s['approved_factory'] = '0.17.1.32.1145264292.20211203.factory-3'
            self.assertEqual(root_server.request_policy(s, HOST, path), 'allow')
            self.assertEqual(root_server.request_policy(s, '192.168.1.21', path), 'deny')
            self.assertEqual(root_server.request_policy(s, HOST, path + '?device_id=OTHER'), 'deny')

    def test_rollback_allow_and_confirm_need_ack(self):
        s = dict(station_ip=HOST, device_id=ID, platform='yandexmicro', mode='rollback', version='0.369.1.46.test', rollback_ack=True)
        for path in ('/allow_update', '/confirm_update'):
            self.assertEqual(root_server.request_policy(s, HOST, path), 'allow')
            self.assertEqual(root_server.request_policy({**s, 'rollback_ack': False}, HOST, path), 'deny')
        s = dict(station_ip=HOST, device_id=ID, platform='cucumber', mode='adb-only', approved_factory='accidental')
        for path in ('/allow_update', '/confirm_update'):
            self.assertEqual(root_server.request_policy(s, HOST, path), 'no-update')


class NtpTests(unittest.TestCase):
    def test_ntp_reply_sets_server_time_and_copies_originate(self):
        request = bytearray(48)
        request[0] = (0 << 6) | (3 << 3) | 3
        request[2] = 6
        request[40:48] = b'CLIENTTX'
        now = 1798893039.5
        reply = root_server.ntp_reply(bytes(request), now=now)
        self.assertEqual(len(reply), 48)
        self.assertEqual(reply[0] & 7, 4)
        self.assertEqual((reply[0] >> 3) & 7, 3)
        self.assertEqual(reply[1], 1)
        self.assertEqual(reply[24:32], b'CLIENTTX')
        self.assertEqual(int.from_bytes(reply[40:44], 'big'), int(now) + 2208988800)
        self.assertEqual(int.from_bytes(reply[32:36], 'big'), int(now) + 2208988800)
        self.assertIsNone(root_server.ntp_reply(b'short'))
        self.assertIn(b'ntp.yantp.net', root_server.NTP_DNS_NAMES)
        self.assertIn(b'3.ru.pool.ntp.org', root_server.NTP_DNS_NAMES)


class ChainTests(unittest.TestCase):
    def test_self_signed_root_is_removed_from_chain(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        now = datetime.datetime.now(datetime.timezone.utc)
        root_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        root_name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'Test Root')])
        root = x509.CertificateBuilder().subject_name(root_name).issuer_name(root_name).public_key(root_key.public_key()).serial_number(1).not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1)).add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True).sign(root_key, hashes.SHA256())
        leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        leaf_name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'quasar.yandex.net')])
        leaf = x509.CertificateBuilder().subject_name(leaf_name).issuer_name(root_name).public_key(leaf_key.public_key()).serial_number(2).not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1)).sign(root_key, hashes.SHA256())
        pem = lambda cert: cert.public_bytes(serialization.Encoding.PEM)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'fullchain.pem'; dest = Path(tmp) / 'no-root.pem'
            src.write_bytes(pem(leaf) + pem(root))
            root_server.no_root_chain(src, dest)
            out = dest.read_bytes()
            self.assertIn(pem(leaf).strip(), out)
            self.assertNotIn(pem(root).strip(), out)
            self.assertEqual(out.count(b'BEGIN CERTIFICATE'), 1)
            root_only = Path(tmp) / 'root.pem'; root_only.write_bytes(pem(root))
            with self.assertRaises(WizardError):
                root_server.no_root_chain(root_only, Path(tmp) / 'empty.pem')
