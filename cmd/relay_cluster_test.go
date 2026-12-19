package cmd

import (
	"bufio"
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"syscall"
	"testing"
	"time"

	"github.com/hunter/imprint/internal/testtime"
	"nhooyr.io/websocket"
)

var testPeerSecret = []byte("a peer secret long enough to count")

// fakeLocal stands in for the relay a cluster runs in.
type fakeLocal struct {
	mu        sync.Mutex
	live      map[string]bool // room → paired
	announced []string
	remoteIDs []string // remote-control ids announced here
	unpaired  []string // rooms closed as conflicts
	from      []string // instances whose clients were closed
}

func newFakeLocal() *fakeLocal { return &fakeLocal{live: make(map[string]bool)} }

func (f *fakeLocal) room(id string) (bool, bool) {
	f.mu.Lock()
	defer f.mu.Unlock()
	paired, live := f.live[id]
	return live, paired
}

func (f *fakeLocal) rooms() []string {
	f.mu.Lock()
	defer f.mu.Unlock()
	var ids []string
	for id := range f.live {
		ids = append(ids, id)
	}
	return ids
}

func (f *fakeLocal) links() []string {
	f.mu.Lock()
	defer f.mu.Unlock()
	return slices.Clone(f.announced)
}

func (f *fakeLocal) remotes() []string {
	f.mu.Lock()
	defer f.mu.Unlock()
	return slices.Clone(f.remoteIDs)
}

func (f *fakeLocal) announces(id string) bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	return slices.Contains(f.announced, id)
}

func (f *fakeLocal) closeUnpaired(id string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.unpaired = append(f.unpaired, id)
	delete(f.live, id)
}

func (f *fakeLocal) closeFrom(instance string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.from = append(f.from, instance)
}

func (f *fakeLocal) set(rooms map[string]bool, links ...string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.live, f.announced = rooms, links
}

// testInstance is one cluster member on loopback, serving relay on its peer
// port, with the members the test lists.
type testInstance struct {
	*relayCluster
	local  *fakeLocal
	addr   string
	server *http.Server
	listed *[]string
}

func newTestInstance(t *testing.T, secret []byte, relay http.Handler) *testInstance {
	t.Helper()
	return testInstanceWithAuth(t, testPeerAuth(t, secret), relay)
}

func testInstanceWithAuth(t *testing.T, auth *relayPeerAuth, relay http.Handler) *testInstance {
	t.Helper()
	local := newFakeLocal()
	c := newRelayCluster(testClusterName, 0, auth, local)
	listed := new([]string)
	var mu sync.Mutex
	c.resolve = func(context.Context) ([]string, error) {
		mu.Lock()
		defer mu.Unlock()
		return slices.Clone(*listed), nil
	}
	c.locals = func() []netip.Addr { return nil }
	if relay == nil {
		relay = http.NotFoundHandler()
	}
	server, err := c.listen("127.0.0.1:0", relay)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { server.Close() })
	t.Cleanup(c.transport.CloseIdleConnections)
	return &testInstance{relayCluster: c, local: local, addr: fmt.Sprintf("127.0.0.1:%d", c.port), server: server, listed: listed}
}

// Publish the same discovery snapshot to both ends before probing.
func discoverAll(instances ...*testInstance) {
	var addrs []string
	for _, in := range instances {
		addrs = append(addrs, in.addr)
	}
	for _, in := range instances {
		*in.listed = addrs
		in.mu.Lock()
		in.relayCluster.listed = addrs
		in.mu.Unlock()
	}
}

func listAll(instances ...*testInstance) {
	discoverAll(instances...)
	for _, in := range instances {
		in.refresh()
	}
}

func membersOf(in *testInstance) []string {
	members, _ := in.view()
	return members
}

// keyHomedAt is a name, starting with prefix, of a room or link whose home
// among members is want.
func keyHomedAt(t *testing.T, kind, prefix, want string, members []string) string {
	t.Helper()
	for i := range 10000 {
		id := fmt.Sprintf("%s%d", prefix, i)
		if relayHome(kind+":"+id, members) == want {
			return id
		}
	}
	t.Fatalf("no %s homed at %s", kind, want)
	return ""
}

