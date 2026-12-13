package cmd

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/hunter/imprint/internal/testtime"
	"nhooyr.io/websocket"
)

// presentTestMessage is any message of the Presentation channel, to a
// visitor or to the device.
type presentTestMessage struct {
	Type       string `json:"type"`
	Link       string `json:"link"`
	Presenting *bool  `json:"presenting"`
	Key        bool   `json:"key"`
	More       bool   `json:"more"`
	Data       string `json:"data"`
	Reason     string `json:"reason"`
	Count      *int   `json:"count"`
	ID         *int   `json:"id"`   // a visitor's welcome
	From       *int   `json:"from"` // a visitor's presence or gone, to the device
}

func (m presentTestMessage) String() string {
	data, _ := json.Marshal(m)
	if len(data) > 200 {
		data = append(data[:200], "…"...)
	}
	return string(data)
}

// testVisitor follows a link. Its messages are read in the background from
// its first use on: a read that times out would close the connection. The
// relay's welcome, when it is the first message, is kept out of msgs.
type testVisitor struct {
	t     *testing.T
	conn  *websocket.Conn
	start sync.Once
	msgs  chan presentTestMessage
	err   error // why reading ended, once msgs is closed
	// The number the welcome gave, once first is closed: 0 when the first
	// message was no welcome.
	id    int
	first chan struct{}
}

// followDial opens a visitor's WebSocket at /.imprint/present on link id's
// name, through the relay's listener; a positive window bounds what the
// visitor's socket takes before the relay's writes wait.
func followDial(ctx context.Context, listener, id string, header http.Header, window int) (*websocket.Conn, *http.Response, error) {
	transport := &http.Transport{DialContext: func(ctx context.Context, network, _ string) (net.Conn, error) {
		var d net.Dialer
		conn, err := d.DialContext(ctx, network, listener)
		if err == nil && window > 0 {
			_ = conn.(*net.TCPConn).SetReadBuffer(window)
		}
		return conn, err
	}}
	_, port, _ := net.SplitHostPort(listener)
	return websocket.Dial(ctx, "ws://"+id+"."+shareTestHost+":"+port+presentPath,
		&websocket.DialOptions{HTTPClient: &http.Client{Transport: transport}, HTTPHeader: header})
}

func (st *shareTest) follow(id string) *testVisitor { return st.followWith(id, 0) }

func (st *shareTest) followWith(id string, window int) *testVisitor {
	st.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	conn, resp, err := followDial(ctx, st.srv.Listener.Addr().String(), id, nil, window)
	if err != nil {
		status := 0
		if resp != nil {
			status = resp.StatusCode
		}
		st.t.Fatalf("follow %s: %d %v", id, status, err)
	}
	conn.SetReadLimit(-1)
	st.t.Cleanup(func() { conn.CloseNow() })
	return &testVisitor{t: st.t, conn: conn, msgs: make(chan presentTestMessage, 1024), first: make(chan struct{})}
}

// refused is the HTTP status a visitor of id who cannot follow gets.
func (st *shareTest) refused(id string, header http.Header) int {
	st.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	conn, resp, err := followDial(ctx, st.srv.Listener.Addr().String(), id, header, 0)
	if err == nil {
		conn.CloseNow()
		st.t.Fatalf("a visitor of %s followed, want a refusal", id)
	}
	if resp == nil {
		st.t.Fatalf("a visitor of %s got no answer: %v", id, err)
	}
	return resp.StatusCode
}

func (v *testVisitor) reading() {
	v.start.Do(func() {
		go func() {
			defer close(v.msgs)
			greeted := false
			defer func() {
				if !greeted {
					close(v.first)
				}
			}()
			for {
				kind, data, err := v.conn.Read(context.Background())
				if err != nil {
					v.err = err
					return
				}
				var m presentTestMessage
				if kind != websocket.MessageText || json.Unmarshal(data, &m) != nil {
					m = presentTestMessage{Type: fmt.Sprintf("not JSON text: %v %q", kind, data)}
				}
				if !greeted {
					greeted = true
					welcome := m.Type == "welcome" && m.ID != nil
					if welcome {
						v.id = *m.ID
					}
					close(v.first)
					if welcome {
						continue
					}
				}
				v.msgs <- m
			}
		}()
	})
}

func (v *testVisitor) next() presentTestMessage {
	v.t.Helper()
	v.reading()
	select {
	case m, ok := <-v.msgs:
		if !ok {
			v.t.Fatalf("the visitor's connection ended: %v", v.err)
		}
		return m
	case <-time.After(testtime.Slack(10 * time.Second)):
		v.t.Fatal("nothing came for the visitor")
	}
	return presentTestMessage{}
}

