package cmd

import (
	"context"
	"fmt"
	"math"
	"net"
	"net/http/httptest"
	"net/netip"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/hunter/imprint/internal/testtime"
	"nhooyr.io/websocket"
)

// number is the number the relay gave the visitor's connection, from the
// welcome that must be the first message it got.
func (v *testVisitor) number() int {
	v.t.Helper()
	v.reading()
	select {
	case <-v.first:
	case <-time.After(testtime.Slack(10 * time.Second)):
		v.t.Fatal("nothing came for the visitor")
	}
	if v.id == 0 {
		v.t.Fatal("the visitor's first message was no welcome")
	}
	return v.id
}

func (v *testVisitor) write(kind websocket.MessageType, frame []byte) {
	v.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(5*time.Second))
	defer cancel()
	if err := v.conn.Write(ctx, kind, frame); err != nil {
		v.t.Fatalf("the visitor could not send %q: %v", short(string(frame)), err)
	}
}

// say sends one sealed-looking presence message.
func (v *testVisitor) say(data string) {
	v.t.Helper()
	v.write(websocket.MessageText, []byte(`{"type":"presence","data":"`+data+`"}`))
}

// presenceFrame is a presence frame of exactly size bytes, and its data.
func presenceFrame(label string, size int) ([]byte, string) {
	data := piece(label, size-len(`{"type":"presence","data":""}`))
	return []byte(`{"type":"presence","data":"` + data + `"}`), data
}

// closedWithin reads until the relay closes the visitor, within wait, and
// returns its code.
func (v *testVisitor) closedWithin(wait time.Duration) websocket.StatusCode {
	v.t.Helper()
	v.reading()
	deadline := time.After(wait)
	for {
		select {
		case _, ok := <-v.msgs:
			if !ok {
				return websocket.CloseStatus(v.err)
			}
		case <-deadline:
			v.t.Fatalf("the relay kept the visitor for %v", wait)
		}
	}
}

// heard is the next presence or gone message the device is told of link
// id, skipping snapshot requests and counts.
func (d *testDevice) heard(id string) presentTestMessage {
	d.t.Helper()
	for range 100 {
		m := d.told()
		if !channelMessage(m, id) {
			d.t.Fatalf("the relay told the device %v", m)
		}
		if m.Type == "presence" || m.Type == "gone" {
			return m
		}
	}
	d.t.Fatal("the device heard no presence")
	return presentTestMessage{}
}

func (d *testDevice) expectPresence(id string, from int, data string) {
	d.t.Helper()
	if m := d.heard(id); m.Type != "presence" || m.From == nil || *m.From != from || m.Data != data {
		d.t.Fatalf("the device heard %v, want presence from %d with %s", m, from, short(data))
	}
}

func (d *testDevice) expectGone(id string, from int) {
	d.t.Helper()
	if m := d.heard(id); m.Type != "gone" || m.From == nil || *m.From != from || m.Data != "" {
		d.t.Fatalf("the device heard %v, want %d gone", m, from)
	}
}

// hearsNoPresence checks that the device is told of no visitor's presence
// or leaving within wait.
func (d *testDevice) hearsNoPresence(wait time.Duration) {
	d.t.Helper()
	for _, m := range d.toldWithin(wait) {
		if m.Type == "presence" || m.Type == "gone" {
			d.t.Fatalf("the device heard %v", m)
		}
	}
}