func TestRelayPeersProveTheSecretWithoutSendingIt(t *testing.T) {
	run := func(dialSecret, acceptSecret []byte) (dialErr, acceptErr error, wire []byte) {
		a, b := net.Pipe()
		var seen bytes.Buffer
		var wg sync.WaitGroup
		wg.Add(1)
		go func() {
			defer wg.Done()
			acceptErr = relayPeerAccept(recordConn{b, &seen}, acceptSecret)
			b.Close()
		}()
		dialErr = relayPeerDial(a, dialSecret)
		a.Close()
		wg.Wait()
		return dialErr, acceptErr, seen.Bytes()
	}
	dialErr, acceptErr, wire := run(testPeerSecret, testPeerSecret)
	if dialErr != nil || acceptErr != nil {
		t.Fatalf("the same secret: dial %v, accept %v", dialErr, acceptErr)
	}
	if bytes.Contains(wire, testPeerSecret) {
		t.Fatal("the secret crossed the connection")
	}
	other := []byte("another secret, as long as the first")
	dialErr, acceptErr, _ = run(other, testPeerSecret)
	if !errors.Is(dialErr, errRelayPeerRefused) || acceptErr == nil {
		t.Fatalf("a wrong secret: dial %v, accept %v; both must refuse", dialErr, acceptErr)
	}

	// Anything that does not open with the magic is refused at once.
	a, b := net.Pipe()
	go func() { _, _ = a.Write([]byte("GET / HTTP/1.1\r\nHost: x\r\n\r\n" + strings.Repeat("x", 64))) }()
	if err := relayPeerAccept(b, testPeerSecret); !errors.Is(err, errRelayPeerRefused) {
		t.Fatalf("an HTTP request on the peer port: %v, want refused", err)
	}
	a.Close()
	b.Close()
}

// recordConn records what one side reads.
type recordConn struct {
	net.Conn
	seen *bytes.Buffer
}

func (c recordConn) Read(p []byte) (int, error) {
	n, err := c.Conn.Read(p)
	c.seen.Write(p[:n])
	return n, err
}

func TestRelayPeerPortServesOnlyInstancesHoldingTheSecret(t *testing.T) {
	reached := make(chan string, 4)
	home := newTestInstance(t, testPeerSecret, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		reached <- r.URL.Path
	}))
	stranger := newTestInstance(t, []byte("not the secret every instance shares"), nil)
	discoverAll(home, stranger)
	var dial *relayDialError
	if _, err := stranger.hello(home.addr); err == nil {
		t.Fatal("an instance with another secret was answered")
	} else if !errors.As(err, &dial) {
		t.Fatalf("a wrong secret failed as %v, want a dial error that leaves the peer out", err)
	}
	// A client speaking plain HTTP to the peer port gets nothing back.
	conn, err := net.DialTimeout("tcp", home.addr, testtime.Slack(5*time.Second))
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	fmt.Fprintf(conn, "GET /room?role=provider HTTP/1.1\r\nHost: x\r\n%s: holder\r\n\r\n%s", relayRouteHeader, strings.Repeat("\x00", 64))
	_ = conn.SetReadDeadline(time.Now().Add(testtime.Slack(10 * time.Second)))
	if resp, err := http.ReadResponse(bufio.NewReader(conn), nil); err == nil {
		t.Fatalf("plain HTTP on the peer port was answered: %s", resp.Status)
	}
	select {
	case path := <-reached:
		t.Fatalf("an unproven connection reached the relay: %s", path)
	default:
	}
	// An instance holding it is served.
	member := newTestInstance(t, testPeerSecret, nil)
	discoverAll(home, member)
	if hello, err := member.hello(home.addr); err != nil || hello.Instance != home.instance {
		t.Fatalf("hello between members: %v %v", hello, err)
	}
}