func (v *testVisitor) expectState(presenting bool) {
	v.t.Helper()
	if m := v.next(); m.Type != "state" || m.Presenting == nil || *m.Presenting != presenting {
		v.t.Fatalf("the visitor got %v, want state presenting %v", m, presenting)
	}
}

func (v *testVisitor) expectPiece(key, more bool, data string) {
	v.t.Helper()
	if m := v.next(); m.Type != "frame" || m.Key != key || m.More != more || m.Data != data {
		v.t.Fatalf("the visitor got %v, want the piece %s (key %v, more %v)", m, short(data), key, more)
	}
}

func (v *testVisitor) expectEnd(reason string) {
	v.t.Helper()
	if m := v.next(); m.Type != "end" || m.Reason != reason {
		v.t.Fatalf("the visitor got %v, want end %s", m, reason)
	}
	v.expectState(false)
}

// quiet checks that nothing arrives for the visitor within d.
func (v *testVisitor) quiet(d time.Duration) {
	v.t.Helper()
	v.reading()
	select {
	case m, ok := <-v.msgs:
		if !ok {
			v.t.Fatalf("the visitor's connection ended: %v", v.err)
		}
		v.t.Fatalf("the visitor got %v, want nothing", m)
	case <-time.After(d):
	}
}

// closedWith reads until the relay closes the visitor and returns its code.
func (v *testVisitor) closedWith() websocket.StatusCode {
	v.t.Helper()
	v.reading()
	deadline := time.After(testtime.Slack(40 * time.Second))
	for {
		select {
		case _, ok := <-v.msgs:
			if !ok {
				return websocket.CloseStatus(v.err)
			}
		case <-deadline:
			v.t.Fatal("the relay kept the visitor")
		}
	}
}

func short(data string) string {
	if len(data) > 16 {
		return data[:16] + "…"
	}
	return data
}

// piece is sealed-looking base64url text of n characters.
func piece(label string, n int) string {
	text := base64.RawURLEncoding.EncodeToString([]byte(strings.Repeat(label, n)))
	return text[:n]
}

func (p *testProvider) present(id string) {
	p.t.Helper()
	p.send(map[string]any{"type": "present", "link": id})
}

func (p *testProvider) frame(id string, key, more bool, data string) {
	p.t.Helper()
	p.send(map[string]any{"type": "frame", "link": id, "key": key, "more": more, "data": data})
}

// testDevice is a provider whose messages from the relay are read in the
// background, so it answers pings and a test can wait for what it is told
// for a while.
type testDevice struct {
	*testProvider
	msgs chan presentTestMessage
}

func (st *shareTest) device() *testDevice {
	st.t.Helper()
	d := &testDevice{testProvider: st.provider(), msgs: make(chan presentTestMessage, 1024)}
	go func() {
		defer close(d.msgs)
		for {
			kind, data, err := d.conn.Read(context.Background())
			if err != nil {
				return
			}
			var m presentTestMessage
			if kind != websocket.MessageText || json.Unmarshal(data, &m) != nil {
				m = presentTestMessage{Type: fmt.Sprintf("not JSON text: %v %q", kind, data)}
			}
			d.msgs <- m
		}
	}()
	return d
}

// told is the next message the relay sends the device.
func (d *testDevice) told() presentTestMessage {
	d.t.Helper()
	select {
	case m, ok := <-d.msgs:
		if !ok {
			d.t.Fatal("the device's connection ended")
		}
		return m
	case <-time.After(testtime.Slack(10 * time.Second)):
		d.t.Fatal("the relay told the device nothing")
	}
	return presentTestMessage{}
}

// toldWithin collects what the relay tells the device within d.
func (d *testDevice) toldWithin(wait time.Duration) []presentTestMessage {
	d.t.Helper()
	var got []presentTestMessage
	deadline := time.After(wait)
	for {
		select {
		case m, ok := <-d.msgs:
			if !ok {
				d.t.Fatal("the device's connection ended")
			}
			got = append(got, m)
		case <-deadline:
			return got
		}
	}
}

// channelMessage says whether m is one of what the relay tells a device of
// link id's channel: snapshot requests, counts, and visitors' presence.
func channelMessage(m presentTestMessage, id string) bool {
	switch m.Type {
	case "visitors", "snapshot", "presence", "gone":
		return m.Link == id
	}
	return false
}

