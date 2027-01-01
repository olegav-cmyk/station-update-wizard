"""One-click diagnostics ZIP for Station Update Wizard.

Collects sanitized logs, state, firmware metadata, DNS/port/IPv6 checks.
Tokens, passwords, keys and cookies are masked before they enter the archive.
"""

import io
import json
import os
import re
import socket
import struct
import subprocess
import time
import zipfile
from pathlib import Path

SECRET_KEYS = frozenset({"password", "password_protected", "web_password_protected", "token", "secret",
    "key", "api_key", "authorization", "cookie", "wifi_hash", "latitude", "longitude", "certificate",
    "access_token", "refresh_token", "private_key", "serial"})
SECRET_LINE = re.compile(r"(?i)(token|secret|password|authorization|cookie|wifi_hash|latitude|longitude|certificate|api_key|access_token|refresh_token|private_key)(\s*[\"']?\s*[:=]\s*[\"']?)([^\s\"',;}]+)")
PEM_BLOCK = re.compile(r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----", re.S)


def redact(text):
    text = PEM_BLOCK.sub("-----PRIVATE KEY <скрыто>-----", str(text or ""))
    text = re.sub(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{8,}", r"\1 <скрыто>", text)
    return SECRET_LINE.sub(lambda m: m.group(1) + m.group(2) + "<скрыто>", text)


def clean(value):
    if isinstance(value, dict):
        return {k: ("<скрыто>" if str(k).lower() in SECRET_KEYS else clean(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, str):
        return redact(value)
    return value


def _tail(path, limit=300_000):
    try:
        data = Path(path).read_bytes()
    except OSError:
        return ""
    if len(data) > limit:
        data = data[-limit:]
        text = data.decode("utf-8", errors="replace")
        return "[начало обрезано]\n" + text
    return data.decode("utf-8", errors="replace")


def _dns_name(data, offset):
    labels = []
    while offset < len(data):
        length = data[offset]
        if length == 0:
            return offset + 1
        if length & 0xC0 == 0xC0:
            return offset + 2
        offset += 1
        if offset + length > len(data):
            break
        labels.append(data[offset:offset + length].decode("ascii", errors="replace"))
        offset += length
    return offset


def dns_query(server, name, qtype, timeout=2.0):
    ident = int(time.time() * 1000) & 0xFFFF
    qname = b"".join(bytes([len(x)]) + x.encode("ascii") for x in name.rstrip(".").split(".")) + b"\0"
    packet = struct.pack("!HHHHHH", ident, 0x0100, 1, 0, 0, 0) + qname + struct.pack("!HH", qtype, 1)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto(packet, (server, 53))
        data, _ = sock.recvfrom(4096)
    if len(data) < 12 or struct.unpack("!H", data[:2])[0] != ident:
        raise OSError("Короткий или чужой DNS-ответ")
    _, flags, qd, an, _, _ = struct.unpack("!HHHHHH", data[:12])
    offset = 12
    for _ in range(qd):
        offset = _dns_name(data, offset) + 4
    out = []
    for _ in range(an):
        offset = _dns_name(data, offset)
        if offset + 10 > len(data):
            break
        rtype, rclass, ttl, rdlen = struct.unpack("!HHIH", data[offset:offset + 10])
        offset += 10
        rdata = data[offset:offset + rdlen]
        offset += rdlen
        if rtype == 1 and rdlen == 4:
            out.append(socket.inet_ntop(socket.AF_INET, rdata))
        elif rtype == 28 and rdlen == 16:
            out.append(socket.inet_ntop(socket.AF_INET6, rdata))
    return out


def network_report(app):
    lines = ["== IPv4-интерфейсы мастера =="]
    for item in getattr(app, "networks", []) or []:
        lines.append("- {name}: {address} {cidr} gateway={gateway} physical={physical}".format(**item))
    lines += ["", "== IPv6 / DNS =="]
    if os.name == "nt":
        script = ("$ErrorActionPreference='SilentlyContinue';"
                  "Get-NetIPAddress -AddressFamily IPv6 | Where-Object {$_.IPAddress -notlike 'fe80*'} | ForEach-Object {'IPv6 '+$_.InterfaceAlias+' '+$_.IPAddress+'/'+$_.PrefixLength};"
                  "Get-NetRoute -AddressFamily IPv6 -DestinationPrefix '::/0' | ForEach-Object {'IPv6 route '+$_.InterfaceAlias+' via '+$_.NextHop};"
                  "Get-DnsClientServerAddress -AddressFamily IPv6 | ForEach-Object {'IPv6 DNS '+$_.InterfaceAlias+' '+($_.ServerAddresses -join ',')}")
        try:
            result = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True,
                                    text=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
            lines.append(result.stdout.strip() or "(нет данных PowerShell)")
        except Exception as error:
            lines.append("PowerShell: " + type(error).__name__)
    else:
        try:
            lines.append((Path("/etc/resolv.conf").read_text(encoding="utf-8", errors="replace") or "").strip())
        except OSError:
            lines.append("resolv.conf недоступен")
    v6 = [line for line in lines if line.startswith("IPv6") and "fe80" not in line]
    warnings = []
    if v6:
        warnings.append("В сети есть IPv6/DNSv6: если роутер раздаёт свой DNS по RA, колонка может обойти ПК (отключите IPv6 DNS/RA или заблокируйте 2a02:6b8::/32).")
    lines += ["", "== DNS-проверки =="]
    try:
        a = sorted({x[4][0] for x in socket.getaddrinfo("quasar.yandex.net", None, socket.AF_INET, socket.SOCK_STREAM)})
        lines.append("системный DNS A quasar.yandex.net: " + ", ".join(a))
    except OSError as error:
        lines.append("системный DNS A: " + str(error))
    try:
        aaaa = sorted({x[4][0] for x in socket.getaddrinfo("quasar.yandex.net", None, socket.AF_INET6, socket.SOCK_STREAM)})
        lines.append("системный DNS AAAA quasar.yandex.net: " + (", ".join(aaaa) or "NODATA"))
        if aaaa:
            warnings.append("Системный DNS отдал AAAA для quasar.yandex.net: проверьте IPv6 DNS на роутере.")
    except OSError:
        lines.append("системный DNS AAAA quasar.yandex.net: NODATA")
    for host, info in (getattr(getattr(app, "rooting", None), "sessions", {}) or {}).items():
        lan = info.get("lan_ip")
        if not lan:
            continue
        for label, qtype in (("A", 1), ("AAAA", 28)):
            try:
                values = dns_query(lan, "quasar.yandex.net", qtype)
                lines.append("локальный DNS {lan} {label} quasar.yandex.net: {values}".format(lan=lan, label=label, values=", ".join(values) or "NODATA"))
                if qtype == 28 and values:
                    warnings.append("Локальный DNS отдал AAAA на " + lan + ": колонка может уйти в IPv6 мимо ПК.")
            except OSError as error:
                lines.append("локальный DNS {lan} {label}: {error}".format(lan=lan, label=label, error=type(error).__name__))
    if getattr(app, "rooting", None):
        try:
            if any(str(v.get("last_ingress_reason", "")).upper().find("UNKNOWN_CA") >= 0 for v in (app.rooting.public() or {}).values()):
                lines.append("TLS: зафиксирован TLSV1_ALERT_UNKNOWN_CA — прошивка не доверяет сертификату мастера. Проверьте часы колонки (factory после сброса) и при наличии Root ADB закрепите SSH без прошивки.")
        except Exception:
            pass
    lines += ["", "== Предупреждения =="] + (warnings or ["(нет)"])
    return "\n".join(lines) + "\n"


def firmware_report(app):
    lines = ["== Закреплённые образы vendor/root =="]
    try:
        from paths import PACKAGE
        from ota_format import validate_ota
        manifest = json.loads((PACKAGE / "vendor/root/manifest.json").read_text(encoding="utf-8"))
        for section in ("models", "rollback"):
            for key, item in (manifest.get(section) or {}).items():
                lines.append("- {sec}/{key}: version={ver} bytes={bytes} sha256={sha} mirrors={n}".format(
                    sec=section, key=key, ver=item.get("version"), bytes=item.get("bytes"),
                    sha=item.get("sha256"), n=len(item.get("mirrors") or [])))
    except Exception as error:
        lines.append("manifest: " + type(error).__name__)
    lines += ["", "== Скачанные/подготовленные образы =="]
    private = Path(getattr(app, "private", "")) if getattr(app, "private", None) else None
    if private and private.exists():
        for path in sorted(private.glob("root/*/kit/firmware/*/*.zip")):
            try:
                import hashlib
                digest = hashlib.sha256()
                with path.open("rb") as f:
                    for chunk in iter(lambda: f.read(1024 * 1024), b""):
                        digest.update(chunk)
                magic = path.read_bytes()[:8].hex()
                try:
                    from ota_format import validate_ota
                    fmt = validate_ota(path)
                except Exception as error:
                    fmt = "INVALID: " + str(error)[:120]
                lines.append("- {name}: {size} bytes sha256={sha} magic={magic} format={fmt}".format(
                    name=path.name, size=path.stat().st_size, sha=digest.hexdigest(), magic=magic, fmt=fmt))
            except OSError as error:
                lines.append("- {name}: ошибка чтения {error}".format(name=path.name, error=type(error).__name__))
    if len(lines) == 4:
        lines.append("(образов в кэше нет)")
    return "\n".join(lines) + "\n"


def _collect_logs(private):
    files = []
    if not private or not private.exists():
        return files
    patterns = ["diagnostics/*.log", "root/*/observed.json", "root/*/readiness.PRIVATE.json", "root/*/session.json",
                "root/*/startup.PRIVATE.log", "root/*/server.PRIVATE.log", "root/*/phone-root.PRIVATE.log",
                "root/*/phone-listeners.PRIVATE.json", "root/*/kit/log/*.log", "phone/*/*.log",
                "phone/*/relay.PRIVATE.log", "initial-setup.json", "station-operations.json"]
    seen = set()
    for pattern in patterns:
        for path in sorted(private.glob(pattern)):
            if path.is_file() and path not in seen:
                seen.add(path)
                files.append(path)
    return files


def build_zip(app):
    private = Path(app.private) if getattr(app, "private", None) else None
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        info = ["Station Update Wizard diagnostics", "time=" + time.strftime("%Y-%m-%d %H:%M:%S"),
                "version=" + str(getattr(app, "version", "")), "os=" + os.name,
                "Токены, пароли, ключи и cookies замаскированы. Проверьте файлы перед публикацией: IP, имена и device_id могут остаться."]
        archive.writestr("README.txt", "\n".join(info) + "\n")
        summary = {}
        if hasattr(app, "state"):
            try:
                state = app.state()
                summary = {"version": state.get("version"), "busy": state.get("busy"), "operation": state.get("operation"),
                           "error": state.get("error"), "notice": state.get("notice"), "warning": state.get("warning"),
                           "networks": state.get("networks"), "initial_setup": state.get("initial_setup"),
                           "root_sessions": state.get("root_sessions"), "phone": state.get("phone"),
                           "router_dns": state.get("router_dns"), "station_operations": state.get("station_operations"),
                           "settings": state.get("settings")}
            except Exception as error:
                summary = {"state_error": type(error).__name__}
        if hasattr(app, "configuration") and getattr(app.configuration, "path", None):
            try:
                summary["config"] = json.loads(Path(app.configuration.path).read_text(encoding="utf-8"))
            except Exception:
                pass
        archive.writestr("summary.json", json.dumps(clean(summary), ensure_ascii=False, indent=2))
        archive.writestr("network.txt", redact(network_report(app)))
        archive.writestr("firmware.txt", redact(firmware_report(app)))
        for path in _collect_logs(private):
            try:
                rel = path.relative_to(private).as_posix()
            except ValueError:
                rel = path.name
            archive.writestr("logs/" + rel, redact(_tail(path)))
    return buffer.getvalue()