func TestRelayPeerPortKeepsRoomForPeersWhileAStrangerWaits(t *testing.T) {
	a, b := newTestInstance(t, testPeerSecret, nil), newTestInstance(t, testPeerSecret, nil)
	listAll(a, b)
	if got := membersOf(a); len(got) != 2 {
		t.Fatalf("members before: %v", got)
	}
	// Give the stranger a listed address to exercise the TLS handshake
	// limits as well as the pre-handshake discovery filter.
	b.mu.Lock()
	b.relayCluster.listed = append(slices.Clone(b.relayCluster.listed), "127.0.0.2:8431")
	b.mu.Unlock()
	stranger := net.Dialer{LocalAddr: &net.TCPAddr{IP: net.IPv4(127, 0, 0, 2)}, Timeout: testtime.Slack(5 * time.Second)}
	began := time.Now()
	var silent []net.Conn
	for range relayPeerHandshakes {
		conn, err := stranger.Dial("tcp", b.addr)
		if err != nil {
			if len(silent) == 0 {
				t.Skipf("no second loopback address to connect from: %v", err)
			}
			t.Fatal(err)
		}
		defer conn.Close()
		silent = append(silent, conn)
	}
	// A real peer still gets through: its calls are answered and it stays a member.
	a.transport.CloseIdleConnections()
	a.refresh()
	if got := membersOf(a); len(got) != 2 {
		t.Fatalf("a real peer was turned away while a stranger held the handshakes: members %v", got)
	}
	// Each silent connection is closed once its first bytes are late.
	for i, conn := range silent {
		_ = conn.SetReadDeadline(began.Add(testtime.Slack(relayPeerFirstBytes + 2*time.Second)))
		if _, err := conn.Read(make([]byte, 1)); !errors.Is(err, io.EOF) && !errors.Is(err, syscall.ECONNRESET) {
			t.Fatalf("silent connection %d, %s after it opened: %v, want it closed by the relay", i, time.Since(began), err)
		}
	}
}

func TestRelayHomesFollowRendezvousHashing(t *testing.T) {
	members := []string{"10.0.0.1:8431", "10.0.0.2:8431", "10.0.0.3:8431"}
	reversed := []string{"10.0.0.3:8431", "10.0.0.1:8431", "10.0.0.2:8431"}
	added := append(slices.Clone(members), "10.0.0.4:8431")
	counts := map[string]int{}
	moved, movedElsewhere, removedMoved := 0, 0, 0
	const keys = 3000
	for i := range keys {
		key := fmt.Sprintf("room:%d", i)
		home := relayHome(key, members)
		if home != relayHome(key, reversed) {
			t.Fatalf("%s: the home depends on the order of the members", key)
		}
		if rank := relayRank(key, members); rank[0] != home || len(rank) != 3 {
			t.Fatalf("%s: rank %v, home %s", key, rank, home)
		}
		counts[home]++
		if now := relayHome(key, added); now != home {
			moved++
			if now != "10.0.0.4:8431" {
				movedElsewhere++
			}
		}
		// Without its home, a key goes to the next in its rank, and no other key moves.
		without := slices.DeleteFunc(slices.Clone(members), func(m string) bool { return m == "10.0.0.2:8431" })
		if now := relayHome(key, without); home != "10.0.0.2:8431" && now != home {
			removedMoved++
		} else if home == "10.0.0.2:8431" && now != relayRank(key, members)[1] {
			t.Fatalf("%s: its home left and it went to %s, not the next in rank", key, now)
		}
	}
	if movedElsewhere != 0 || removedMoved != 0 {
		t.Fatalf("a change of members moved keys between the members that stayed: %d added, %d removed", movedElsewhere, removedMoved)
	}
	if moved < keys/4-keys/10 || moved > keys/4+keys/10 {
		t.Errorf("a fourth member took %d of %d keys, want about a quarter", moved, keys)
	}
	for m, n := range counts {
		if n < keys/3-keys/10 || n > keys/3+keys/10 {
			t.Errorf("%s is home to %d of %d keys", m, n, keys)
		}
	}
	if relayHome("room:x", nil) != "" {
		t.Fatal("a key has a home without members")
	}
}