// expectVisitors reads the device's messages until the visitors' count is
// want, skipping snapshot requests, counts and presence on the way.
func (d *testDevice) expectVisitors(id string, want int) {
	d.t.Helper()
	for range 100 {
		m := d.told()
		if !channelMessage(m, id) {
			d.t.Fatalf("the relay told the device %v", m)
		}
		if m.Type == "visitors" && m.Count != nil && *m.Count == want {
			return
		}
	}
	d.t.Fatalf("the device never heard of %d visitors", want)
}

func (d *testDevice) expectSnapshot(id string) {
	d.t.Helper()
	for range 100 {
		m := d.told()
		if !channelMessage(m, id) {
			d.t.Fatalf("the relay told the device %v", m)
		}
		if m.Type == "snapshot" {
			return
		}
	}
	d.t.Fatal("the device was never asked for a snapshot")
}

// presenting sets up a device that announced and presents a link, and the
// link's id, once the relay took the present: a visitor who follows then
// finds the link presented. It reads none of the device's messages.
func (st *shareTest) presenting(seed string) (*testDevice, string) {
	st.t.Helper()
	proof, id := testProof(seed)
	d := st.device()
	d.announce(proof)
	st.waitAnnounced(id, 1)
	d.present(id)
	st.waitPresented(id)
	return d, id
}

// waitPresented waits until link id's channel here has its presenter,
// without reading anything the device is sent.
func (st *shareTest) waitPresented(id string) {
	st.t.Helper()
	for deadline := time.Now().Add(testtime.Slack(10 * time.Second)); ; time.Sleep(2 * time.Millisecond) {
		st.share.pmu.Lock()
		ch := st.share.channels[id]
		presented := ch != nil && ch.source != nil
		st.share.pmu.Unlock()
		if presented {
			return
		}
		if time.Now().After(deadline) {
			st.t.Fatalf("the relay never took the present of %s", id)
		}
	}
}

func (st *shareTest) waitFollowers(id string, want int) {
	st.t.Helper()
	for deadline := time.Now().Add(testtime.Slack(10 * time.Second)); time.Now().Before(deadline); time.Sleep(2 * time.Millisecond) {
		st.share.pmu.Lock()
		got := 0
		if ch := st.share.channels[id]; ch != nil {
			got = len(ch.visitors)
		}
		st.share.pmu.Unlock()
		if got == want {
			return
		}
	}
	st.t.Fatalf("link %s never had %d visitors", id, want)
}

func TestPresentFansPiecesOutToEveryVisitor(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("fan-out")
	p := st.device()
	p.announce(proof)
	st.waitAnnounced(id, 1)

	// Visitors who come before the Presentation learn that nobody presents.
	a, b := st.follow(id), st.follow(id)
	a.expectState(false)
	b.expectState(false)
	st.waitFollowers(id, 2)

	p.present(id)
	a.expectState(true)
	b.expectState(true)
	p.expectVisitors(id, 2)
	// Both wait for a key batch: the piece before it is not theirs.
	p.frame(id, false, false, piece("before", 40))
	key1, key2, key3 := piece("k1", 100), piece("k2", 100), piece("k3", 30)
	p.frame(id, true, true, key1)
	p.frame(id, false, true, key2)
	p.frame(id, false, false, key3)
	delta := piece("delta", 50)
	p.frame(id, false, false, delta)
	for _, v := range []*testVisitor{a, b} {
		v.expectPiece(true, true, key1)
		v.expectPiece(false, true, key2)
		v.expectPiece(false, false, key3)
		v.expectPiece(false, false, delta)
	}
	// The key batch came within the second: no snapshot is asked for.
	for _, m := range p.toldWithin(testtime.Slack(1500 * time.Millisecond)) {
		if m.Type == "snapshot" {
			t.Fatalf("the device was asked for a snapshot though every visitor had its key batch")
		}
	}

	// One leaves: the device hears the count.
	b.conn.Close(websocket.StatusNormalClosure, "")
	p.expectVisitors(id, 1)

	p.send(map[string]any{"type": "stop", "link": id})
	a.expectEnd(presentStopped)
	// Frames after the stop go nowhere; a new Presentation starts afresh.
	p.frame(id, true, false, piece("late", 20))
	a.quiet(200 * time.Millisecond)
	p.present(id)
	a.expectState(true)
	again := piece("again", 20)
	p.frame(id, true, false, again)
	a.expectPiece(true, false, again)
}