func TestPresenceWelcomesEachVisitorFirstWithANumberOfItsOwn(t *testing.T) {
	// The numbers drawn: a taken one is drawn again.
	var mu sync.Mutex
	draws := []int{7, 7, 7, 42, 7}
	st := newShareTestWith(t, shareTestHost, func(s *shareRelay) {
		s.presence.draw = func() int {
			mu.Lock()
			defer mu.Unlock()
			if len(draws) == 0 {
				t.Error("a number was drawn more often than the test expects")
				return 1000
			}
			n := draws[0]
			draws = draws[1:]
			return n
		}
	})
	proof, id := testProof("welcome")
	d := st.device()
	d.announce(proof)
	st.waitAnnounced(id, 1)

	// Before a Presentation and during one, the welcome comes first.
	first := st.follow(id)
	if n := first.number(); n != 7 {
		t.Fatalf("the first visitor is %d, want 7", n)
	}
	first.expectState(false)
	d.present(id)
	first.expectState(true)
	second := st.follow(id)
	if n := second.number(); n != 42 {
		t.Fatalf("the second visitor is %d, want 42: 7 is taken", n)
	}
	second.expectState(true)

	// A number is the connection's only while it lasts.
	first.conn.Close(websocket.StatusNormalClosure, "")
	st.waitFollowers(id, 1)
	third := st.follow(id)
	if n := third.number(); n != 7 {
		t.Fatalf("the third visitor is %d, want 7 again, its connection gone", n)
	}
	third.expectState(true)
	if len(draws) != 0 {
		t.Fatalf("numbers %v were never drawn", draws)
	}
}

func TestPresenceNumbersAreRandomFromOneToMaxInt32(t *testing.T) {
	var p presentPresence
	seen := make(map[int]bool)
	for range 100000 {
		n := p.drawID()
		if n < 1 || n > math.MaxInt32 {
			t.Fatalf("drew %d, outside 1 to 2147483647", n)
		}
		seen[n] = true
	}
	if len(seen) < 99000 {
		t.Fatalf("100,000 draws gave %d numbers: not random", len(seen))
	}
}

// talkAndLeave has a new visitor of link id at st say data and leave, and
// waits until home, where the link's visitors meet, saw it leave, after
// reading what it said; stay is how many visitors are left there.
func (st *shareTest) talkAndLeave(home *shareTest, id string, stay int, data string) {
	st.t.Helper()
	v := st.follow(id)
	v.number()
	v.say(data)
	v.conn.Close(websocket.StatusNormalClosure, "")
	home.waitFollowers(id, stay)
}

func TestPresenceReachesOnlyThePresentingConnection(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("presence reaches")
	first, second := st.device(), st.device()
	first.announce(proof)
	second.announce(proof)
	st.waitAnnounced(id, 2)
	v := st.follow(id)
	n := v.number()
	v.expectState(false)

	// While nobody presents, presence goes nowhere: the relay read what
	// one visitor said before it saw that visitor leave.
	st.talkAndLeave(st, id, 1, piece("unheard", 40))
	first.present(id)
	v.expectState(true)
	heard := piece("heard by the presenter", 60)
	v.say(heard)
	first.expectPresence(id, n, heard)
	second.hearsNoPresence(300 * time.Millisecond)

	// Another connection takes the Presentation over: the presence is its.
	second.present(id)
	second.expectVisitors(id, 1)
	taken := piece("taken over", 60)
	v.say(taken)
	second.expectPresence(id, n, taken)
	first.hearsNoPresence(300 * time.Millisecond)

	// Once it stops, presence goes nowhere again.
	second.send(map[string]any{"type": "stop", "link": id})
	v.expectEnd(presentStopped)
	st.talkAndLeave(st, id, 1, piece("after the stop", 40))
	second.present(id)
	v.expectState(true)
	again := piece("presented again", 60)
	v.say(again)
	second.expectPresence(id, n, again)
	first.hearsNoPresence(300 * time.Millisecond)
}

func TestPresenceTellsThePresenterWhoLeft(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	d, id := st.presenting("gone")
	a, b, c := st.follow(id), st.follow(id), st.follow(id)
	na, nb := a.number(), b.number()
	for _, v := range []*testVisitor{a, b, c} {
		v.expectState(true)
	}
	d.expectVisitors(id, 3)
	hello := piece("hello", 50)
	a.say(hello)
	d.expectPresence(id, na, hello)
	a.conn.Close(websocket.StatusNormalClosure, "")
	d.expectGone(id, na)

	// One the relay closes for breaking the rules is gone too.
	b.write(websocket.MessageBinary, []byte(`{"type":"presence","data":"abc"}`))
	if code := b.closedWith(); code != websocket.StatusPolicyViolation {
		t.Fatalf("a visitor who sent a binary frame was closed with %v, want 1008", code)
	}
	d.expectGone(id, nb)

	// One who leaves while nobody presents is not: there is nobody to tell.
	d.send(map[string]any{"type": "stop", "link": id})
	c.expectEnd(presentStopped)
	c.conn.Close(websocket.StatusNormalClosure, "")
	st.waitFollowers(id, 0)
	d.present(id)
	d.hearsNoPresence(300 * time.Millisecond)
}

