package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"gvisor.dev/gvisor/pkg/buffer"
	"gvisor.dev/gvisor/pkg/tcpip"
	"gvisor.dev/gvisor/pkg/tcpip/adapters/gonet"
	"gvisor.dev/gvisor/pkg/tcpip/header"
	"gvisor.dev/gvisor/pkg/tcpip/link/channel"
	"gvisor.dev/gvisor/pkg/tcpip/network/ipv4"
	"gvisor.dev/gvisor/pkg/tcpip/stack"
	"gvisor.dev/gvisor/pkg/tcpip/transport/tcp"
	"io"
	"net"
	"net/http"
	"path/filepath"
	"testing"
	"time"
)

// Exercise the real forwarder lifecycle. A completed ForwarderRequest no longer
// owns its segment, so querying its ID later in a goroutine panics.
func TestForwarderCompletesAndServesHTTP(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
	defer cancel()
	makeStack := func(ip string) (*stack.Stack, *channel.Endpoint) {
		s := stack.New(stack.Options{NetworkProtocols: []stack.NetworkProtocolFactory{ipv4.NewProtocol}, TransportProtocols: []stack.TransportProtocolFactory{tcp.NewProtocol}})
		ep := channel.New(256, 1500, "")
		if err := s.CreateNIC(1, ep); err != nil {
			t.Fatal(err)
		}
		s.SetPromiscuousMode(1, true)
		s.SetSpoofing(1, true)
		addr := tcpip.AddrFrom4Slice(net.ParseIP(ip).To4())
		if err := s.AddProtocolAddress(1, tcpip.ProtocolAddress{Protocol: ipv4.ProtocolNumber, AddressWithPrefix: tcpip.AddressWithPrefix{Address: addr, PrefixLen: 24}}, stack.AddressProperties{}); err != nil {
			t.Fatal(err)
		}
		s.SetRouteTable([]tcpip.Route{{Destination: header.IPv4EmptySubnet, NIC: 1}})
		return s, ep
	}
	client, left := makeStack("10.254.254.1")
	defer client.Close()
	server, right := makeStack("10.254.254.2")
	defer server.Close()
	pump := func(a, b *channel.Endpoint) {
		for {
			packet := a.ReadContext(ctx)
			if packet == nil {
				return
			}
			view := packet.ToView()
			inbound := stack.NewPacketBuffer(stack.PacketBufferOptions{Payload: buffer.MakeWithData(append([]byte(nil), view.AsSlice()...))})
			b.InjectInbound(header.IPv4ProtocolNumber, inbound)
			inbound.DecRef()
			view.Release()
			packet.DecRef()
		}
	}
	go pump(left, right)
	go pump(right, left)
	relay := &Relay{}
	sem := make(chan struct{}, 4)
	f := tcp.NewForwarder(server, 0, 4, func(q *tcp.ForwarderRequest) { relay.forwardTCP(q, sem) })
	server.SetTransportProtocolHandler(tcp.ProtocolNumber, f.HandlePacket)
	for _, port := range []uint16{80, 18080} {
		conn, err := gonet.DialTCPWithBind(ctx, client, tcpip.FullAddress{}, tcpip.FullAddress{NIC: 1, Addr: tcpip.AddrFrom4Slice(net.ParseIP("192.0.2.123").To4()), Port: port}, ipv4.ProtocolNumber)
		if err != nil {
			t.Fatal(err)
		}
		conn.SetDeadline(time.Now().Add(3 * time.Second))
		if _, err = io.WriteString(conn, "GET / HTTP/1.1\r\nHost: test.test\r\nConnection: close\r\n\r\n"); err != nil {
			t.Fatal(err)
		}
		response, err := http.ReadResponse(bufio.NewReader(conn), nil)
		if err != nil {
			t.Fatal(err)
		}
		body, err := io.ReadAll(response.Body)
		response.Body.Close()
		conn.Close()
		if err != nil || response.StatusCode != 200 || !bytes.Contains(body, []byte("USB")) {
			t.Fatalf("HTTP proof failed: %v, %s", err, body)
		}
	}
}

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
func TestDiagnosticLineIsJSONWithTimestamp(t *testing.T) {
	b := diagLine("public_dial_failed", map[string]any{"ip": "8.8.8.8", "port": 443, "error": "timeout"})
	var value map[string]any
	if json.Unmarshal(b, &value) != nil {
		t.Fatal("Diagnostic line is not JSON")
	}
	if value["diag"] != "public_dial_failed" || value["ts"] == nil || value["error"] != "timeout" {
		t.Fatalf("Unexpected diagnostic payload: %s", b)
	}
}
func TestCopyBothStatsCountsBothDirections(t *testing.T) {
	ln, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	go func() {
		backend, err := ln.Accept()
		if err != nil {
			return
		}
		defer backend.Close()
		data := make([]byte, 4)
		if _, err = io.ReadFull(backend, data); err != nil {
			return
		}
		_, _ = backend.Write([]byte("pong!"))
	}()
	backend, err := net.Dial("tcp4", ln.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	local, peer := net.Pipe()
	done := make(chan [2]int64, 1)
	go func() {
		sent, received := copyBothStats(local, backend)
		done <- [2]int64{sent, received}
	}()
	go func() { _, _ = peer.Write([]byte("ping")) }()
	reply := make([]byte, 5)
	if _, err = io.ReadFull(peer, reply); err != nil {
		t.Fatal(err)
	}
	peer.Close()
	counts := <-done
	if string(reply) != "pong!" || counts[0] != 4 || counts[1] != 5 {
		t.Fatalf("Unexpected relay stats: reply=%q counts=%v", reply, counts)
	}
}