func TestRelayMembersAreTheListedInstancesThatAnswer(t *testing.T) {
	a, b, c := newTestInstance(t, testPeerSecret, nil), newTestInstance(t, testPeerSecret, nil), newTestInstance(t, testPeerSecret, nil)
	// a and b list themselves, each other and an address nobody serves.
	discoverAll(a, b, c)
	gone := freeAddr(t)
	*a.listed = []string{a.addr, b.addr, c.addr, gone}
	c.draining.Store(true)
	a.refresh()
	if got, want := membersOf(a), sorted(a.addr, b.addr); !slices.Equal(got, want) {
		t.Fatalf("members %v, want %v: a draining and a silent instance are left out", got, want)
	}
	if a.peerCount() != 1 {
		t.Fatalf("peers %d, want 1", a.peerCount())
	}
	// One that stops answering leaves at once when a call to it fails.
	b.server.Close()
	b.transport.CloseIdleConnections()
	a.transport.CloseIdleConnections()
	if target := a.roomTarget(context.Background(), keyHomedAt(t, "room", "r", b.addr, membersOf(a))); target != "" {
		t.Fatalf("a room whose home stopped answering went to %s, want here, the next in its rank", target)
	}
	if got := membersOf(a); !slices.Equal(got, []string{a.addr}) {
		t.Fatalf("members after b stopped answering: %v", got)
	}
}

func freeAddr(t *testing.T) string {
	t.Helper()
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	addr := ln.Addr().String()
	ln.Close()
	return addr
}

func sorted(addrs ...string) []string {
	slices.Sort(addrs)
	return addrs
}

func TestRelayHomeKnowsWhereItsKeysLive(t *testing.T) {
	home, holder := newTestInstance(t, testPeerSecret, nil), newTestInstance(t, testPeerSecret, nil)
	// The holder sees only itself: its rooms open here, as during a change of members.
	*holder.listed = []string{holder.addr}
	holder.refresh()
	members := sorted(home.addr, holder.addr)
	room := keyHomedAt(t, "room", "r", home.addr, members)
	link := keyHomedAt(t, "link", "l", home.addr, members)
	holder.local.set(map[string]bool{room: true}, link)
	if !holder.registerAll() {
		t.Fatal("registering failed")
	}
	if at := home.whereHere(room); at != "" {
		t.Fatalf("the home knew of %s before the holder saw it: %s", room, at)
	}
	// The home appears: the holder registers what it holds of the home's.
	listAll(home, holder)
	if !holder.registerAll() {
		t.Fatal("registering failed")
	}
	if at := home.whereHere(room); at != holder.addr {
		t.Fatalf("the home says %s lives at %q, want %s", room, at, holder.addr)
	}
	if at := home.linkHolder(link); at != holder.addr {
		t.Fatalf("the home says %s is announced at %q, want %s", link, at, holder.addr)
	}
	// A client reaching the home is sent to the holder; so is one reaching
	// the holder, which then serves it itself.
	if target := home.roomTarget(context.Background(), room); target != holder.addr {
		t.Fatalf("the home sends a client of %s to %q", room, target)
	}
	if target := holder.roomTarget(context.Background(), room); target != "" {
		t.Fatalf("the holder sends a client of its own room to %q", target)
	}
	// A room live nowhere opens at its home.
	fresh := keyHomedAt(t, "room", "fresh", home.addr, members)
	if target := holder.roomTarget(context.Background(), fresh); target != home.addr {
		t.Fatalf("a new room goes to %q, want its home %s", target, home.addr)
	}

	// A room that opened both at the home and at the holder: the holder's
	// lone client is closed, so it reconnects to the home.
	split := fresh
	home.local.set(map[string]bool{split: false})
	holder.local.set(map[string]bool{room: true, split: false}, link)
	holder.registerAll()
	if got := holder.local.unpaired; !slices.Equal(got, []string{split}) {
		t.Fatalf("closed as split %v, want %s", got, split)
	}
	if at := home.whereHere(room); at != holder.addr {
		t.Fatalf("the room in use moved: %q", at)
	}

	// Ended rooms and withdrawn links leave the directory.
	holder.local.set(nil)
	if !holder.registerAll() {
		t.Fatal("registering failed")
	}
	if home.whereHere(room) != "" || home.linkHolder(link) != "" {
		t.Fatal("the directory kept what the holder no longer holds")
	}

	// A draining holder is forgotten at once, and the clients it forwarded closed.
	holder.local.set(map[string]bool{room: true}, link)
	holder.registerAll()
	holder.announceDraining(testtime.Slack(2 * time.Second))
	if home.whereHere(room) != "" || home.linkHolder(link) != "" {
		t.Fatal("the directory kept a draining holder's keys")
	}
	if got := home.local.from; !slices.Equal(got, []string{holder.instance}) {
		t.Fatalf("closed the clients forwarded through %v, want %s", got, holder.instance)
	}
	if got := membersOf(home); !slices.Equal(got, []string{home.addr}) {
		t.Fatalf("members with the holder draining: %v", got)
	}
}