// fakeSource records what a channel passes its presenter.
type fakeSource struct {
	mu     sync.Mutex
	passed []string
}

func (f *fakeSource) tell([]byte) {}

func (f *fakeSource) pass(message []byte, gone bool) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.passed = append(f.passed, string(message))
}

// Nothing of a visitor follows its gone. A frame the read loop finishes
// between the visitor's leaving and its close (the close handshake reads
// whatever comes later) is dropped, though no client can aim at that
// moment: the channel is driven here as servePresent drives it.
func TestPresenceDropsWhatAVisitorSaysAfterItLeft(t *testing.T) {
	s := newShareRelay(shareTestHost)
	_, id := testProof("after it left")
	v, status := s.reserveVisitor(id, netip.MustParseAddr("192.0.2.1"))
	if v == nil {
		t.Fatalf("no place for the visitor: %d", status)
	}
	src := &fakeSource{}
	s.startChannel(src, id)
	s.joinVisitor(v)
	s.passPresence(v, "YmVmb3Jl")
	s.leaveVisitor(v)
	s.passPresence(v, "YWZ0ZXI")
	s.releaseVisitor(v)
	src.mu.Lock()
	defer src.mu.Unlock()
	want := []string{string(presentPresenceMessage(id, v.id, "YmVmb3Jl")), string(presentGoneMessage(id, v.id))}
	if strings.Join(src.passed, "\n") != strings.Join(want, "\n") {
		t.Fatalf("the presenter was passed %q, want %q", src.passed, want)
	}
}

func TestPresenceClosesVisitorsWhoBreakTheRules(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	tooBig, _ := presenceFrame("too big", presentPresenceLimit+1)
	for name, c := range map[string]struct {
		kind  websocket.MessageType
		frame string
		code  websocket.StatusCode
	}{
		"over 1 KiB":         {websocket.MessageText, string(tooBig), websocket.StatusMessageTooBig},
		"a binary frame":     {websocket.MessageBinary, `{"type":"presence","data":"abc"}`, websocket.StatusPolicyViolation},
		"another type":       {websocket.MessageText, `{"type":"hello","data":"abc"}`, websocket.StatusPolicyViolation},
		"no type":            {websocket.MessageText, `{"data":"abc","name":"x"}`, websocket.StatusPolicyViolation},
		"no data":            {websocket.MessageText, `{"type":"presence"}`, websocket.StatusPolicyViolation},
		"empty data":         {websocket.MessageText, `{"type":"presence","data":""}`, websocket.StatusPolicyViolation},
		"null data":          {websocket.MessageText, `{"type":"presence","data":null}`, websocket.StatusPolicyViolation},
		"data not text":      {websocket.MessageText, `{"type":"presence","data":42}`, websocket.StatusPolicyViolation},
		"padded data":        {websocket.MessageText, `{"type":"presence","data":"QUJD=="}`, websocket.StatusPolicyViolation},
		"standard base64":    {websocket.MessageText, `{"type":"presence","data":"ab+/"}`, websocket.StatusPolicyViolation},
		"another member":     {websocket.MessageText, `{"type":"presence","data":"abc","from":1}`, websocket.StatusPolicyViolation},
		"capitalised":        {websocket.MessageText, `{"Type":"presence","Data":"abc"}`, websocket.StatusPolicyViolation},
		"not JSON":           {websocket.MessageText, `presence abc`, websocket.StatusPolicyViolation},
		"an array":           {websocket.MessageText, `["presence","abc"]`, websocket.StatusPolicyViolation},
		"null":               {websocket.MessageText, `null`, websocket.StatusPolicyViolation},
		"two messages":       {websocket.MessageText, `{"type":"presence","data":"abc"}{"type":"presence","data":"abc"}`, websocket.StatusPolicyViolation},
		"escaped into shape": {websocket.MessageText, `{"type":"presence","data":"ab+"}`, websocket.StatusPolicyViolation},
	} {
		t.Run(name, func(t *testing.T) {
			d, id := st.presenting("rules " + name)
			v := st.follow(id)
			n := v.number()
			v.expectState(true)
			d.expectVisitors(id, 1)
			v.write(c.kind, []byte(c.frame))
			if code := v.closedWith(); code != c.code {
				t.Fatalf("closed with %v, want %v", code, c.code)
			}
			// Nothing of it reached the device, which hears that it left.
			d.expectGone(id, n)
		})
	}
	// A frame of exactly 1 KiB passes whole, and so do JSON escapes that
	// spell base64url.
	d, id := st.presenting("exactly 1 KiB")
	v := st.follow(id)
	n := v.number()
	v.expectState(true)
	full, data := presenceFrame("full", presentPresenceLimit)
	v.write(websocket.MessageText, full)
	d.expectPresence(id, n, data)
	v.write(websocket.MessageText, []byte(`{"data":"abc","type":"presence"}`))
	d.expectPresence(id, n, "abc")
}