func TestPresentLateJoinerFollowsFromTheNextKeyBatch(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	p, id := st.presenting("late joiner")
	first := st.follow(id)
	first.expectState(true)
	p.expectVisitors(id, 1)
	p.frame(id, true, true, piece("a1", 64))
	first.expectPiece(true, true, piece("a1", 64))

	// A visitor joins in the middle of a key batch.
	late := st.follow(id)
	late.expectState(true)
	p.expectSnapshot(id)
	p.frame(id, false, false, piece("a2", 64))
	p.frame(id, false, false, piece("delta", 64))
	p.frame(id, true, true, piece("b1", 64))
	p.frame(id, false, false, piece("b2", 64))
	late.expectPiece(true, true, piece("b1", 64))
	late.expectPiece(false, false, piece("b2", 64))
	for _, data := range []string{"a2", "delta"} {
		first.expectPiece(false, false, piece(data, 64))
	}
	first.expectPiece(true, true, piece("b1", 64))
	first.expectPiece(false, false, piece("b2", 64))
}

func TestPresentCoalescesSnapshotRequests(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	p, id := st.presenting("coalesce")
	p.expectVisitors(id, 0)
	p.frame(id, true, false, piece("first", 32))
	// The device sent a key batch after its present; a second on, a
	// visitor's join asks for one at once, and the joins in that second
	// ask once more, a second later, only for those still waiting.
	time.Sleep(1100 * time.Millisecond)
	began := time.Now()
	var visitors []*testVisitor
	for range 5 {
		v := st.follow(id)
		v.expectState(true)
		visitors = append(visitors, v)
	}
	snapshots := 0
	for _, m := range p.toldWithin(testtime.Slack(600 * time.Millisecond)) {
		if m.Type == "snapshot" {
			snapshots++
		}
	}
	// One at once, then at most one a second while they still wait: on a
	// slow machine the joins themselves can take past the second.
	if most := 1 + int(time.Since(began)/time.Second); snapshots < 1 || snapshots > most {
		t.Fatalf("five joins over %v asked for %d snapshots, want 1 now and at most %d",
			time.Since(began).Round(time.Millisecond), snapshots, most)
	}
	answer := piece("answer", 32)
	p.frame(id, true, false, answer)
	for _, v := range visitors {
		v.expectPiece(true, false, answer)
	}
	for _, m := range p.toldWithin(testtime.Slack(1500 * time.Millisecond)) {
		if m.Type == "snapshot" {
			t.Fatal("a snapshot was asked for though nobody waits")
		}
	}
	// One more joins later: its request goes at once, and once.
	late := st.follow(id)
	late.expectState(true)
	snapshots = 0
	for _, m := range p.toldWithin(testtime.Slack(2500 * time.Millisecond)) {
		if m.Type == "snapshot" {
			snapshots++
		}
	}
	if snapshots != 1 {
		t.Fatalf("a late join asked for %d snapshots, want 1", snapshots)
	}
}

func TestPresentTakesOnlyLinksTheConnectionAnnounced(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("announced elsewhere")
	other := st.provider()
	other.announce(proof)
	st.waitAnnounced(id, 1)
	mine, _ := testProof("mine")
	for _, message := range []map[string]any{
		{"type": "present", "link": id},
		{"type": "frame", "link": id, "key": true, "more": false, "data": piece("x", 10)},
		{"type": "stop", "link": id},
		{"type": "present", "link": "NOT-A-LINK"},
	} {
		t.Run(message["type"].(string), func(t *testing.T) {
			p := st.provider()
			p.announce(mine)
			p.send(message)
			if code := p.closed(); code != websocket.StatusPolicyViolation {
				t.Fatalf("%v on a link the connection did not announce: closed with %v, want 1008", message, code)
			}
		})
	}
	// The link's own device was not disturbed.
	v := st.follow(id)
	v.expectState(false)
	other.present(id)
	v.expectState(true)
}

