package cmd

import (
	"testing"
	"time"

	"github.com/hunter/imprint/internal/testtime"
	"nhooyr.io/websocket"
)

// fakeHolder is a queue drawing on a pool, as a visitor or a stream to a
// link's home does.
type fakeHolder struct {
	pool *presentPool
	held int64
	open bool
	cuts int
}

func (f *fakeHolder) behind() (int64, bool) { return f.held, f.open }

func (f *fakeHolder) cut() {
	f.pool.release(f.held)
	f.held, f.open = 0, false
	f.cuts++
}

func (f *fakeHolder) take(n int64) bool {
	if !f.pool.charge(f, n) {
		return false
	}
	f.held += n
	return true
}

func TestPresentPoolCutsTheQueueFurthestBehind(t *testing.T) {
	p := newPresentPool(100)
	a, b, c := &fakeHolder{pool: p, open: true}, &fakeHolder{pool: p, open: true}, &fakeHolder{pool: p, open: true}
	for _, q := range []*fakeHolder{a, b, c} {
		p.add(q)
	}
	if !a.take(60) || !b.take(30) {
		t.Fatal("the pool refused what fits")
	}
	// No room for c: a, furthest behind, gives way.
	if !c.take(20) || a.cuts != 1 || b.cuts != 0 || p.held.Load() != 50 {
		t.Fatalf("cuts a %d b %d, held %d; want a cut and 50 held", a.cuts, b.cuts, p.held.Load())
	}
	// b would be furthest behind itself: it is refused, and nobody is cut.
	if b.take(80) || b.cuts+c.cuts != 0 || p.held.Load() != 50 {
		t.Fatalf("a queue that would be furthest behind was taken, or another cut: b %d c %d, held %d",
			b.cuts, c.cuts, p.held.Load())
	}
	// A queue gone from the pool is never cut for it, whatever it held;
	// and one no further behind than the newcomer would be is not either.
	p.remove(b)
	d := &fakeHolder{pool: p, open: true}
	p.add(d)
	if d.take(60) || b.cuts != 0 || c.cuts != 0 {
		t.Fatalf("taken, or b %d c %d cut; want a refusal and no cut", b.cuts, c.cuts)
	}
	p.release(b.held) // b's bytes come back
	if !d.take(60) || p.held.Load() != 80 {
		t.Fatalf("held %d; want 80", p.held.Load())
	}
}

// Thousands of presented links with a slow visitor each must not hold more
// than the pool: once it is full, the visitor furthest behind is closed
// with 1013 though its own queue had room, and the others keep up.
func TestPresentPoolBoundsEveryVisitorsQueue(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	st.share.presentQueue = 64 << 20 // far more than the pool: the pool cuts
	st.share.presentPool.limit = 2 << 20
	slowDevice, slowID := st.presenting("pool slow")
	slow := st.followWith(slowID, 16<<10) // reads nothing until it is asked
	fastDevice, fastID := st.presenting("pool fast")
	fast := st.follow(fastID)
	fast.expectState(true)
	st.waitFollowers(slowID, 1)
	big := piece("slow", 600<<10)
	for i := range 40 {
		slowDevice.frame(slowID, i == 0, false, big)
		if held := st.share.presentPool.held.Load(); held > st.share.presentPool.limit {
			t.Fatalf("the pool holds %d, over its %d", held, st.share.presentPool.limit)
		}
	}
	key := piece("fast", 1000)
	fastDevice.frame(fastID, true, false, key)
	fast.expectPiece(true, false, key)
	if code := slow.closedWith(); code != websocket.StatusTryAgainLater {
		t.Fatalf("the visitor furthest behind was closed with %v, want 1013", code)
	}
	// What visitors leave behind goes back to the pool.
	fast.conn.CloseNow()
	for deadline := time.Now().Add(testtime.Slack(10 * time.Second)); st.share.presentPool.held.Load() != 0; time.Sleep(5 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatalf("the pool still holds %d once its visitors left", st.share.presentPool.held.Load())
		}
	}
}