// testClock is the clock of the visitors' token buckets, which a test moves.
type testClock struct{ ns atomic.Int64 }

func newTestClock() *testClock {
	c := &testClock{}
	c.ns.Store(time.Date(2026, 12, 13, 12, 0, 0, 0, time.UTC).UnixNano())
	return c
}

func (c *testClock) now() time.Time          { return time.Unix(0, c.ns.Load()) }
func (c *testClock) add(d time.Duration)     { c.ns.Add(int64(d)) }
func bucketFrame(round string, i int) string { return piece(fmt.Sprintf("%s %03d ", round, i), 30) }

// Each visitor has a token bucket of 60 frames, refilled 20 a second; a
// frame that finds it empty closes the socket. The clock stands still
// unless the test moves it, so each frame comes exactly when it says.
func TestPresenceRateIsABucketOfSixtyRefilledTwentyASecond(t *testing.T) {
	following := func(t *testing.T) (*testClock, *testDevice, *testVisitor, string, int) {
		clock := newTestClock()
		st := newShareTestWith(t, shareTestHost, func(s *shareRelay) { s.presence.clock = clock.now })
		d, id := st.presenting("bucket")
		v := st.follow(id)
		n := v.number()
		v.expectState(true)
		d.expectVisitors(id, 1)
		return clock, d, v, id, n
	}
	// burst sends count frames at once, and checks the device got them.
	burst := func(t *testing.T, d *testDevice, v *testVisitor, id string, n int, round string, count int) {
		t.Helper()
		for i := range count {
			v.say(bucketFrame(round, i))
		}
		for i := range count {
			d.expectPresence(id, n, bucketFrame(round, i))
		}
	}
	oneTooMany := func(t *testing.T, d *testDevice, v *testVisitor, id string, n int) {
		t.Helper()
		v.say(bucketFrame("one too many", 0))
		if code := v.closedWith(); code != websocket.StatusPolicyViolation {
			t.Fatalf("a frame that found the bucket empty closed the visitor with %v, want 1008", code)
		}
		d.expectGone(id, n)
	}
	t.Run("sixty at once, then one too many", func(t *testing.T) {
		_, d, v, id, n := following(t)
		burst(t, d, v, id, n, "at once", presentPresenceBurst)
		oneTooMany(t, d, v, id, n)
	})
	t.Run("twenty a second from an empty bucket", func(t *testing.T) {
		clock, d, v, id, n := following(t)
		burst(t, d, v, id, n, "emptying", presentPresenceBurst)
		// Five seconds, each frame as its token comes: the device got
		// each before the clock moves on, so the relay read it then.
		for i := range 5 * presentPresenceRate {
			clock.add(time.Second / presentPresenceRate)
			v.say(bucketFrame("steady", i))
			d.expectPresence(id, n, bucketFrame("steady", i))
		}
		oneTooMany(t, d, v, id, n) // the bucket was at its last token
	})
	t.Run("twenty after a quiet second", func(t *testing.T) {
		clock, d, v, id, n := following(t)
		burst(t, d, v, id, n, "emptying", presentPresenceBurst)
		clock.add(time.Second)
		burst(t, d, v, id, n, "after a second", presentPresenceRate)
		oneTooMany(t, d, v, id, n)
	})
}

