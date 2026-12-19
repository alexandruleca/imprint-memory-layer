package cmd

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/hunter/imprint/internal/testtime"
	"nhooyr.io/websocket"
)

// clientAt opens a WebSocket as a client of in's public port would, on
// host, with header.
func clientAt(ctx context.Context, in *shareInstance, host, path string, header http.Header) (*websocket.Conn, *http.Response, error) {
	listener := in.st.srv.Listener.Addr().String()
	transport := &http.Transport{DialContext: func(ctx context.Context, network, _ string) (net.Conn, error) {
		var d net.Dialer
		return d.DialContext(ctx, network, listener)
	}}
	return websocket.Dial(ctx, "ws://"+host+path,
		&websocket.DialOptions{HTTPClient: &http.Client{Transport: transport}, HTTPHeader: header})
}

// A client that asks an instance other than a link's home for the path on
// which the home takes a device's stream from another instance is
// forwarded to the home like any request on the link's names, and must
// not be taken for that stream: it could present the link, replace the
// device's pieces with its own, read the count and stop every visitor.
func TestPresentPeerStreamTakesNoForwardedClient(t *testing.T) {
	a, b, c := newShareInstance(t), newShareInstance(t), newShareInstance(t)
	listAll(a.testInstance, b.testInstance, c.testInstance)
	members := membersOf(a.testInstance)
	far, farID := linkHomedAt(t, "peer stream far", b.addr, members)
	d := a.st.device()
	d.announce(far)
	a.st.waitAnnounced(farID, 1)
	if !a.registerAll() {
		t.Fatal("registering the link failed")
	}
	visitor := c.st.follow(farID)
	visitor.expectState(false)
	d.present(farID)
	visitor.expectState(true)
	d.expectVisitors(farID, 1)

	_, port, _ := net.SplitHostPort(c.st.srv.Listener.Addr().String())
	name := farID + "." + shareTestHost + ":" + port
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	for _, header := range []http.Header{nil, {presentPeerHeader: {"1"}}} {
		conn, resp, err := clientAt(ctx, c, name, presentPeerPath+"?link="+farID, header)
		if err == nil {
			conn.CloseNow()
			t.Fatalf("a client (headers %v) took the home's stream of a device through a forward", header)
		}
		if resp == nil || resp.StatusCode != http.StatusNotFound {
			t.Fatalf("a client asking for the peer stream got %v, %v; want 404", resp, err)
		}
	}
	// The device's own pieces still reach the visitor, and nobody else's.
	key := piece("device key", 300)
	d.frame(farID, true, false, key)
	visitor.expectPiece(true, false, key)
}

// Only a request an instance sent itself over the peer port, marked so on
// that hop and not on a share name, reaches the stream: a client on the
// public port cannot mark itself, and a forward always loses the mark.
func TestPresentPeerStreamNeedsTheInstancesOwnMark(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	handler := st.share.handler(http.NotFoundHandler())
	fromPeer := func(r *http.Request) *http.Request {
		return r.WithContext(context.WithValue(r.Context(), relayPeerConnKey{}, true))
	}
	ask := func(r *http.Request) int {
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		return w.Code
	}
	// Without a link, the stream answers 400: it was reached.
	marked := func(host string) *http.Request {
		r := httptest.NewRequest(http.MethodGet, presentPeerPath, nil)
		r.Host = host
		r.Header.Set(presentPeerHeader, "1")
		return r
	}
	if got := ask(fromPeer(marked("127.0.0.1:9000"))); got != http.StatusBadRequest {
		t.Fatalf("an instance's own stream got %d, want it reached (400 without a link)", got)
	}
	if got := ask(marked("127.0.0.1:9000")); got == http.StatusBadRequest {
		t.Fatal("a client on the public port reached the stream by marking itself")
	}
	unmarked := fromPeer(httptest.NewRequest(http.MethodGet, presentPeerPath, nil))
	unmarked.Host = "127.0.0.1:9000"
	if got := ask(unmarked); got == http.StatusBadRequest {
		t.Fatal("a request from the peer port without the mark reached the stream")
	}
	if got := ask(fromPeer(marked(strings.Repeat("a", 24) + "." + shareTestHost))); got == http.StatusBadRequest {
		t.Fatal("a request on a link's name reached the stream")
	}

	// A forward drops every header of the peer port's own, the mark too.
	c := newRelayCluster("unused", 0, testPeerAuth(t, nil), newFakeLocal())
	in := httptest.NewRequest(http.MethodGet, "http://x"+presentPeerPath, nil)
	in.Header.Set(presentPeerHeader, "1")
	in.Header.Set(relayOpHeader, "hello")
	in.Header.Set("Imprint-Peer-Anything", "1")
	in = in.WithContext(context.WithValue(in.Context(), relayForwardingKey{},
		&relayForwarding{addr: "127.0.0.1:1", route: relayRouteHome}))
	pr := &httputil.ProxyRequest{In: in, Out: in.Clone(in.Context())}
	c.rewrite(pr)
	for name := range pr.Out.Header {
		if strings.HasPrefix(name, "Imprint-Peer-") {
			t.Fatalf("a forward kept %s", name)
		}
	}
}