func TestRelayHomeKeepsAHoldersKeysThroughAMissedCall(t *testing.T) {
	home, holder := newTestInstance(t, testPeerSecret, nil), newTestInstance(t, testPeerSecret, nil)
	listAll(home, holder)
	members := sorted(home.addr, holder.addr)
	room := keyHomedAt(t, "room", "r", home.addr, members)
	link := keyHomedAt(t, "link", "l", home.addr, members)
	holder.local.set(map[string]bool{room: false}, link) // a member waits at the holder; a device announced the link there
	if !holder.registerAll() {
		t.Fatal("registering failed")
	}
	held := func() bool {
		home.mu.Lock()
		defer home.mu.Unlock()
		return home.held[holder.addr] != nil
	}

	// One call to the holder fails (a timeout, a dial that did not get
	// through) and the next refresh finds it answering: the home still
	// knows what it holds, though the holder sent nothing again.
	home.markDown(holder.addr)
	home.refresh()
	if got := membersOf(home); len(got) != 2 {
		t.Fatalf("members after the holder answered again: %v", got)
	}
	if at := home.whereHere(room); at != holder.addr {
		t.Fatalf("after a missed call the home says %s lives at %q, want %s", room, at, holder.addr)
	}
	if at := home.linkHolder(link); at != holder.addr {
		t.Fatalf("after a missed call the home says %s is announced at %q, want %s", link, at, holder.addr)
	}
	if target := home.roomTarget(context.Background(), room); target != holder.addr {
		t.Fatalf("after a missed call the home sends the second member of %s to %q, want %s", room, target, holder.addr)
	}

	// A holder that stays silent is passed over at once, and forgotten once
	// it has been silent longer than its registrations take to come round.
	home.registerEvery = 50 * time.Millisecond
	holder.server.Close()
	home.transport.CloseIdleConnections()
	home.refresh()
	if home.whereHere(room) != "" || home.linkHolder(link) != "" {
		t.Fatal("the home sends clients to a holder that does not answer")
	}
	if !held() {
		t.Fatal("the home forgot a silent holder's keys at once")
	}
	time.Sleep(2 * home.registerEvery)
	home.refresh()
	if held() {
		t.Fatal("the home kept the keys of a holder silent longer than a registration round")
	}
}