// On the real clock, a visitor sending at the refill rate for seconds, and
// then a stall's worth of frames at once, stays.
func TestPresenceTakesASteadyRateAndThenABurst(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	d, id := st.presenting("steady then a burst")
	v := st.follow(id)
	n := v.number()
	v.expectState(true)
	d.expectVisitors(id, 1)
	steady := 3 * presentPresenceRate
	for i := range steady {
		v.say(bucketFrame("steady", i))
		time.Sleep(time.Second / presentPresenceRate)
	}
	const bunched = 50
	for i := range bunched {
		v.say(bucketFrame("bunched", i))
	}
	for i := range steady {
		d.expectPresence(id, n, bucketFrame("steady", i))
	}
	for i := range bunched {
		d.expectPresence(id, n, bucketFrame("bunched", i))
	}
	d.hearsNoPresence(300 * time.Millisecond) // nor its gone: it stays
}

// writeGate holds up the relay's writes to the first connection it
// accepts while it is shut, as the downlink of a device that takes nothing
// would.
type writeGate struct {
	net.Listener
	once sync.Once

	mu   sync.Mutex
	open chan struct{} // closed while writes pass
}

func newWriteGate(l net.Listener) *writeGate {
	open := make(chan struct{})
	close(open)
	return &writeGate{Listener: l, open: open}
}

func (g *writeGate) Accept() (net.Conn, error) {
	conn, err := g.Listener.Accept()
	if err != nil {
		return nil, err
	}
	first := false
	g.once.Do(func() { first = true })
	if !first {
		return conn, nil
	}
	return &gatedConn{Conn: conn, gate: g, closed: make(chan struct{})}, nil
}

func (g *writeGate) shut() {
	g.mu.Lock()
	defer g.mu.Unlock()
	g.open = make(chan struct{})
}

func (g *writeGate) release() {
	g.mu.Lock()
	defer g.mu.Unlock()
	close(g.open)
}

func (g *writeGate) opened() <-chan struct{} {
	g.mu.Lock()
	defer g.mu.Unlock()
	return g.open
}

type gatedConn struct {
	net.Conn
	gate      *writeGate
	closeOnce sync.Once
	closed    chan struct{}
}

func (c *gatedConn) Write(p []byte) (int, error) {
	select {
	case <-c.gate.opened():
	case <-c.closed:
		return 0, net.ErrClosed
	}
	return c.Conn.Write(p)
}

func (c *gatedConn) Close() error {
	c.closeOnce.Do(func() { close(c.closed) })
	return c.Conn.Close()
}

