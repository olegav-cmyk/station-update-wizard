package main

import (
	"bytes"
	"encoding/binary"
	"net"
	"path/filepath"
	"testing"
	"time"
)

func query(name string, kind uint16) []byte {
	b := []byte{0x12, 0x34, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0}
	for _, label := range bytes.Split([]byte(name), []byte{'.'}) {
		b = append(b, byte(len(label)))
		b = append(b, label...)
	}
	b = append(b, 0, byte(kind>>8), byte(kind), 0, 1)
	return b
}
func TestPublicEndpoints(t *testing.T) {
	for _, s := range []string{"127.0.0.1", "0.0.0.0", "10.0.0.1", "192.168.1.1", "172.16.1.5", "169.254.1.1", "100.64.0.1", "192.0.2.123", "198.18.0.1", "224.0.0.1", "240.0.0.1", "::1"} {
		if publicIPv4(s) {
			t.Fatal("Local/reserved destination accepted", s)
		}
	}
	if !publicIPv4("8.8.8.8") {
		t.Fatal("Public IPv4 rejected")
	}
}
func TestPeerGatePinsOneMacAndRequiresLease(t *testing.T) {
	r := &Relay{cfg: Config{SessionID: "fixture"}, upstream: true, last: time.Now(), clients: []Client{{Mac: "aa:bb:cc:dd:ee:ff", IP: "192.168.43.2"}}}
	if !r.gate().Admitted {
		t.Fatal("Single client rejected")
	}
	r.clients = append(r.clients, Client{Mac: "11:22:33:44:55:66", IP: "192.168.43.3"})
	if r.gate().Admitted {
		t.Fatal("Two clients admitted")
	}
	r.clients = r.clients[1:]
	if r.gate().Admitted {
		t.Fatal("MAC changed")
	}
	r.clients = []Client{{Mac: "aa:bb:cc:dd:ee:ff", IP: "192.168.43.2"}}
	r.last = time.Now().Add(-13 * time.Second)
	if r.gate().Admitted {
		t.Fatal("Stale lease")
	}
	if time.Since(time.UnixMilli(int64(r.gate().At*1000))) < 12*time.Second {
		t.Fatal("Stale heartbeat timestamp rewritten as current")
	}
	r.last = time.Now()
	r.upstream = false
	if r.gate().Admitted {
		t.Fatal("Physical upstream allowed")
	}
}
func TestDNSProofAndPinnedRootOnly(t *testing.T) {
	dir := t.TempDir()
	r := &Relay{cfg: Config{RootFile: filepath.Join(dir, "root")}}
	b := r.dns(query("test.test", 1))
	if binary.BigEndian.Uint16(b[6:8]) != 1 || !bytes.Equal(b[len(b)-4:], net.ParseIP("192.0.2.123").To4()) {
		t.Fatal("Short proof DNS")
	}
	save(r.cfg.RootFile, Root{HTTP: 20001, HTTPS: 20002, Token: string(bytes.Repeat([]byte{'a'}, 64)), Domains: []string{"quasar.yandex.net"}})
	b = r.dns(query("quasar.yandex.net", 1))
	if !bytes.Equal(b[len(b)-4:], net.ParseIP("10.254.254.2").To4()) {
		t.Fatal("Root virtual destination")
	}
	b = r.dns(query("quasar.yandex.net", 28))
	if binary.BigEndian.Uint16(b[6:8]) != 0 {
		t.Fatal("AAAA leaks out of IPv4 tunnel")
	}
	for _, bad := range [][]byte{nil, {0, 1}, append(query("test.test", 1)[:12], 0xc0, 0x0c, 0, 1, 0, 1)} {
		if r.dns(bad) != nil {
			t.Fatal("Malformed DNS accepted")
		}
	}
}
func TestNTPUsesClientOrigin(t *testing.T) {
	req := make([]byte, 48)
	req[0] = 0x23
	copy(req[40:48], []byte("12345678"))
	reply := ntpAnswer(req)
	if len(reply) != 48 || reply[0]&7 != 4 || !bytes.Equal(reply[24:32], req[40:48]) {
		t.Fatal("Bad SNTP reply")
	}
	if ntpAnswer(req[:10]) != nil {
		t.Fatal("Short SNTP accepted")
	}
}