// A client forwarded to a link's home cannot make a call of the peer port:
// a forged "draining" would leave an instance out of the home's members.
func TestPeerCallsTakeNoForwardedClient(t *testing.T) {
	a, b, c := newShareInstance(t), newShareInstance(t), newShareInstance(t)
	listAll(a.testInstance, b.testInstance, c.testInstance)
	members := membersOf(a.testInstance)
	_, farID := linkHomedAt(t, "peer call far", b.addr, members)
	_, port, _ := net.SplitHostPort(c.st.srv.Listener.Addr().String())
	for _, op := range []string{"hello", "draining"} {
		body, _ := json.Marshal(relayHelloIn{Instance: a.instance, Port: a.port})
		r, _ := http.NewRequest(http.MethodPost, "http://"+c.st.srv.Listener.Addr().String()+"/", strings.NewReader(string(body)))
		r.Host = farID + "." + shareTestHost + ":" + port
		r.Header.Set(relayOpHeader, op)
		resp, err := http.DefaultClient.Do(r)
		if err != nil {
			t.Fatal(err)
		}
		answer, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		if strings.Contains(string(answer), b.instance) {
			t.Fatalf("a forwarded client's %s call was answered by the home: %s", op, answer)
		}
	}
	if got := membersOf(b.testInstance); len(got) != 3 {
		t.Fatalf("a forwarded client's call changed the home's members: %v", got)
	}
}

// linkHomedAcross is a proof, and its link's id, homed at first among
// before and at then among after.
func linkHomedAcross(t *testing.T, seed string, before []string, first string, after []string, then string) (string, string) {
	t.Helper()
	before, after = slices.Clone(before), slices.Clone(after)
	slices.Sort(before)
	slices.Sort(after)
	for i := range 100000 {
		proof, id := testProof(fmt.Sprintf("%s%d", seed, i))
		if relayHome("link:"+id, before) == first && relayHome("link:"+id, after) == then {
			return proof, id
		}
	}
	t.Fatal("no link homed so")
	return "", ""
}