// A device that takes nothing holds up neither the visitors who talk nor
// the pieces it sends: presence that does not fit what waits for it is
// dropped, a visitor's gone is kept, and what reaches the device comes in
// the order it was sent.
func TestPresenceDropsRatherThanWaitForASlowDevice(t *testing.T) {
	const queue = 8 << 10
	share := newShareRelay(shareTestHost)
	share.presence.queue = queue
	srv := httptest.NewUnstartedServer(share.handler(relayMux("v1.2.3", relayPage, share, nil)))
	gate := newWriteGate(srv.Listener)
	srv.Listener = gate
	srv.Start()
	t.Cleanup(srv.Close)
	st := &shareTest{t: t, share: share, srv: srv}

	proof, id := testProof("slow device")
	d := st.device() // the first connection: the gate holds up what it is sent
	d.announce(proof)
	st.waitAnnounced(id, 1)
	d.present(id)
	d.expectVisitors(id, 0)
	watcher := st.follow(id)
	watcher.number()
	watcher.expectState(true)
	const talkers = 5
	visitors := make([]*testVisitor, talkers)
	who := make(map[int]int) // a visitor's number → its index
	for i := range visitors {
		visitors[i] = st.follow(id)
		who[visitors[i].number()] = i
		visitors[i].expectState(true)
	}
	d.expectVisitors(id, 1+talkers)

	// The device's downlink stops; each visitor sends 20 of the largest
	// frames, as many as a second takes: far more than the queue.
	gate.shut()
	sent := make(map[string][2]int) // data → visitor, frame
	for i, v := range visitors {
		for k := range presentPresenceRate {
			frame, data := presenceFrame(fmt.Sprintf("visitor %d frame %02d ", i, k), presentPresenceLimit)
			sent[data] = [2]int{i, k}
			v.write(websocket.MessageText, frame)
		}
	}

	// The device's pieces still reach the visitors.
	moving := piece("still moving", 200)
	d.frame(id, true, false, moving)
	watcher.expectPiece(true, false, moving)
	// A visitor's read loop still reads: its next frame closes it at once.
	visitors[0].write(websocket.MessageBinary, []byte("binary"))
	if code := visitors[0].closedWithin(testtime.Slack(5 * time.Second)); code != websocket.StatusPolicyViolation {
		t.Fatalf("a talking visitor was closed with %v, want 1008", code)
	}
	st.waitFollowers(id, talkers) // the watcher and four talkers
	// What waits for the device is its queue, full, and past it the gone.
	_, largest := presenceFrame("x", presentPresenceLimit)
	cost := int64(len(presentPresenceMessage(id, 1<<30, largest))) + presentQueueOverhead
	least := int64(len(presentPresenceMessage(id, 1, largest))) + presentQueueOverhead
	gone := int64(len(presentGoneMessage(id, 1<<30))) + presentQueueOverhead
	if held := share.presence.held.Load(); held > queue+gone || held < queue-cost {
		t.Fatalf("%d bytes of presence wait for the device; want its queue of %d full, and a gone", held, queue)
	}

	// The device takes what was kept, in order, and the gone.
	gate.release()
	got := 0
	last := make(map[int]int) // visitor → its last frame heard
	for i := range talkers {
		last[i] = -1
	}
	for {
		m := d.heard(id)
		if m.Type == "gone" {
			if m.From == nil || who[*m.From] != 0 {
				t.Fatalf("the device heard %v, want visitor 0 gone", m)
			}
			break
		}
		from, ok := sent[m.Data]
		if !ok || m.From == nil || who[*m.From] != from[0] {
			t.Fatalf("the device heard %v, which no visitor sent so", m)
		}
		if from[1] <= last[from[0]] {
			t.Fatalf("visitor %d's frame %d came after its frame %d", from[0], from[1], last[from[0]])
		}
		last[from[0]] = from[1]
		got++
	}
	// One was being written when the gate shut, and the queue took the
	// next few; the rest were dropped.
	if most := 1 + int(queue/least); got == 0 || got > most {
		t.Fatalf("the device heard %d of %d presence messages, want 1 to %d", got, len(sent), most)
	}
	for deadline := time.Now().Add(testtime.Slack(5 * time.Second)); share.presence.held.Load() != 0; time.Sleep(5 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatalf("%d bytes of presence are still held once the device took it all", share.presence.held.Load())
		}
	}
}

