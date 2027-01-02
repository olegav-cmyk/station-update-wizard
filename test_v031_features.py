import io
import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import core
import diagnostics_export
import root_server
import rooting
from initial_setup import CA_REJECTED_MESSAGE, InitialSetup, ca_rejected_message
from ota_format import validate_ota

HOST = "192.168.1.20"
PC = "192.168.1.10"
ID = "FIXTURE123"
TARGET = rooting.CATALOG["models"]["yandexmini_2"]["version"]


def cpio_entry(name, data=b""):
    raw_name = name.encode() + b"\0"
    fields = [0, 0o100644, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(raw_name), 0]
    head = b"070701" + b"".join(b"%08x" % x for x in fields)
    head += raw_name + b"\0" * (-(110 + len(raw_name)) % 4)
    return head + data + b"\0" * (-len(data) % 4)


class OtaFormatTests(unittest.TestCase):
    def test_valid_swupdate_cpio_and_corrupt_rejected(self):
        path = Path(tempfile.mkdtemp()) / "ota.zip"
        path.write_bytes(cpio_entry("sw-description", b"software={};") + cpio_entry("TRAILER!!!"))
        self.assertEqual(validate_ota(path), "swupdate-cpio")
        path.write_bytes(cpio_entry("sw-description", b"x")[:-5])
        with self.assertRaises(ValueError):
            validate_ota(path)

    def test_mirror_url_allowlist_and_image_urls(self):
        good = "https://github.com/Marker284/yse-firmware/releases/download/pool-2026/yandexmini_2__x.zip"
        self.assertEqual(core.mirror_url(good), good)
        self.assertEqual(core.mirror_url("https://dmca.cuddles.rs/yandex/mini2/x.zip"), "https://dmca.cuddles.rs/yandex/mini2/x.zip")
        with self.assertRaises(core.WizardError):
            core.mirror_url("https://evil.example/yandexmini_2.zip")
        urls = rooting.image_urls(rooting.CATALOG["models"]["yandexmini_2"])
        self.assertTrue(any("dmca.cuddles.rs" in u for u in urls))
        self.assertTrue(any("yandex.net" in u for u in urls))


