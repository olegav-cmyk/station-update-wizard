// USB transport for one selected tethering client. All host listeners are loopback.
package main

import (
	"bufio"
	"context"
	"crypto/subtle"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"flag"
	"gvisor.dev/gvisor/pkg/buffer"
	"gvisor.dev/gvisor/pkg/tcpip"
	"gvisor.dev/gvisor/pkg/tcpip/adapters/gonet"
	"gvisor.dev/gvisor/pkg/tcpip/header"
	"gvisor.dev/gvisor/pkg/tcpip/link/channel"
	"gvisor.dev/gvisor/pkg/tcpip/network/ipv4"
	"gvisor.dev/gvisor/pkg/tcpip/stack"
	"gvisor.dev/gvisor/pkg/tcpip/transport/tcp"
	"gvisor.dev/gvisor/pkg/tcpip/transport/udp"
	"gvisor.dev/gvisor/pkg/waiter"
	"io"
	"net"
	"net/http"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

type Config struct {
	Token       string `json:"token"`
	GatePath    string `json:"gate_path"`
	RootFile    string `json:"root_file"`
	StopPath    string `json:"stop_path"`
	ExpectedMac string `json:"expected_mac"`
	SessionID   string `json:"session_id"`
}
type Root struct {
	HTTP    int      `json:"http_port"`
	HTTPS   int      `json:"https_port"`
	Token   string   `json:"token"`
	Domains []string `json:"domains"`
}
type Client struct {
	Mac string `json:"mac"`
	IP  string `json:"ip"`
}
type Message struct {
	Type    string   `json:"type"`
	ID      uint32   `json:"id,omitempty"`
	Port    int      `json:"port,omitempty"`
	Data    string   `json:"data,omitempty"`
	Clients []Client `json:"clients,omitempty"`
	OK      bool     `json:"ok,omitempty"`
	Name    string   `json:"name,omitempty"`
	Value   any      `json:"value,omitempty"`
}
type Gate struct {
	Admitted bool    `json:"admitted"`
	Upstream bool    `json:"upstream"`
	Mac      string  `json:"mac"`
	IP       string  `json:"ip"`
	Epoch    string  `json:"epoch"`
	At       float64 `json:"at"`
}

var outputMu sync.Mutex
var fileMu sync.Mutex
var diagMu sync.Mutex

// 1400 leaves room for hotspot/USB paths that lose full-size 1500-byte packets.
const relayMTU = 1400

func event(v any) { outputMu.Lock(); defer outputMu.Unlock(); _ = json.NewEncoder(os.Stdout).Encode(v) }
func diagLine(kind string, fields map[string]any) []byte {
	if fields == nil {
		fields = map[string]any{}
	}
	fields["diag"] = kind
	fields["ts"] = time.Now().UTC().Format(time.RFC3339Nano)
	b, e := json.Marshal(fields)
	if e != nil {
		return nil
	}
	return b
}
func diag(kind string, fields map[string]any) {
	if b := diagLine(kind, fields); b != nil {
		diagMu.Lock()
		_, _ = os.Stderr.Write(append(b, '\n'))
		diagMu.Unlock()
	}
}
func load(path string, v any) bool {
	b, e := os.ReadFile(path)
	return e == nil && len(b) < 65536 && json.Unmarshal(b, v) == nil
}
func save(path string, v any) {
	fileMu.Lock()
	defer fileMu.Unlock()
	b, e := json.Marshal(v)
	if e == nil {
		if os.WriteFile(path+".tmp", b, 0600) == nil {
			_ = os.Rename(path+".tmp", path)
		}
	}
}

var macPattern = regexp.MustCompile(`^[0-9a-f]{2}(:[0-9a-f]{2}){5}$`)

func privateIPv4(s string) bool {
	p := net.ParseIP(s)
	return p != nil && p.To4() != nil && p.IsPrivate()
}
func publicIPv4(s string) bool {
	p := net.ParseIP(s)
	if p == nil || p.To4() == nil || !p.IsGlobalUnicast() || p.IsPrivate() || p.IsLoopback() || p.IsLinkLocalUnicast() {
		return false
	}
	for _, s := range []string{"0.0.0.0/8", "100.64.0.0/10", "192.0.0.0/24", "192.0.2.0/24", "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24", "240.0.0.0/4"} {
		_, n, _ := net.ParseCIDR(s)
		if n.Contains(p) {
			return false
		}
	}
	return true
}

type Relay struct {
	cfg          Config
	stream       net.Conn
	writeMu      sync.Mutex
	mu           sync.Mutex
	clients      []Client
	pinned       string
	upstream     bool
	last         time.Time
	peerDiag     string
	upstreamDiag bool
	upstreamSeen bool
	connections  map[uint32]net.Conn
	pending      map[uint32]chan bool
	next         atomic.Uint32
}

func (r *Relay) send(v Message) error {
	b, e := json.Marshal(v)
	if e != nil || len(b) > 16000 {
		return io.ErrShortBuffer
	}
	r.writeMu.Lock()
	defer r.writeMu.Unlock()
	if e = binary.Write(r.stream, binary.BigEndian, uint16(len(b))|0x8000); e == nil {
		_, e = r.stream.Write(b)
	}
	return e
}
func (r *Relay) gate() Gate {
	r.mu.Lock()
	defer r.mu.Unlock()
	g := Gate{Upstream: r.upstream, At: float64(r.last.UnixMilli()) / 1000}
	if len(r.clients) == 1 {
		c := r.clients[0]
		c.Mac = strings.ToLower(c.Mac)
		if macPattern.MatchString(c.Mac) && privateIPv4(c.IP) {
			if r.pinned == "" {
				r.pinned = c.Mac
			}
			if c.Mac == r.pinned {
				g.Mac = c.Mac
				g.IP = c.IP
				g.Epoch = r.cfg.SessionID + ":" + c.Mac
				g.Admitted = r.upstream && time.Since(r.last) < 12*time.Second
			}
		}
	}
	return g
}
func (r *Relay) root() Root {
	var v Root
	_ = load(r.cfg.RootFile, &v)
	if v.HTTP < 1024 || v.HTTP > 65535 || v.HTTPS < 1024 || v.HTTPS > 65535 || len(v.Token) != 64 {
		return Root{}
	}
	return v
}
func (r *Relay) control(m Message) {
	switch m.Type {
	case "peer":
		r.mu.Lock()
		if len(m.Clients) <= 2 {
			r.clients = m.Clients
		} else {
			r.clients = nil
		}
		r.last = time.Now()
		r.mu.Unlock()
		g := r.gate()
		save(r.cfg.GatePath, g)
		event(map[string]any{"type": "peer", "admitted": g.Admitted, "count": len(m.Clients), "mac": g.Mac, "ip": g.IP})
		key := g.Mac + "|" + strconv.Itoa(len(m.Clients)) + "|" + strconv.FormatBool(g.Admitted) + "|" + strconv.FormatBool(g.Upstream)
		r.mu.Lock()
		changed := r.peerDiag != key
		r.peerDiag = key
		r.mu.Unlock()
		if changed {
			diag("peer", map[string]any{"count": len(m.Clients), "admitted": g.Admitted, "upstream": g.Upstream, "mac": g.Mac, "ip": g.IP})
		}
	case "upstream":
		r.mu.Lock()
		r.upstream = m.OK
		r.last = time.Now()
		changed := !r.upstreamSeen || r.upstreamDiag != m.OK
		r.upstreamDiag = m.OK
		r.upstreamSeen = true
		r.mu.Unlock()
		event(map[string]any{"type": "upstream", "ok": m.OK})
		if changed {
			diag("upstream", map[string]any{"ok": m.OK})
		}
	case "heartbeat":
		r.mu.Lock()
		r.last = time.Now()
		r.mu.Unlock()
	case "status":
		event(map[string]any{"type": "status", "name": m.Name, "value": m.Value})
		diag("phone_status", map[string]any{"name": m.Name, "value": m.Value})
	case "opened":
		r.mu.Lock()
		ch := r.pending[m.ID]
		r.mu.Unlock()
		if ch != nil {
			select {
			case ch <- m.OK:
			default:
			}
		}
	case "data":
		b, e := base64.StdEncoding.DecodeString(m.Data)
		if e != nil || len(b) > 8192 {
			return
		}
		r.mu.Lock()
		c := r.connections[m.ID]
		r.mu.Unlock()
		if c != nil {
			_ = c.SetWriteDeadline(time.Now().Add(5 * time.Second))
			_, _ = c.Write(b)
		}
	case "closed":
		r.mu.Lock()
		c := r.connections[m.ID]
		r.mu.Unlock()
		if c != nil {
			c.Close()
		}
	}
}
func (r *Relay) management(port int) (net.Listener, error) {
	l, e := net.Listen("tcp4", "127.0.0.1:0")
	if e != nil {
		return nil, e
	}
	go func() {
		for {
			c, e := l.Accept()
			if e != nil {
				return
			}
			go r.manage(c, port)
		}
	}()
	return l, nil
}
func (r *Relay) manage(c net.Conn, port int) {
	defer c.Close()
	if !r.gate().Admitted {
		return
	}
	r.mu.Lock()
	if len(r.connections) >= 8 {
		r.mu.Unlock()
		return
	}
	id := r.next.Add(1)
	done := make(chan bool, 1)
	r.connections[id] = c
	r.pending[id] = done
	r.mu.Unlock()
	defer func() {
		r.mu.Lock()
		delete(r.connections, id)
		delete(r.pending, id)
		r.mu.Unlock()
		_ = r.send(Message{Type: "close", ID: id})
	}()
	if r.send(Message{Type: "open", ID: id, Port: port}) != nil {
		return
	}
	select {
	case ok := <-done:
		if !ok {
			return
		}
	case <-time.After(6 * time.Second):
		return
	}
	buf := make([]byte, 4096)
	for {
		n, e := c.Read(buf)
		if n > 0 {
			if r.send(Message{Type: "data", ID: id, Data: base64.StdEncoding.EncodeToString(buf[:n])}) != nil {
				return
			}
		}
		if e != nil {
			return
		}
	}
}
func parseQuestion(b []byte) (string, uint16, int, bool) {
	if len(b) < 17 || b[2]&0x80 != 0 || binary.BigEndian.Uint16(b[4:6]) != 1 {
		return "", 0, 0, false
	}
	pos := 12
	labels := []string{}
	ended := false
	for i := 0; i < 127; i++ {
		if pos >= len(b) {
			break
		}
		n := int(b[pos])
		pos++
		if n == 0 {
			ended = true
			break
		}
		if n > 63 || pos+n > len(b) {
			break
		}
		labels = append(labels, string(b[pos:pos+n]))
		pos += n
	}
	if !ended || pos+4 > len(b) || binary.BigEndian.Uint16(b[pos+2:pos+4]) != 1 {
		return "", 0, 0, false
	}
	name := strings.ToLower(strings.Join(labels, "."))
	if len(name) > 253 {
		return "", 0, 0, false
	}
	return name, binary.BigEndian.Uint16(b[pos : pos+2]), pos + 4, true
}
func (r *Relay) dns(b []byte) []byte {
	name, kind, end, ok := parseQuestion(b)
	if !ok {
		return nil
	}
	answer := append([]byte(nil), b[:end]...)
	binary.BigEndian.PutUint16(answer[2:4], 0x8180)
	for i := 6; i < 12; i++ {
		answer[i] = 0
	}
	var ips []net.IP
	proof := name == "test.test"
	if proof {
		ips = []net.IP{net.ParseIP("192.0.2.123")}
	} else {
		rt := r.root()
		for _, d := range rt.Domains {
			if name == d {
				ips = []net.IP{net.ParseIP("10.254.254.2")}
				diag("dns_root", map[string]any{"name": name, "ip": "10.254.254.2"})
				break
			}
		}
		if ips == nil && kind == 1 {
			ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
			values, e := net.DefaultResolver.LookupIPAddr(ctx, name)
			cancel()
			if e == nil {
				for _, v := range values {
					if publicIPv4(v.IP.String()) {
						ips = append(ips, v.IP)
					}
				}
			} else {
				binary.BigEndian.PutUint16(answer[2:4], 0x8182)
				diag("dns_lookup_failed", map[string]any{"name": name, "error": e.Error()})
			}
		}
	}
	if kind == 1 {
		count := 0
		for _, ip := range ips {
			if v := ip.To4(); v != nil && count < 4 {
				answer = append(answer, 0xc0, 0x0c, 0, 1, 0, 1, 0, 0, 0, 15, 0, 4)
				answer = append(answer, v...)
				count++
			}
		}
		binary.BigEndian.PutUint16(answer[6:8], uint16(count))
		if count == 0 {
			diag("dns_no_ipv4", map[string]any{"name": name})
		}
	}
	if proof {
		event(map[string]any{"type": "proof_dns"})
	}
	return answer
}
func copyBoth(a, b net.Conn) {
	defer a.Close()
	defer b.Close()
	done := make(chan struct{}, 2)
	go func() { io.Copy(a, b); done <- struct{}{} }()
	go func() { io.Copy(b, a); done <- struct{}{} }()
	<-done
}

type copyStats struct {
	Sent, Received    int64
	EndedBy, EndError string
}

func copyBothStats(client, server net.Conn) copyStats {
	var sent, received atomic.Int64
	type flow struct {
		direction string
		err       error
	}
	done := make(chan flow, 2)
	go func() { n, e := io.Copy(server, client); sent.Store(n); done <- flow{"client_to_server", e} }()
	go func() { n, e := io.Copy(client, server); received.Store(n); done <- flow{"server_to_client", e} }()
	first := <-done
	client.Close()
	server.Close()
	<-done
	result := copyStats{Sent: sent.Load(), Received: received.Load(), EndedBy: first.direction}
	if first.err != nil {
		result.EndError = first.err.Error()
	}
	return result
}
func (r *Relay) tcp(c net.Conn, id stack.TransportEndpointID) {
	defer c.Close()
	c.SetDeadline(time.Now().Add(30 * time.Minute))
	ip := id.LocalAddress.String()
	port := id.LocalPort
	if ip == "192.0.2.123" && (port == 80 || port == 18080) {
		c.SetDeadline(time.Now().Add(10 * time.Second))
		req, e := http.ReadRequest(bufio.NewReader(c))
		if e != nil {
			return
		}
		req.Body.Close()
		body := "<!doctype html><meta charset=utf-8><h1>USB работает</h1><p>Страница получена с компьютера через смартфон.</p>"
		res := &http.Response{StatusCode: 200, ProtoMajor: 1, ProtoMinor: 1, Header: http.Header{"Content-Type": []string{"text/html; charset=utf-8"}, "Cache-Control": []string{"no-store"}}, Body: io.NopCloser(strings.NewReader(body)), ContentLength: int64(len(body)), Close: true}
		if res.Write(c) == nil {
			event(map[string]any{"type": "proof_http"})
		}
		return
	}
	if ip == "10.254.254.2" && port == 53 {
		c.SetDeadline(time.Now().Add(5 * time.Second))
		var n uint16
		if binary.Read(c, binary.BigEndian, &n) != nil || n > 4096 {
			return
		}
		b := make([]byte, n)
		if _, e := io.ReadFull(c, b); e != nil {
			return
		}
		reply := r.dns(b)
		if reply != nil {
			binary.Write(c, binary.BigEndian, uint16(len(reply)))
			c.Write(reply)
		}
		return
	}
	var upstream net.Conn
	var e error
	if ip == "10.254.254.2" && (port == 80 || port == 443) {
		g := r.gate()
		if !g.Admitted {
			diag("root_denied", map[string]any{"port": port, "reason": "not_admitted", "upstream": g.Upstream})
			return
		}
		rt := r.root()
		p := rt.HTTP
		if port == 443 {
			p = rt.HTTPS
		}
		if p == 0 {
			diag("root_unavailable", map[string]any{"port": port, "reason": "no_listener"})
			return
		}
		upstream, e = net.DialTimeout("tcp4", net.JoinHostPort("127.0.0.1", __itoa(p)), 4*time.Second)
		if e != nil {
			diag("root_dial_failed", map[string]any{"port": port, "local_port": p, "error": e.Error()})
			return
		}
		prefix, _ := json.Marshal(map[string]string{"token": rt.Token, "epoch": g.Epoch})
		if binary.Write(upstream, binary.BigEndian, uint16(len(prefix))) != nil {
			upstream.Close()
			diag("root_ingress_failed", map[string]any{"port": port, "reason": "prefix_write"})
			return
		}
		if _, e = upstream.Write(prefix); e != nil {
			upstream.Close()
			diag("root_ingress_failed", map[string]any{"port": port, "reason": "prefix_write", "error": e.Error()})
			return
		}
	} else {
		g := r.gate()
		if !g.Admitted {
			diag("public_denied", map[string]any{"ip": ip, "port": port, "reason": "not_admitted", "upstream": g.Upstream})
			return
		}
		if !publicIPv4(ip) {
			diag("public_denied", map[string]any{"ip": ip, "port": port, "reason": "non_public"})
			return
		}
		if port != 80 && port != 443 {
			diag("public_denied", map[string]any{"ip": ip, "port": port, "reason": "port"})
			return
		}
		start := time.Now()
		upstream, e = net.DialTimeout("tcp4", net.JoinHostPort(ip, __itoa(int(port))), 7*time.Second)
		if e != nil {
			diag("public_dial_failed", map[string]any{"ip": ip, "port": port, "error": e.Error(), "ms": time.Since(start).Milliseconds()})
			return
		}
		diag("public_connected", map[string]any{"ip": ip, "port": port, "ms": time.Since(start).Milliseconds()})
		stats := copyBothStats(c, upstream)
		fields := map[string]any{"ip": ip, "port": port, "ms": time.Since(start).Milliseconds(), "client_bytes": stats.Sent, "server_bytes": stats.Received, "ended_by": stats.EndedBy}
		if stats.EndError != "" {
			fields["end_error"] = stats.EndError
		}
		diag("public_closed", fields)
		return
	}
	copyBoth(c, upstream)
}
func __itoa(n int) string { return strconv.Itoa(n) }
func (r *Relay) forwardTCP(q *tcp.ForwarderRequest, sem chan struct{}) {
	id := q.ID() // Complete releases q; snapshot the endpoint before completing it.

	select {
	case sem <- struct{}{}:
	default:
		diag("tcp_busy", map[string]any{"ip": id.LocalAddress.String(), "port": id.LocalPort})
		q.Complete(true)
		return
	}
	var wq waiter.Queue
	ep, e := q.CreateEndpoint(&wq)
	if e != nil {
		<-sem
		q.Complete(true)
		return
	}
	q.Complete(false)
	c := gonet.NewTCPConn(&wq, ep)
	go func() { defer func() { <-sem }(); r.tcp(c, id) }()
}

func main() {
	file := flag.String("config", "", "private session configuration")
	flag.Parse()
	var cfg Config
	if !load(*file, &cfg) || !regexp.MustCompile(`^[0-9a-f]{64}$`).MatchString(cfg.Token) || !regexp.MustCompile(`^[0-9a-f]{32}$`).MatchString(cfg.SessionID) || (cfg.ExpectedMac != "" && !macPattern.MatchString(strings.ToLower(cfg.ExpectedMac))) || cfg.GatePath == "" || cfg.StopPath == "" {
		os.Exit(2)
	}
	diag("relay_start", map[string]any{"pinned_mac": cfg.ExpectedMac != "", "pid": os.Getpid(), "mtu": relayMTU})
	defer diag("relay_stop", nil)
	r := &Relay{cfg: cfg, pinned: strings.ToLower(cfg.ExpectedMac), connections: map[uint32]net.Conn{}, pending: map[uint32]chan bool{}}
	listener, e := net.Listen("tcp4", "127.0.0.1:0")
	if e != nil {
		os.Exit(2)
	}
	defer listener.Close()
	adb, e := r.management(5555)
	if e != nil {
		os.Exit(2)
	}
	defer adb.Close()
	ssh, e := r.management(2222)
	if e != nil {
		os.Exit(2)
	}
	defer ssh.Close()
	event(map[string]any{"type": "ready", "port": listener.Addr().(*net.TCPAddr).Port, "adb_port": adb.Addr().(*net.TCPAddr).Port, "ssh_port": ssh.Addr().(*net.TCPAddr).Port})
	listener.(*net.TCPListener).SetDeadline(time.Now().Add(40 * time.Second))
	stream, e := listener.Accept()
	if e != nil {
		return
	}
	r.stream = stream
	defer stream.Close()
	stream.SetReadDeadline(time.Now().Add(10 * time.Second))
	var n uint16
	if binary.Read(stream, binary.BigEndian, &n) != nil || n != uint16(len(cfg.Token)) {
		return
	}
	token := make([]byte, n)
	if _, e = io.ReadFull(stream, token); e != nil || subtle.ConstantTimeCompare(token, []byte(cfg.Token)) != 1 {
		return
	}
	stream.SetReadDeadline(time.Time{})
	event(map[string]any{"type": "usb_connected"})
	diag("usb_connected", nil)
	s := stack.New(stack.Options{NetworkProtocols: []stack.NetworkProtocolFactory{ipv4.NewProtocol}, TransportProtocols: []stack.TransportProtocolFactory{tcp.NewProtocol, udp.NewProtocol}})
	defer s.Close()
	endpoint := channel.New(256, relayMTU, "")
	if e := s.CreateNIC(1, endpoint); e != nil {
		return
	}
	s.SetPromiscuousMode(1, true)
	s.SetSpoofing(1, true)
	s.SetRouteTable([]tcpip.Route{{Destination: header.IPv4EmptySubnet, NIC: 1}})
	sem := make(chan struct{}, 32)
	uf := udp.NewForwarder(s, func(q *udp.ForwarderRequest) bool {
		id := q.ID()
		if id.LocalPort != 53 && id.LocalPort != 123 {
			return false
		}
		select {
		case sem <- struct{}{}:
		default:
			return true
		}
		var wq waiter.Queue
		ep, e := q.CreateEndpoint(&wq)
		if e != nil {
			<-sem
			return true
		}
		c := gonet.NewUDPConn(&wq, ep)
		go func() {
			defer func() { <-sem }()
			defer c.Close()
			c.SetDeadline(time.Now().Add(5 * time.Second))
			b := make([]byte, 4096)
			n, e := c.Read(b)
			if e == nil {
				var v []byte
				if id.LocalPort == 123 && r.gate().Admitted {
					v = ntpAnswer(b[:n])
				} else if id.LocalPort == 53 {
					v = r.dns(b[:n])
				}
				if v != nil {
					c.Write(v)
				}
			}
		}()
		return true
	})
	s.SetTransportProtocolHandler(udp.ProtocolNumber, uf.HandlePacket)
	tf := tcp.NewForwarder(s, 0, 64, func(q *tcp.ForwarderRequest) { r.forwardTCP(q, sem) })
	s.SetTransportProtocolHandler(tcp.ProtocolNumber, tf.HandlePacket)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	defer func() {
		save(cfg.GatePath, Gate{})
		r.mu.Lock()
		for _, c := range r.connections {
			c.Close()
		}
		r.mu.Unlock()
	}()
	go func() {
		for {
			p := endpoint.ReadContext(ctx)
			if p == nil {
				return
			}
			v := p.ToView()
			data := v.AsSlice()
			r.writeMu.Lock()
			e := binary.Write(stream, binary.BigEndian, uint16(len(data)))
			if e == nil {
				_, e = stream.Write(data)
			}
			r.writeMu.Unlock()
			v.Release()
			p.DecRef()
			if e != nil {
				return
			}
		}
	}()
	go func() {
		t := time.NewTicker(time.Second)
		defer t.Stop()
		stopping := false
		for {
			select {
			case <-ctx.Done():
				return
			case <-t.C:
				save(cfg.GatePath, r.gate())
				if _, e := os.Stat(cfg.StopPath); e == nil && !stopping {
					stopping = true
					r.send(Message{Type: "stop"})
					go func() { time.Sleep(12 * time.Second); stream.Close() }()
				}
			}
		}
	}()
	for {
		var n uint16
		if binary.Read(stream, binary.BigEndian, &n) != nil {
			return
		}
		control := n&0x8000 != 0
		n = n & 0x7fff
		if n == 0 || n > 16384 {
			return
		}
		b := make([]byte, n)
		if _, e = io.ReadFull(stream, b); e != nil {
			return
		}
		if control {
			var m Message
			if json.Unmarshal(b, &m) != nil {
				return
			}
			r.control(m)
		} else {
			if n > 2048 || b[0]>>4 != 4 {
				return
			}
			p := stack.NewPacketBuffer(stack.PacketBufferOptions{Payload: buffer.MakeWithData(b)})
			endpoint.InjectInbound(header.IPv4ProtocolNumber, p)
			p.DecRef()
		}
	}
}

func ntpAnswer(request []byte) []byte {
	if len(request) < 48 || request[0]&7 != 3 {
		return nil
	}
	reply := make([]byte, 48)
	reply[0] = 0x24
	reply[1] = 2
	reply[2] = 4
	reply[3] = 0xec
	copy(reply[12:16], []byte("SWIZ"))
	copy(reply[24:32], request[40:48])
	now := time.Now()
	stamp := func(offset int) {
		binary.BigEndian.PutUint32(reply[offset:offset+4], uint32(now.Unix()+2208988800))
		binary.BigEndian.PutUint32(reply[offset+4:offset+8], uint32((uint64(now.Nanosecond())<<32)/1000000000))
	}
	stamp(16)
	stamp(32)
	stamp(40)
	return reply
}