// The outbox drops presence past its own bound and anything past the
// instance's, keeps a gone past its own, and writes out in order.
func TestPresenceOutboxDropsWhatDoesNotFit(t *testing.T) {
	var presence presentPresence
	message := func(i int) []byte { return []byte(fmt.Sprintf("message %028d", i)) } // 100 with the overhead
	if cost := len(message(0)) + presentQueueOverhead; cost != 100 {
		t.Fatalf("a message costs %d", cost)
	}
	presence.queue, presence.all = 300, 1000
	writing := make(chan struct{}, 16)
	release := make(chan struct{})
	var mu sync.Mutex
	var wrote []string
	o := newPresentOutbox(&presence, func(m []byte) error {
		writing <- struct{}{}
		<-release
		mu.Lock()
		defer mu.Unlock()
		wrote = append(wrote, string(m))
		return nil
	})
	o.put(message(1), false)
	<-writing // being written: no longer queued
	for i := 2; i <= 5; i++ {
		o.put(message(i), false) // 5 does not fit
	}
	o.put(message(6), true) // a gone does
	if held := presence.held.Load(); held != 400 {
		t.Fatalf("held %d, want three messages and a gone", held)
	}
	// Two more outboxes take the rest of the instance's allowance; a third
	// gets nothing, a gone included.
	popped := make(chan struct{}, 16)
	other := newPresentOutbox(&presence, func([]byte) error { popped <- struct{}{}; <-release; return nil })
	another := newPresentOutbox(&presence, func([]byte) error { popped <- struct{}{}; <-release; return nil })
	other.put(message(10), false)
	another.put(message(20), false)
	<-popped
	<-popped // each writer took its first: no longer queued
	for i := 1; i < 4; i++ {
		other.put(message(10+i), false)
		another.put(message(20+i), false)
	}
	if held := presence.held.Load(); held != 1000 {
		t.Fatalf("held %d, want the instance's 1000", held)
	}
	last := newPresentOutbox(&presence, func([]byte) error { t.Error("wrote what had no room"); return nil })
	last.put(message(30), false)
	last.put(message(31), true)
	if held := presence.held.Load(); held != 1000 {
		t.Fatalf("held %d, want the instance's 1000", held)
	}

	close(release)
	for deadline := time.Now().Add(testtime.Slack(5 * time.Second)); presence.held.Load() != 0; time.Sleep(time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatalf("held %d once everything was written", presence.held.Load())
		}
	}
	for {
		mu.Lock()
		n := len(wrote)
		mu.Unlock()
		if n == 5 {
			break
		}
		time.Sleep(time.Millisecond)
	}
	want := []string{string(message(1)), string(message(2)), string(message(3)), string(message(4)), string(message(6))}
	if strings.Join(wrote, ",") != strings.Join(want, ",") {
		t.Fatalf("wrote %v, want %v", wrote, want)
	}

	// A closed outbox gives back what it held and takes nothing more.
	stuck := make(chan struct{})
	t.Cleanup(func() { close(stuck) })
	closing := newPresentOutbox(&presence, func([]byte) error { <-stuck; return nil })
	closing.put(message(40), false)
	closing.put(message(41), false)
	closing.close()
	closing.put(message(42), true)
	if held := presence.held.Load(); held != 0 {
		t.Fatalf("a closed outbox holds %d", held)
	}
}

func TestPresenceCrossesInstancesToThePresentingDevice(t *testing.T) {
	a, b, c := newShareInstance(t), newShareInstance(t), newShareInstance(t)
	listAll(a.testInstance, b.testInstance, c.testInstance)
	members := membersOf(a.testInstance)
	far, farID := linkHomedAt(t, "presence far", b.addr, members)
	d := a.st.device()
	d.announce(far)
	a.st.waitAnnounced(farID, 1)
	// A device at the link's home announced it too, and does not present.
	atHome := b.st.device()
	atHome.announce(far)
	b.st.waitAnnounced(farID, 1)
	if !a.registerAll() {
		t.Fatal("registering the link failed")
	}

	v := c.st.follow(farID) // forwarded to the home, b
	n := v.number()
	v.expectState(false)
	b.st.waitFollowers(farID, 1)
	// Nobody presents yet: what a visitor says goes nowhere.
	c.st.talkAndLeave(b.st, farID, 1, piece("before", 40))
	d.present(farID)
	v.expectState(true)
	d.expectVisitors(farID, 1)
	if b.st.followers(farID) != 1 {
		t.Fatal("the visitor is not at the link's home")
	}
	// The largest frame a visitor sends reaches the device whole, through
	// the home's stream to the device's instance.
	full, data := presenceFrame("across", presentPresenceLimit)
	v.write(websocket.MessageText, full)
	d.expectPresence(farID, n, data)
	v.conn.Close(websocket.StatusNormalClosure, "")
	d.expectGone(farID, n)
	atHome.hearsNoPresence(300 * time.Millisecond)
}