// Visitors waiting for a Presentation at a link's home move when an
// instance joins and the home with it, though nothing was presented there:
// they would otherwise wait at the old home for a Presentation that starts
// at the new one.
func TestPresentWaitingVisitorsFollowTheLinksHome(t *testing.T) {
	a, b, c := newShareInstance(t), newShareInstance(t), newShareInstance(t)
	for _, in := range []*shareInstance{a, b, c} {
		in.st.share.presentPlace = 20 * time.Millisecond
	}
	listAll(a.testInstance, b.testInstance)
	proof, id := linkHomedAcross(t, "strand", []string{a.addr, b.addr}, b.addr,
		[]string{a.addr, b.addr, c.addr}, c.addr)
	d := a.st.device()
	d.announce(proof)
	a.st.waitAnnounced(id, 1)
	a.registerAll()
	v := a.st.follow(id) // forwarded to b, the home of two
	v.expectState(false)
	b.st.waitFollowers(id, 1)
	listAll(a.testInstance, b.testInstance, c.testInstance)
	a.registerAll()
	if code := v.closedWith(); code != websocket.StatusServiceRestart {
		t.Fatalf("a visitor waiting at the old home was closed with %v, want 1012", code)
	}
	again := a.st.follow(id)
	again.expectState(false)
	c.st.waitFollowers(id, 1)
	d.present(id)
	again.expectState(true)
}

// A visitor whose link's home cannot be reached goes to the next home in
// line, not to a channel where its arrival instance is no home.
func TestPresentVisitorsOfAnUnreachableHomeGoToTheNext(t *testing.T) {
	a, b, c := newShareInstance(t), newShareInstance(t), newShareInstance(t)
	listAll(a.testInstance, b.testInstance, c.testInstance)
	proof, id := linkHomedAcross(t, "unreachable", []string{a.addr, b.addr, c.addr}, b.addr,
		[]string{a.addr, c.addr}, a.addr)
	d := a.st.device()
	d.announce(proof)
	a.st.waitAnnounced(id, 1)
	// The home goes away; the device's instance already knows, the
	// visitor's finds out when it forwards.
	b.server.Close()
	*a.listed = []string{a.addr, c.addr}
	a.refresh()
	v := c.st.follow(id)
	v.expectState(false)
	a.st.waitFollowers(id, 1)
	if n := c.st.followers(id); n != 0 {
		t.Fatalf("the visitor followed at an instance that is no home: %d there", n)
	}
	d.present(id)
	v.expectState(true)
}

// peerStream opens, as instance from would, the stream of a device's
// Presentation of link id at its home.
func peerStream(t *testing.T, from, home *shareInstance, id string) *websocket.Conn {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	header := http.Header{}
	header.Set(relayRouteHeader, relayRouteHome)
	header.Set(relayPathHeader, from.instance)
	header.Set(presentPeerHeader, "1")
	conn, _, err := websocket.Dial(ctx, "wss://"+home.addr+presentPeerPath+"?link="+id,
		&websocket.DialOptions{HTTPClient: &http.Client{Transport: from.transport}, HTTPHeader: header})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { conn.CloseNow() })
	return conn
}

func writeJSON(t *testing.T, conn *websocket.Conn, message map[string]any) {
	t.Helper()
	data, _ := json.Marshal(message)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(5*time.Second))
	defer cancel()
	if err := conn.Write(ctx, websocket.MessageText, data); err != nil {
		t.Fatal(err)
	}
}

// A stream of one link's Presentation carries that link alone: a message
// naming another ends it, and its piece reaches nobody.
func TestPresentPeerStreamCarriesOneLink(t *testing.T) {
	a, b := newShareInstance(t), newShareInstance(t)
	listAll(a.testInstance, b.testInstance)
	members := membersOf(a.testInstance)
	_, id := linkHomedAt(t, "one link", b.addr, members)
	_, other := linkHomedAt(t, "another link", b.addr, members)
	v := b.st.follow(id)
	v.expectState(false)
	w := b.st.follow(other)
	w.expectState(false)
	conn := peerStream(t, a, b, id)
	writeJSON(t, conn, map[string]any{"type": "present", "link": id})
	v.expectState(true)
	writeJSON(t, conn, map[string]any{"type": "frame", "link": other, "key": true, "more": false, "data": piece("astray", 100)})
	v.expectEnd(presentPresenterGone)
	w.quiet(200 * time.Millisecond)
}