func TestPresentEndsConnectionsSendingWhatIsNoPiece(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	for name, data := range map[string]any{
		"over 1 MiB":     piece("big", presentPieceLimit+1),
		"not base64url":  "abc+/=",
		"empty":          "",
		"not a string":   42,
		"padded":         "QUJD==",
		"over the limit": piece("huge", 2*presentPieceLimit),
	} {
		t.Run(name, func(t *testing.T) {
			proof, id := testProof("oversize " + name)
			p := st.provider()
			p.announce(proof)
			st.waitAnnounced(id, 1)
			p.present(id)
			p.send(map[string]any{"type": "frame", "link": id, "key": true, "more": false, "data": data})
			code := p.closed()
			want := websocket.StatusPolicyViolation
			if name == "over the limit" {
				want = websocket.StatusMessageTooBig // past the read limit, which is 1 MiB and its envelope
			}
			if code != want {
				t.Fatalf("closed with %v, want %v", code, want)
			}
		})
	}
	t.Run("stop with an unknown reason", func(t *testing.T) {
		proof, id := testProof("odd reason")
		p := st.provider()
		p.announce(proof)
		st.waitAnnounced(id, 1)
		p.send(map[string]any{"type": "stop", "link": id, "reason": "moved"})
		if code := p.closed(); code != websocket.StatusPolicyViolation {
			t.Fatalf("closed with %v, want 1008", code)
		}
	})
	// A piece of exactly 1 MiB passes whole.
	p, id := st.presenting("exactly 1 MiB")
	v := st.follow(id)
	v.expectState(true)
	full := piece("full", presentPieceLimit)
	p.frame(id, true, false, full)
	v.expectPiece(true, false, full)
}

func TestPresentCapsTheVisitorsOfALink(t *testing.T) {
	if newShareRelay(shareTestHost).presentVisitors != 50 {
		t.Fatal("a link takes 50 visitors by default")
	}
	st := newShareTestWith(t, shareTestHost, func(s *shareRelay) { s.presentVisitors = 3 })
	_, id := st.presenting("capped")
	var visitors []*testVisitor
	for range 3 {
		v := st.follow(id)
		v.expectState(true)
		visitors = append(visitors, v)
	}
	if status := st.refused(id, nil); status != http.StatusServiceUnavailable {
		t.Fatalf("the fourth visitor got %d, want 503", status)
	}
	// Another link has places of its own.
	_, other := testProof("another link")
	st.follow(other).expectState(false)
	// A place left is free again.
	visitors[0].conn.Close(websocket.StatusNormalClosure, "")
	st.waitFollowers(id, 2)
	deadline := time.Now().Add(testtime.Slack(5 * time.Second))
	for {
		ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(5*time.Second))
		conn, _, err := followDial(ctx, st.srv.Listener.Addr().String(), id, nil, 0)
		cancel()
		if err == nil {
			conn.CloseNow()
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("a freed place was not taken: %v", err)
		}
		time.Sleep(10 * time.Millisecond)
	}
}

func TestPresentRefusesOtherSitesAndPlainRequests(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	_, id := testProof("other sites")
	if status := st.refused(id, http.Header{"Sec-Fetch-Site": {"cross-site"}}); status != http.StatusForbidden {
		t.Fatalf("a cross-site follower got %d, want 403", status)
	}
	if status := st.refused(id, http.Header{"Origin": {"https://evil.example"}}); status != http.StatusForbidden {
		t.Fatalf("a follower from another origin got %d, want 403", status)
	}
	// The viewer's own origin follows, as the page's script does.
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	_, port, _ := net.SplitHostPort(st.srv.Listener.Addr().String())
	conn, _, err := followDial(ctx, st.srv.Listener.Addr().String(), id,
		http.Header{"Origin": {"http://" + id + "." + shareTestHost + ":" + port}, "Sec-Fetch-Site": {"same-origin"}}, 0)
	if err != nil {
		t.Fatalf("the viewer's own origin could not follow: %v", err)
	}
	conn.CloseNow()
	resp := st.request(http.MethodGet, id+"."+shareTestHost, presentPath, nil)
	resp.Body.Close()
	if resp.StatusCode != http.StatusUpgradeRequired {
		t.Fatalf("a plain GET of the channel got %d, want 426", resp.StatusCode)
	}
	// The page's own origin has no channel.
	resp = st.request(http.MethodGet, id+"-p."+shareTestHost, presentPath, http.Header{"Upgrade": {"websocket"}})
	resp.Body.Close()
	if resp.StatusCode != http.StatusNotFound {
		t.Fatalf("the channel on the page's origin got %d, want 404", resp.StatusCode)
	}
	// A visitor who sends anything but its presence is closed.
	v := st.follow(id)
	v.expectState(false)
	_ = v.conn.Write(ctx, websocket.MessageText, []byte(`{"type":"hello"}`))
	if code := v.closedWith(); code != websocket.StatusPolicyViolation {
		t.Fatalf("a visitor who spoke was closed with %v, want 1008", code)
	}
}