func TestRelayForwardsWebSocketsAndRequestsByteForByte(t *testing.T) {
	type seen struct {
		client netip.Addr
		route  string
		path   []string
		host   string
	}
	got := make(chan seen, 4)
	holder := newTestInstance(t, testPeerSecret, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		got <- seen{relayClientAddress(r), relayRouteOf(r), relayPathOf(r), r.Host}
		if r.URL.Path == "/stream" {
			// A body written as it comes, larger than any buffer on the way.
			w.Header().Set("Content-Length", "8388608")
			chunk := bytes.Repeat([]byte("s"), 1<<20)
			for range 8 {
				_, _ = w.Write(chunk)
			}
			return
		}
		conn, err := websocket.Accept(w, r, nil)
		if err != nil {
			return
		}
		conn.SetReadLimit(relayMaxMessage)
		defer conn.Close(websocket.StatusNormalClosure, "")
		for {
			kind, data, err := conn.Read(context.Background())
			if err != nil {
				return
			}
			if err := conn.Write(context.Background(), kind, data); err != nil {
				return
			}
		}
	}))
	entry := newTestInstance(t, testPeerSecret, nil)
	listAll(entry, holder)
	public := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		entry.forward(w, r, &relayForwarding{addr: holder.addr, route: relayRouteHolder, client: relayClientAddress(r),
			fallback: func(w http.ResponseWriter, r *http.Request, _ bool) { http.Error(w, "fallback", 599) }})
	}))
	t.Cleanup(public.Close)

	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(20*time.Second))
	defer cancel()
	header := http.Header{}
	// A client cannot pass itself off as a forwarded request.
	header.Set(relayRouteHeader, relayRouteHome)
	header.Set(relayPathHeader, "forged")
	header.Set("X-Forwarded-For", "203.0.113.9")
	conn, _, err := websocket.Dial(ctx, "ws"+strings.TrimPrefix(public.URL, "http")+"/room?role=provider",
		&websocket.DialOptions{HTTPHeader: header, Host: "room.example"})
	if err != nil {
		t.Fatal(err)
	}
	conn.SetReadLimit(relayMaxMessage)
	defer conn.Close(websocket.StatusNormalClosure, "")
	s := <-got
	if s.client != netip.MustParseAddr("127.0.0.1") || s.route != relayRouteHolder ||
		!slices.Equal(s.path, []string{entry.instance}) || s.host != "room.example" {
		t.Fatalf("the holder saw %+v", s)
	}
	big := make([]byte, 6<<20)
	for i := range big {
		big[i] = byte(i * 7)
	}
	for _, message := range [][]byte{[]byte("hello"), big} {
		if err := conn.Write(ctx, websocket.MessageBinary, message); err != nil {
			t.Fatal(err)
		}
		_, echo, err := conn.Read(ctx)
		if err != nil || !bytes.Equal(echo, message) {
			t.Fatalf("echo of %d bytes: %d bytes, %v", len(message), len(echo), err)
		}
	}

	resp, err := http.Get(public.URL + "/stream")
	if err != nil {
		t.Fatal(err)
	}
	body, err := io.ReadAll(resp.Body)
	resp.Body.Close()
	if err != nil || len(body) != 8<<20 || resp.StatusCode != 200 {
		t.Fatalf("a forwarded stream: %d, %d bytes, %v", resp.StatusCode, len(body), err)
	}

	// A peer that is gone: the fallback serves the request, and it is left out.
	holder.server.Close()
	entry.transport.CloseIdleConnections()
	resp, err = http.Get(public.URL + "/stream")
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != 599 {
		t.Fatalf("forwarding to a closed peer answered %d, want the fallback", resp.StatusCode)
	}
	entry.mu.Lock()
	down := entry.peers[holder.addr] != nil && entry.peers[holder.addr].down
	entry.mu.Unlock()
	if !down {
		t.Fatal("a peer that cannot be reached stays a member")
	}
}

func TestRelayClientAddressTrustsForwardingOnlyFromPeers(t *testing.T) {
	r := httptest.NewRequest(http.MethodGet, "/room?role=consumer", nil)
	r.RemoteAddr = "198.51.100.7:4000"
	r.Header.Set("X-Forwarded-For", "203.0.113.9")
	r.Header.Set(relayRouteHeader, relayRouteHolder)
	if got := relayClientAddress(r); got != netip.MustParseAddr("198.51.100.7") || relayRouteOf(r) != "" {
		t.Fatalf("a client's own headers: counted as %s, route %q", got, relayRouteOf(r))
	}
	r = r.WithContext(context.WithValue(r.Context(), relayPeerConnKey{}, true))
	if got := relayClientAddress(r); got != netip.MustParseAddr("203.0.113.9") || relayRouteOf(r) != relayRouteHolder {
		t.Fatalf("a peer's forwarded request: counted as %s, route %q", got, relayRouteOf(r))
	}
}

// shareInstance is one relay instance serving Public links among several.
type shareInstance struct {
	*testInstance
	st *shareTest
}

func newShareInstance(t *testing.T) *shareInstance {
	t.Helper()
	share := newShareRelay(shareTestHost)
	handler := share.handler(relayMux("v1.2.3", relayPage, share, nil))
	in := newTestInstance(t, testPeerSecret, handler)
	in.relayCluster.local = relayProcess{share: share}
	share.cluster = in.relayCluster
	srv := httptest.NewServer(handler)
	t.Cleanup(srv.Close)
	return &shareInstance{testInstance: in, st: &shareTest{t: t, share: share, srv: srv}}
}