// The device is told what the home says of its link, and nothing of
// another link the home names.
func TestPresentDeviceHearsOnlyItsLinkFromTheHome(t *testing.T) {
	a := newShareInstance(t)
	heard := make(chan string, 1)
	home := newTestInstance(t, testPeerSecret, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		conn, err := websocket.Accept(w, r, &websocket.AcceptOptions{InsecureSkipVerify: true})
		if err != nil {
			return
		}
		defer conn.CloseNow()
		id := r.URL.Query().Get("link")
		ctx := context.Background()
		if _, data, err := conn.Read(ctx); err == nil {
			heard <- string(data)
		}
		for _, m := range []map[string]any{
			{"type": "visitors", "link": strings.Repeat("a", 24), "count": 7},
			{"type": "snapshot", "link": strings.Repeat("a", 24)},
			{"type": "presence", "link": strings.Repeat("a", 24), "from": 5, "data": "bm90IG1pbmU"},
			{"type": "gone", "link": strings.Repeat("a", 24), "from": 5},
			{"type": "visitors", "link": id, "count": 2},
			{"type": "presence", "link": id, "from": 9, "data": "bWluZQ"},
			{"type": "gone", "link": id, "from": 9},
		} {
			data, _ := json.Marshal(m)
			_ = conn.Write(ctx, websocket.MessageText, data)
		}
		_, _, _ = conn.Read(ctx)
	}))
	listAll(a.testInstance, home)
	proof, id := linkHomedAt(t, "fake home", home.addr, membersOf(a.testInstance))
	d := a.st.device()
	d.announce(proof)
	a.st.waitAnnounced(id, 1)
	d.present(id)
	select {
	case got := <-heard:
		if !strings.Contains(got, `"present"`) {
			t.Fatalf("the home heard %s first", got)
		}
	case <-time.After(testtime.Slack(10 * time.Second)):
		t.Fatal("the home never heard the Presentation start")
	}
	if m := d.told(); m.Type != "visitors" || m.Link != id || m.Count == nil || *m.Count != 2 {
		t.Fatalf("the device was told %v first, want its own link's count", m)
	}
	// Its visitors' presence and leaving, and nothing of another link's.
	d.expectPresence(id, 9, "bWluZQ")
	d.expectGone(id, 9)
}

// When another connection presents the link, its pieces alone reach the
// visitors: the one it replaced cannot interleave its own.
func TestPresentReplacedPresenterSendsNothing(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("two presenters")
	first, second := st.device(), st.device()
	first.announce(proof)
	second.announce(proof)
	st.waitAnnounced(id, 2)
	v := st.follow(id)
	v.expectState(false)
	first.present(id)
	v.expectState(true)
	second.present(id)
	second.expectVisitors(id, 1)
	stale := piece("first", 100)
	first.frame(id, true, false, stale)
	// Once the relay let the replaced device go, it has handled its piece.
	first.conn.CloseNow()
	st.waitAnnounced(id, 1)
	fresh := piece("second", 100)
	second.frame(id, true, false, fresh)
	v.expectPiece(true, false, fresh)
}

// A visitor whose link's home answers its forward with nothing gets 503:
// it is not served where its link is not at home, where no Presentation
// would reach it.
func TestPresentVisitorsOfABrokenHomeAreNotServedElsewhere(t *testing.T) {
	a := newShareInstance(t)
	home := newTestInstance(t, testPeerSecret, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		conn, _, err := http.NewResponseController(w).Hijack()
		if err == nil {
			conn.Close() // proven, then says nothing
		}
	}))
	listAll(a.testInstance, home)
	_, id := linkHomedAt(t, "broken home", home.addr, membersOf(a.testInstance))
	if status := a.st.refused(id, nil); status != http.StatusServiceUnavailable {
		t.Fatalf("a visitor of a link whose home broke got %d, want 503", status)
	}
	if n := a.st.followers(id); n != 0 {
		t.Fatalf("the visitor followed at an instance that is no home: %d there", n)
	}
}
