# Tested userspace AmneziaWG proxy

This is the previously tested Linux ARM64 custom userspace proxy (Go 1.27.4),
not a claim to be the latest official AmneziaWG release. The package contains no
VPN configuration or private keys. Existing proxy-config.json, service script,
disabled-by-owner and process state are retained during update.

Module: github.com/amnezia-vpn/amneziawg-go/v3/cmd/codex-vpnproxy.
Dependency copyrights/licenses: LICENSE-AmneziaWG (WireGuard/AmneziaWG), LICENSE-Go
(golang.org/x modules), LICENSE-btree, LICENSE-gvisor.
Dependencies: google/btree v1.1.3, x/crypto v0.42.0, x/net v0.44.0,
x/sys v0.36.0, x/time v0.9.0, gvisor 1f7806d17489.