// What the device's instance holds for a link's home draws on the same
// pool: a stream to a home furthest behind starts over from a key batch,
// and one that ends gives its bytes back.
func TestPresentPoolBoundsStreamsToALinksHome(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	p := st.share.presentPool
	p.limit = 1 << 20
	route := &presentRoute{s: st.share, link: "pool home"}
	up := &presentUpstream{route: route, pool: p, ready: make(chan struct{}, 1), stopped: make(chan struct{})}
	p.add(up)
	visitor := &fakeHolder{pool: p, open: true}
	p.add(visitor)
	if !visitor.take(700 << 10) {
		t.Fatal("the pool refused what fits")
	}
	up.send(make([]byte, 400<<10)) // the visitor, further behind, gives way
	if visitor.cuts != 1 || up.fresh {
		t.Fatalf("visitor cuts %d, stream fresh %v; want the visitor cut", visitor.cuts, up.fresh)
	}
	up.send(make([]byte, 800<<10)) // the stream is furthest behind now
	if !up.fresh || up.held != 0 || p.held.Load() != 0 {
		t.Fatalf("stream fresh %v holding %d, pool %d; want it started over and nothing held",
			up.fresh, up.held, p.held.Load())
	}
	up.send(make([]byte, 100<<10))
	st.share.presentUpstream = 150 << 10 // the next piece overflows the stream's queue
	up.send(make([]byte, 100<<10))
	if !up.fresh || up.held != 0 || p.held.Load() != 0 {
		t.Fatalf("stream fresh %v holding %d, pool %d; want an overflowed stream to start over holding nothing",
			up.fresh, up.held, p.held.Load())
	}
	up.send(make([]byte, 100<<10))
	up.end(presentStopped)
	if p.held.Load() != 0 {
		t.Fatalf("an ended stream still holds %d of the pool", p.held.Load())
	}
}

// A visitor that leaves gives back what still waited for it.
func TestPresentPoolGetsBackWhatALeavingVisitorHeld(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	st.share.presentQueue = 64 << 20
	d, id := st.presenting("pool leaving")
	slow := st.followWith(id, 16<<10) // reads nothing
	st.waitFollowers(id, 1)
	big := piece("leaving", 600<<10)
	for i := range 20 {
		d.frame(id, i == 0, false, big)
	}
	pool := st.share.presentPool
	for deadline := time.Now().Add(testtime.Slack(10 * time.Second)); pool.held.Load() < 4<<20; time.Sleep(5 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatalf("the slow visitor's queue holds only %d", pool.held.Load())
		}
	}
	slow.conn.CloseNow()
	for deadline := time.Now().Add(testtime.Slack(10 * time.Second)); pool.held.Load() != 0; time.Sleep(5 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatalf("the pool still holds %d once the visitor left", pool.held.Load())
		}
	}
}

// A piece fanned out to many visitors is held in the pool once: twenty
// visitors who wait for the same four pieces hold the pool to the pieces'
// own bytes, so none is cut while each stays within its own queue, which
// counts every piece in full; what they take goes back to the pool.
func TestPresentPoolHoldsAPieceSharedByVisitorsOnce(t *testing.T) {
	pool := newPresentPool(4 << 20) // 4 pieces of 600 KiB fit once, not once per visitor
	var visitors []*presentVisitor
	for range 20 {
		v := &presentVisitor{ready: make(chan struct{}, 1), pool: pool}
		pool.add(v)
		visitors = append(visitors, v)
	}
	var distinct int64
	for range 4 {
		piece := newPresentPiece(make([]byte, 600<<10))
		distinct += piece.cost
		for _, v := range visitors {
			v.push(piece, 8<<20)
		}
	}
	if held := pool.held.Load(); held != distinct {
		t.Fatalf("the pool holds %d, want the pieces' own %d", held, distinct)
	}
	for i, v := range visitors {
		if held, open := v.behind(); !open || held != distinct {
			t.Fatalf("visitor %d holds %d (open %v), want its queue to count all %d", i, held, open, distinct)
		}
	}
	for i, v := range visitors {
		for range 4 {
			if message, code, _ := v.take(); message == nil || code != 0 {
				t.Fatalf("visitor %d was cut (%v) before it took every piece", i, code)
			}
		}
	}
	if held := pool.held.Load(); held != 0 {
		t.Fatalf("the pool still holds %d once every visitor took every piece", held)
	}
}

// A stream whose home cannot be reached drops what it held before it tries
// again, and gives it back to the pool.
func TestPresentPoolGetsBackWhatAStreamToAnUnreachableHomeHeld(t *testing.T) {
	in := newShareInstance(t)
	route := &presentRoute{s: in.st.share, link: "pool unreachable"}
	up := newPresentUpstream(route, "127.0.0.1:1")
	t.Cleanup(func() { up.end(presentStopped) })
	up.send(make([]byte, 100<<10))
	waitPoolEmpty(t, in.st.share)
}

// waitPoolEmpty waits until nothing of s's Presentations holds its pool.
func waitPoolEmpty(t *testing.T, s *shareRelay) {
	t.Helper()
	for deadline := time.Now().Add(testtime.Slack(10 * time.Second)); s.presentPool.held.Load() != 0; time.Sleep(5 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatalf("the pool still holds %d", s.presentPool.held.Load())
		}
	}
}