class FactoryAckTests(unittest.TestCase):
    def test_unknown_factory_requires_explicit_ack(self):
        s = {"station_ip": HOST, "device_id": ID, "platform": "yandexmini_2", "version": TARGET,
             "approved_factory": "0.17.1.19.1084030837.20210925.factory-3.FACTORY", "factory_ack": False}
        url = "/check_updates?device_id=%s&platform=yandexmini_2&version=%s" % (ID, s["approved_factory"])
        self.assertEqual(root_server.request_policy(s, HOST, url), "no-update")
        s["factory_ack"] = True
        self.assertEqual(root_server.request_policy(s, HOST, url), "allow")

    def test_approve_unknown_sets_factory_ack_only_after_risk_confirmation(self):
        with tempfile.TemporaryDirectory() as t:
            app = Mock()
            app.private = Path(t)
            m = rooting.RootManager(app)
            factory = "0.17.1.19.1084030837.20210925.factory-3.FACTORY"
            s = {"station_ip": HOST, "device_id": ID, "platform": "yandexmini_2", "version": TARGET,
                 "directory": t, "phase": "running", "transport": "router"}
            m.sessions[HOST] = s
            m.public = Mock(return_value={HOST: {"listening": True, "helper_current": True}})
            core.save(Path(t) / "observed.json", {"factory": factory, "device_id": ID, "platform": "yandexmini_2"})
            with self.assertRaises(core.WizardError):
                m.approve(HOST, factory, TARGET, True)
            m.approve(HOST, factory, TARGET, True, True)
            saved = json.loads((Path(t) / "session.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["factory_ack"])
            self.assertEqual(saved["approved_factory"], factory)


class InitialSetupFeatureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        private = Path(self.tmp.name)
        adb = private / "adb.exe"
        adb.write_bytes(b"fixture")
        self.root = Mock()
        self.session = {"host": HOST, "device_id": ID, "platform": "yandexmini_2", "version": TARGET, "lan_ip": PC, "phase": "stopped"}
        self.root.sessions = {HOST: self.session}
        self.live = {"phase": "stopped", "listening": False, "helper_current": True, "factory": "factory"}
        self.root.public.side_effect = lambda: {HOST: dict(self.live)}
        self.router = Mock()
        self.router.sessions = {}
        self.app = SimpleNamespace(private=private, rooting=self.root, router_dns=self.router,
            networks=[{"address": PC, "cidr": "192.168.1.0/24", "physical": True}],
            settings={"adb": str(adb), "router": {"address": "192.168.1.1"}},
            coordinator=SimpleNamespace(profiles={HOST: {"host": HOST, "model_id": "YNDX-00021", "device_id": ID}}, devices={}),
            install_tools=Mock(), event=Mock(), refresh=Mock())
        self.flow = InitialSetup(self.app)

    def test_unknown_factory_requires_extra_ack_but_can_install(self):
        self.live.update(listening=True, factory="0.17.1.19.1084030837.20210925.factory-3.FACTORY", factory_supported=False)
        state = self.flow.public()[HOST]
        self.assertTrue(state["factory_unknown"])
        self.assertTrue(state["can_unknown_install"])
        self.assertFalse(state["can_install"])
        with patch.object(self.flow, "wait_and_finish") as wait:
            with self.assertRaises(core.WizardError):
                self.flow.install(HOST, self.live["factory"], TARGET, True)
            self.root.approve.assert_not_called()
            self.flow.install(HOST, self.live["factory"], TARGET, True, True)
            self.root.approve.assert_called_once_with(HOST, self.live["factory"], TARGET, True, True)
            wait.assert_called_once_with(HOST)

    def test_ca_rejected_message_and_existing_root_button(self):
        self.live.update(listening=True, helper_current=True, factory="", ca_rejected=True, adb_available=True, last_ingress_reason="TLSV1_ALERT_UNKNOWN_CA")
        state = self.flow.public()[HOST]
        self.assertTrue(state["ca_rejected"])
        self.assertIn("UNKNOWN_CA", state["install_reason"])
        self.assertTrue(state["can_existing_finish"])
        self.assertIn("IPv6", state["install_reason"])
        self.assertIn("часы", state["install_reason"].lower())

    def test_wait_aborts_immediately_on_ca_rejection(self):
        self.live.update(listening=True, streaming=False, ca_rejected=True, last_ingress_reason="TLSV1_ALERT_UNKNOWN_CA")
        with self.assertRaises(core.WizardError) as ctx:
            self.flow.wait_and_finish(HOST)
        self.assertIn("UNKNOWN_CA", str(ctx.exception))
        self.assertEqual(self.flow.plans[HOST]["phase"], "interrupted")
        self.assertEqual(self.flow.plans[HOST]["message"], ca_rejected_message("yandexmini_2"))

    def test_ca_rejected_message_guides_factory_reset_per_model(self):
        for model, platform, expected in [("YNDX-00021", "yandexmini_2", ("factory-3", "factory-4", ".299")), ("YNDX-00051", "yandexmidi", ("factory-4", "factory-6", ".295"))]:
            self.app.coordinator.profiles[HOST] = {"host": HOST, "model_id": model, "device_id": ID}
            self.live.update(listening=True, helper_current=True, factory="", ca_rejected=True, adb_available=False, last_ingress_reason="TLSV1_ALERT_UNKNOWN_CA")
            state = self.flow.public()[HOST]
            self.assertEqual(state["platform"], platform)
            for token in expected + ("UNKNOWN_CA", "диагностик", "не повторяйте"):
                self.assertIn(token, state["install_reason"])
            self.assertEqual(state["ca_reason"], state["install_reason"])
        self.assertEqual(ca_rejected_message("unknown"), CA_REJECTED_MESSAGE)

    def test_finish_existing_uses_already_available_adb_root(self):
        self.root.finish = Mock()
        fake_adb = Mock(); fake_adb.shell.return_value = b"0"
        with patch("initial_setup.ADB", return_value=fake_adb):
            self.flow.finish_existing(HOST)
        fake_adb.connect.assert_called_once_with(); self.root.finish.assert_called_once_with(HOST)
        self.app.refresh.assert_called_once_with([HOST])
        self.assertEqual(self.flow.plans[HOST]["phase"], "complete")
        fake_adb.shell.return_value = b"2000"
        self.plans_before = dict(self.flow.plans[HOST])
        with patch("initial_setup.ADB", return_value=fake_adb), self.assertRaises(core.WizardError):
            self.flow.finish_existing(HOST)


class DiagnosticsExportTests(unittest.TestCase):
    def test_zip_masks_secrets_and_contains_sections(self):
        with tempfile.TemporaryDirectory() as t:
            private = Path(t)
            (private / "diagnostics").mkdir()
            (private / "diagnostics" / "root-operation.PRIVATE.log").write_text(
                "password=hunter2secret\ntoken: abcdef1234567890\nAuthorization: Bearer xyzsecret12345\n", encoding="utf-8")
            (private / "root" / "abc").mkdir(parents=True)
            (private / "root" / "abc" / "observed.json").write_text(json.dumps({"last_ingress_reason": "TLSV1_ALERT_UNKNOWN_CA", "token": "tokensecret"}), encoding="utf-8")
            config = private / "config.json"
            config.write_text(json.dumps({"router": {"password_protected": "router-secret", "address": "192.168.0.1"}}), encoding="utf-8")
            app = SimpleNamespace(private=private, version="0.9.31", networks=[{"name": "Ethernet", "address": PC, "cidr": "192.168.1.0/24", "gateway": "192.168.1.1", "physical": True}],
                configuration=SimpleNamespace(path=config),
                rooting=SimpleNamespace(sessions={}, public=lambda: {HOST: {"last_ingress_reason": "TLSV1_ALERT_UNKNOWN_CA"}}),
                state=lambda: {"version": "0.9.31", "busy": False, "phone": {"sessions": {HOST: {"password": "phone-secret", "phase": "running"}}}, "root_sessions": {}})
            with patch.object(diagnostics_export.subprocess, "run", return_value=SimpleNamespace(stdout="IPv6 DNS Ethernet 2001:4860:4860::8888", stderr="")), \
                 patch.object(diagnostics_export.socket, "getaddrinfo", side_effect=OSError("offline")):
                data = diagnostics_export.build_zip(app)
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = z.namelist()
                self.assertIn("README.txt", names); self.assertIn("summary.json", names); self.assertIn("network.txt", names)
                self.assertIn("firmware.txt", names)
                blob = b"\n".join(z.read(n) for n in names).decode("utf-8")
            for secret in ("hunter2secret", "abcdef1234567890", "xyzsecret12345", "tokensecret", "router-secret", "phone-secret"):
                self.assertNotIn(secret, blob)
            self.assertIn("<скрыто>", blob)
            self.assertIn("UNKNOWN_CA", blob)
            self.assertIn("IPv6", blob)