// linkHomedAt is a proof, and its link's id, whose home is want.
func linkHomedAt(t *testing.T, seed, want string, members []string) (string, string) {
	t.Helper()
	for i := range 10000 {
		proof, id := testProof(fmt.Sprintf("%s%d", seed, i))
		if relayHome("link:"+id, members) == want {
			return proof, id
		}
	}
	t.Fatalf("no link homed at %s", want)
	return "", ""
}

// answer has the device send bundle for its next request.
func (p *testProvider) answer(bundle []byte) {
	p.t.Helper()
	get := p.expect("get")
	p.send(map[string]any{"type": "head", "req": get.Req, "status": 200, "size": len(bundle)})
	for rest := bundle; len(rest) > 0; {
		n := min(shareChunkLimit, len(rest))
		p.data(get.Req, rest[:n])
		rest = rest[n:]
	}
	p.send(map[string]any{"type": "end", "req": get.Req})
}

func TestSharePublicLinksWorkAcrossInstances(t *testing.T) {
	a, b, c := newShareInstance(t), newShareInstance(t), newShareInstance(t)
	// The visitors' instance reads a block list, empty for now.
	blockList := filepath.Join(t.TempDir(), "share-block")
	writeTokens(t, blockList, "# taken down\n")
	blocks, err := loadShareBlocks(blockList)
	if err != nil {
		t.Fatal(err)
	}
	blocks.list.settle = 0
	c.st.share.blocks = blocks
	listAll(a.testInstance, b.testInstance, c.testInstance)
	members := membersOf(a.testInstance)
	if len(members) != 3 {
		t.Fatalf("members %v", members)
	}
	// One link whose home is another instance than the device's, one whose
	// home is the device's own.
	far, farID := linkHomedAt(t, "far", b.addr, members)
	near, nearID := linkHomedAt(t, "near", a.addr, members)
	p := a.st.provider()
	p.announce(far, near)
	a.st.waitAnnounced(farID, 1)
	a.st.waitAnnounced(nearID, 1)
	if !a.registerAll() {
		t.Fatal("registering the links failed")
	}
	if at := b.linkHolder(farID); at != a.addr {
		t.Fatalf("the link's home says it is announced at %q, want %s", at, a.addr)
	}

	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(20*time.Second))
	defer cancel()
	bundle := bytes.Repeat([]byte("sealed bundle "), 20000)
	for _, id := range []string{farID, nearID} {
		visit := c.st.visit(ctx, id) // a visitor on an instance without the device
		p.answer(bundle)
		if r := waitVisit(t, visit); r.err != nil || r.status != 200 || !bytes.Equal(r.body, bundle) {
			t.Fatalf("%s from another instance: %d, %d bytes, %v", id, r.status, len(r.body), r.err)
		}
	}
	// The viewer on the link's name comes the same way, with the link's headers.
	resp := c.st.request(http.MethodGet, farID+"."+shareTestHost, "/", nil)
	resp.Body.Close()
	if resp.StatusCode != 200 || !strings.Contains(resp.Header.Get("Content-Security-Policy"), farID+"-p.") {
		t.Fatalf("the viewer from another instance: %d, CSP %q", resp.StatusCode, resp.Header.Get("Content-Security-Policy"))
	}

	// The block list applies where the visitor arrives: the visitors'
	// instance takes the link down, though neither its home nor the device's
	// instance lists it, and the device is not asked.
	writeTokens(t, blockList, "# taken down\n"+farID+"\n")
	c.st.takenDown(farID)
	b.st.answers(p, farID, "served where it is not listed") // the device's next request is this one

	// The device leaves: its links are withdrawn from their homes.
	p.conn.Close(websocket.StatusNormalClosure, "")
	a.st.waitAnnounced(farID, 0)
	if !a.registerAll() {
		t.Fatal("withdrawing the links failed")
	}
	if at := b.linkHolder(farID); at != "" {
		t.Fatalf("the home still says %s is announced at %q", farID, at)
	}
	if r := waitVisit(t, b.st.visit(ctx, farID)); r.status != http.StatusServiceUnavailable {
		t.Fatalf("a withdrawn link from another instance: %d, want 503", r.status)
	}
}