// When the link's home moves, the old home closes its visitors with 1012,
// and they come back to the new one under new numbers. The device is told
// each old number's gone, as for visitors who left, or it would show them
// twice until it forgot them after 30 seconds without a message.
func TestPresenceTellsTheDeviceWhomAMoveOfTheHomeClosed(t *testing.T) {
	instances := func(t *testing.T) (a, b, c *shareInstance) {
		a, b, c = newShareInstance(t), newShareInstance(t), newShareInstance(t)
		for _, in := range []*shareInstance{a, b, c} {
			in.st.share.presentPlace = 20 * time.Millisecond
		}
		return a, b, c
	}
	// presentedTo has the device at a present the link at its home,
	// followed by visitors that each said something the device heard, and
	// returns their numbers.
	presentedTo := func(t *testing.T, a, home *shareInstance, proof, id string, at ...*shareInstance) (*testDevice, []*testVisitor, []int) {
		d := a.st.device()
		d.announce(proof)
		a.st.waitAnnounced(id, 1)
		if !a.registerAll() {
			t.Fatal("registering the link failed")
		}
		d.present(id)
		home.st.waitPresented(id)
		var vs []*testVisitor
		var ns []int
		for i, in := range at {
			v := in.st.follow(id)
			n := v.number()
			v.expectState(true)
			d.expectVisitors(id, i+1)
			v.say("aGVsbG8")
			d.expectPresence(id, n, "aGVsbG8")
			vs, ns = append(vs, v), append(ns, n)
		}
		return d, vs, ns
	}
	closedAndGone := func(t *testing.T, d *testDevice, id string, vs []*testVisitor, ns []int) {
		t.Helper()
		for _, v := range vs {
			if code := v.closedWith(); code != websocket.StatusServiceRestart {
				t.Fatalf("a visitor of the old home was closed with %v, want 1012", code)
			}
		}
		want := map[int]bool{}
		for _, n := range ns {
			want[n] = true
		}
		for range ns {
			m := d.heard(id)
			if m.Type != "gone" || m.From == nil || !want[*m.From] {
				t.Fatalf("the device heard %v, want the gone of one of %v", m, ns)
			}
			delete(want, *m.From)
		}
		d.hearsNoPresence(300 * time.Millisecond) // and no gone twice
	}

	t.Run("home at another instance", func(t *testing.T) {
		a, b, c := instances(t)
		listAll(a.testInstance, b.testInstance, c.testInstance)
		proof, id := linkHomedAcross(t, "gone far", []string{a.addr, b.addr, c.addr}, b.addr,
			[]string{a.addr, c.addr}, c.addr)
		// Forwarded to b, from the device's instance and from a third.
		d, vs, ns := presentedTo(t, a, b, proof, id, a, c)
		if b.st.followers(id) != 2 {
			t.Fatal("the visitors are not at the link's home")
		}
		// b leaves the members a and c know: the device's instance stops
		// its stream at b with "moved", and b closes the visitors. Their
		// gones come over that stream, which b writes out before closing.
		*a.listed, *c.listed = []string{a.addr, c.addr}, []string{a.addr, c.addr}
		a.refresh()
		c.refresh()
		closedAndGone(t, d, id, vs, ns)
	})
	t.Run("home at the device's instance", func(t *testing.T) {
		a, b, c := instances(t)
		listAll(a.testInstance, b.testInstance)
		proof, id := linkHomedAcross(t, "gone near", []string{a.addr, b.addr}, a.addr,
			[]string{a.addr, b.addr, c.addr}, c.addr)
		d, vs, ns := presentedTo(t, a, a, proof, id, a, b)
		if a.st.followers(id) != 2 {
			t.Fatal("the visitors are not at the link's home")
		}
		// c joins and becomes the home: the route at a moves its
		// channel's visitors away.
		listAll(a.testInstance, b.testInstance, c.testInstance)
		closedAndGone(t, d, id, vs, ns)
	})
}