func TestPresentCutsASlowVisitorWithoutStallingOthers(t *testing.T) {
	st := newShareTestWith(t, shareTestHost, func(s *shareRelay) { s.presentQueue = 4 << 20 })
	p, id := st.presenting("slow visitor")
	// The slow visitor's socket takes little: once the relay's send buffer
	// is full, its queue grows. It reads nothing until the relay gave up.
	slow, fast := st.followWith(id, 16<<10), st.follow(id)
	fast.expectState(true)
	p.expectVisitors(id, 2)

	// The fast visitor reads everything as it comes, and the device's frames
	// all go through: nothing waits for the slow visitor.
	const pieces = 40
	data := make([]string, pieces)
	for i := range data {
		data[i] = piece(fmt.Sprintf("piece %02d ", i), 600<<10)
	}
	// The device keeps at most `ahead` pieces in front of the fast visitor,
	// well inside its 4 MiB queue, so the fast visitor is never cut however
	// slowly this machine decodes; were the relay to wait for the slow
	// visitor, the device's sends would stop and the fast visitor with them.
	const ahead = 2
	got := make(chan struct{}, pieces)
	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		defer wg.Done()
		for i, d := range data {
			select {
			case m, ok := <-fast.msgs:
				if !ok || m.Type != "frame" || m.Data != d || m.Key != (i == 0) {
					t.Errorf("the fast visitor's piece %d: %v (%v)", i, m, fast.err)
					return
				}
				got <- struct{}{}
			case <-time.After(testtime.Slack(20 * time.Second)):
				t.Errorf("the fast visitor waited for piece %d", i)
				return
			}
		}
	}()
	began := time.Now()
	for i, d := range data {
		if i >= ahead {
			select {
			case <-got:
			case <-time.After(testtime.Slack(20 * time.Second)):
				wg.Wait()
				t.Fatalf("the fast visitor never got piece %d", i-ahead)
			}
		}
		p.frame(id, i == 0, false, d)
	}
	sent := time.Since(began)
	wg.Wait()
	if t.Failed() {
		t.FailNow()
	}
	if sent > testtime.Slack(15*time.Second) {
		t.Fatalf("the device took %v to send, held up by the slow visitor", sent)
	}
	// The relay cut the slow visitor, which reads what was written to it
	// before, then 1013.
	for deadline := time.Now().Add(testtime.Slack(10 * time.Second)); ; time.Sleep(5 * time.Millisecond) {
		cut := false
		st.share.pmu.Lock()
		for v := range st.share.channels[id].visitors {
			v.qmu.Lock()
			cut = cut || v.closeCode == websocket.StatusTryAgainLater
			v.qmu.Unlock()
		}
		st.share.pmu.Unlock()
		if cut {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("the slow visitor was never cut")
		}
	}
	if code := slow.closedWith(); code != websocket.StatusTryAgainLater {
		t.Fatalf("the slow visitor was closed with %v, want 1013", code)
	}
	p.expectVisitors(id, 1)
	// It comes back and follows from a fresh key batch.
	again := st.follow(id)
	again.expectState(true)
	p.expectSnapshot(id)
	fresh := piece("fresh", 100)
	p.frame(id, true, false, fresh)
	again.expectPiece(true, false, fresh)
	fast.expectPiece(true, false, fresh)
	// The queue dropped when the slow visitor fell behind went back to the
	// pool, and so did everything the others took.
	waitPoolEmpty(t, st.share)
}

func TestPresentEndsAndTellsVisitorsWhy(t *testing.T) {
	t.Run("the device stops", func(t *testing.T) {
		st := newShareTest(t, shareTestHost)
		p, id := st.presenting("stops")
		v := st.follow(id)
		v.expectState(true)
		p.send(map[string]any{"type": "stop", "link": id, "reason": "stopped"})
		v.expectEnd(presentStopped)
	})
	t.Run("the person's dashboard went away", func(t *testing.T) {
		st := newShareTest(t, shareTestHost)
		p, id := st.presenting("dashboard gone")
		v := st.follow(id)
		v.expectState(true)
		p.send(map[string]any{"type": "stop", "link": id, "reason": "presenter-gone"})
		v.expectEnd(presentPresenterGone)
	})
	t.Run("the device withdraws the link", func(t *testing.T) {
		st := newShareTest(t, shareTestHost)
		proof, id := testProof("withdrawn")
		p := st.device()
		p.announce(proof)
		st.waitAnnounced(id, 1)
		p.present(id)
		v := st.follow(id)
		v.expectState(true)
		p.send(map[string]any{"type": "withdraw", "proofs": []string{proof}})
		v.expectEnd(presentLinkEnded)
	})
	t.Run("the device's connection is lost", func(t *testing.T) {
		st := newShareTest(t, shareTestHost)
		p, id := st.presenting("connection lost")
		v := st.follow(id)
		v.expectState(true)
		p.conn.CloseNow()
		v.expectEnd(presentPresenterGone)
	})
	t.Run("the device stops answering pings", func(t *testing.T) {
		st := newShareTestWith(t, shareTestHost, func(s *shareRelay) {
			s.pingEvery, s.pingWait = 50*time.Millisecond, 50*time.Millisecond
		})
		// A device that reads nothing answers no ping.
		proof, id := testProof("silent device")
		p := st.provider()
		p.announce(proof)
		st.waitAnnounced(id, 1)
		v := st.follow(id)
		v.expectState(false)
		p.present(id)
		v.expectState(true)
		v.expectEnd(presentPresenterGone)
	})
	t.Run("the operator takes the link down", func(t *testing.T) {
		st, list := newBlockShareTest(t, "# nothing yet\n")
		p, id := st.presenting("taken down")
		v := st.follow(id)
		v.expectState(true)
		writeTokens(t, list, "# reported\n"+id+"\n")
		st.share.refreshBlocks()
		v.expectEnd(presentLinkEnded)
		if code := v.closedWith(); code != websocket.StatusNormalClosure {
			t.Fatalf("the visitor of a link taken down was closed with %v, want 1000", code)
		}
		if status := st.refused(id, nil); status != http.StatusGone {
			t.Fatalf("a new visitor of a link taken down got %d, want 410", status)
		}
		// The device is told, and presenting it again does nothing.
		for {
			m := p.told()
			if m.Type == "ended" {
				if m.Link != id || m.Reason != presentLinkEnded {
					t.Fatalf("the device was told %v", m)
				}
				break
			}
			if m.Type != "visitors" && m.Type != "snapshot" {
				t.Fatalf("the device was told %v", m)
			}
		}
		p.present(id)
		// The read loop took it once it takes the next announce.
		more, moreID := testProof("after the takedown")
		p.announce(more)
		st.waitAnnounced(moreID, 1)
		noChannel := func(when string) {
			t.Helper()
			st.share.pmu.Lock()
			ch := st.share.channels[id]
			st.share.pmu.Unlock()
			if ch != nil {
				t.Fatalf("a channel of a link taken down is there %s: %+v", when, ch)
			}
		}
		noChannel("after a present")
		if told := p.toldWithin(200 * time.Millisecond); len(told) != 0 {
			t.Fatalf("presenting a link taken down told the device %v", told)
		}
		p.frame(id, true, false, piece("ignored", 10))
		p.send(map[string]any{"type": "stop", "link": id})
		again, againID := testProof("after the stop")
		p.announce(again)
		st.waitAnnounced(againID, 1)
		noChannel("after a stop")
	})
}

func (st *shareTest) followers(id string) int {
	st.share.pmu.Lock()
	defer st.share.pmu.Unlock()
	if ch := st.share.channels[id]; ch != nil {
		return len(ch.visitors)
	}
	return 0
}

func TestPresentationsMeetAtTheLinksHome(t *testing.T) {
	a, b, c := newShareInstance(t), newShareInstance(t), newShareInstance(t)
	a.st.share.presentPlace = 20 * time.Millisecond
	listAll(a.testInstance, b.testInstance, c.testInstance)
	members := membersOf(a.testInstance)
	if len(members) != 3 {
		t.Fatalf("members %v", members)
	}
	// One link homed at another instance than the device's, one at the
	// device's own; the visitors come to the third, and to the device's.
	far, farID := linkHomedAt(t, "present far", b.addr, members)
	near, nearID := linkHomedAt(t, "present near", a.addr, members)
	d := a.st.device()
	d.announce(far, near)
	a.st.waitAnnounced(farID, 1)
	a.st.waitAnnounced(nearID, 1)
	if !a.registerAll() {
		t.Fatal("registering the links failed")
	}

	onC := c.st.follow(farID)
	onC.expectState(false)
	d.present(farID)
	onC.expectState(true)
	d.expectVisitors(farID, 1)
	onA := a.st.follow(farID)
	onA.expectState(true)
	d.expectVisitors(farID, 2)
	d.expectSnapshot(farID)
	key := piece("far key", 2000)
	d.frame(farID, true, false, key)
	onC.expectPiece(true, false, key)
	onA.expectPiece(true, false, key)
	if b.st.followers(farID) != 2 || a.st.followers(farID) != 0 || c.st.followers(farID) != 0 {
		t.Fatalf("the channel's visitors are not all at the link's home: a %d, b %d, c %d",
			a.st.followers(farID), b.st.followers(farID), c.st.followers(farID))
	}
	d.send(map[string]any{"type": "stop", "link": farID})
	onC.expectEnd(presentStopped)
	onA.expectEnd(presentStopped)
	// What went to the home and to its visitors is back in every pool.
	for _, in := range []*shareInstance{a, b, c} {
		waitPoolEmpty(t, in.st.share)
	}

	// The link homed at the device's own instance is served there.
	nearC := c.st.follow(nearID)
	nearC.expectState(false)
	d.present(nearID)
	nearC.expectState(true)
	d.expectVisitors(nearID, 1)
	d.frame(nearID, true, false, key)
	nearC.expectPiece(true, false, key)
	if a.st.followers(nearID) != 1 {
		t.Fatal("the near link's channel is not at its home, the device's instance")
	}

	// The device's connection is lost: both Presentations end, the far
	// one at its home too.
	d.present(farID)
	onC.expectState(true)
	onA.expectState(true)
	d.conn.CloseNow()
	nearC.expectEnd(presentPresenterGone)
	onC.expectEnd(presentPresenterGone)
	onA.expectEnd(presentPresenterGone)

	// A new connection presents again; then the link's home leaves the
	// members. The device's instance moves the stream to the new home, the
	// old home closes its visitors with 1012, and they find it there.
	d = a.st.device()
	d.announce(far)
	a.st.waitAnnounced(farID, 1)
	d.present(farID)
	onC.expectState(true)
	onA.expectState(true)
	d.expectVisitors(farID, 2)
	*a.listed, *c.listed = []string{a.addr, c.addr}, []string{a.addr, c.addr}
	a.refresh()
	c.refresh()
	if code := onC.closedWith(); code != websocket.StatusServiceRestart {
		t.Fatalf("a visitor of the old home was closed with %v, want 1012", code)
	}
	newHome := relayHome("link:"+farID, []string{a.addr, c.addr})
	// The new home may hear of the device after the visitor comes back.
	back := c.st.follow(farID)
	if m := back.next(); m.Type != "state" || m.Presenting == nil {
		t.Fatalf("the visitor got %v first, want its state", m)
	} else if !*m.Presenting {
		back.expectState(true)
	}
	d.expectSnapshot(farID)
	moved := piece("moved", 500)
	d.frame(farID, true, false, moved)
	back.expectPiece(true, false, moved)
	at := a
	if newHome == c.addr {
		at = c
	}
	if at.st.followers(farID) != 1 || b.st.followers(farID) != 0 {
		t.Fatalf("the channel did not move to the new home %s", newHome)
	}
}

// A burst of visitors at another instance than the link's home all reach
// the home: the forwards' handshakes wait their turn rather than being
// refused by the home's limit per address, which looked like the home
// being down and scattered the visitors over instances without the channel.
func TestPresentationsTakeABurstOfVisitorsAtAnotherInstance(t *testing.T) {
	a, b, c := newShareInstance(t), newShareInstance(t), newShareInstance(t)
	listAll(a.testInstance, b.testInstance, c.testInstance)
	members := membersOf(a.testInstance)
	far, farID := linkHomedAt(t, "burst far", b.addr, members)
	d := a.st.device()
	d.announce(far)
	a.st.waitAnnounced(farID, 1)
	if !a.registerAll() {
		t.Fatal("registering the link failed")
	}
	d.present(farID)
	const visitors = 40
	var wg sync.WaitGroup
	failed := make(chan error, visitors)
	for range visitors {
		wg.Add(1)
		go func() {
			defer wg.Done()
			ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
			defer cancel()
			conn, _, err := followDial(ctx, c.st.srv.Listener.Addr().String(), farID, nil, 0)
			if err != nil {
				failed <- err
				return
			}
			t.Cleanup(func() { conn.CloseNow() })
		}()
	}
	wg.Wait()
	close(failed)
	for err := range failed {
		t.Fatalf("a visitor could not follow: %v", err)
	}
	b.st.waitFollowers(farID, visitors)
	if got := membersOf(c.testInstance); len(got) != 3 {
		t.Fatalf("the visitors' instance left an instance out: %v", got)
	}
	if a.st.followers(farID) != 0 || c.st.followers(farID) != 0 {
		t.Fatalf("visitors followed away from the home: a %d, c %d", a.st.followers(farID), c.st.followers(farID))
	}
}
