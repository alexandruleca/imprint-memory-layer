package cmd

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/hunter/imprint/internal/testtime"
	"nhooyr.io/websocket"
)

// closeStatus reads conn until the relay closes it, and returns the code.
func closeStatus(t *testing.T, conn *websocket.Conn) websocket.StatusCode {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	for {
		if _, _, err := conn.Read(ctx); err != nil {
			if ctx.Err() != nil {
				t.Fatal("the relay kept the connection open")
			}
			return websocket.CloseStatus(err)
		}
	}
}

func drainingRelay(t *testing.T) (*httptest.Server, string) {
	t.Helper()
	srv := httptest.NewServer(relayGate(relayServer("v1.2.3", relayPage, newShareRelay(shareTestHost), nil)))
	t.Cleanup(srv.Close)
	t.Cleanup(func() { relayDraining.Store(false) })
	return srv, "ws" + strings.TrimPrefix(srv.URL, "http")
}

func TestRelayDrainClosesEveryClientWith1012(t *testing.T) {
	srv, base := drainingRelay(t)
	room := nextRoom(t)
	provider := dialRole(t, base, room, "provider")
	consumer := dialRole(t, base, room, "consumer")
	waitJoined(t, room, "provider")
	waitJoined(t, room, "consumer")
	lone := dialRole(t, base, nextRoom(t), "consumer")
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	device, _, err := websocket.Dial(ctx, base+shareProviderPath, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer device.CloseNow()
	for deadline := time.Now().Add(testtime.Slack(5 * time.Second)); relayActive() < 4; time.Sleep(5 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatalf("%d clients tracked, want 4", relayActive())
		}
	}

	limit := testtime.Slack(10 * time.Second)
	drained := make(chan time.Duration, 1)
	go func() {
		began := time.Now()
		relayDrain(nil, limit)
		drained <- time.Since(began)
	}()
	for name, conn := range map[string]*websocket.Conn{"provider": provider, "consumer": consumer, "lone": lone, "share": device} {
		if code := closeStatus(t, conn); code != websocket.StatusServiceRestart {
			t.Errorf("%s closed with %v, want 1012", name, code)
		}
	}
	select {
	case took := <-drained:
		if took >= limit {
			t.Fatalf("the drain waited out its limit (%s) though every client closed", took)
		}
	case <-time.After(limit + time.Second):
		t.Fatal("the drain never ended")
	}

	// It still answers /health, with 503, so the proxy stops sending it clients.
	resp, err := http.Get(srv.URL + "/health")
	if err != nil {
		t.Fatal(err)
	}
	var health struct{ Status string }
	_ = json.NewDecoder(resp.Body).Decode(&health)
	resp.Body.Close()
	if resp.StatusCode != http.StatusServiceUnavailable || health.Status != "draining" {
		t.Fatalf("/health while draining: %d %q", resp.StatusCode, health.Status)
	}
	// A new client is sent on at once: a WebSocket with 1012, a page with 503.
	late, _, err := websocket.Dial(ctx, base+"/"+nextRoom(t)+"?role=provider", nil)
	if err != nil {
		t.Fatal(err)
	}
	if code := closeStatus(t, late); code != websocket.StatusServiceRestart {
		t.Fatalf("a client arriving during the drain closed with %v", code)
	}
	resp, err = http.Get(srv.URL + "/")
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusServiceUnavailable || resp.Header.Get("Retry-After") == "" {
		t.Fatalf("a page during the drain: %d", resp.StatusCode)
	}
}

func TestRelayClosesTheClientsAnEntryForwardedWhenItDrains(t *testing.T) {
	direct := newTestRelay(t)
	// Every request here arrives as though another instance forwarded it.
	forwarded := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		r.Header.Set(relayRouteHeader, relayRouteHolder)
		r.Header.Set(relayPathHeader, "entry-a")
		relayHandler(relayPage).ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), relayPeerConnKey{}, true)))
	}))
	t.Cleanup(forwarded.Close)
	room := nextRoom(t)
	far := dialRole(t, "ws"+strings.TrimPrefix(forwarded.URL, "http"), room, "provider")
	near := dialRole(t, direct, room, "consumer")
	other := dialRole(t, direct, nextRoom(t), "consumer")
	waitJoined(t, room, "provider")
	waitJoined(t, room, "consumer")

	relayCloseForwardedFrom("entry-b")
	relayCloseForwardedFrom("entry-a")
	// The forwarded client, and the member it leaves alone, come back at once.
	if code := closeStatus(t, far); code != websocket.StatusServiceRestart {
		t.Fatalf("the forwarded client closed with %v", code)
	}
	if code := closeStatus(t, near); code != websocket.StatusServiceRestart {
		t.Fatalf("its room's other member closed with %v", code)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 200*time.Millisecond)
	defer cancel()
	if _, _, err := other.Read(ctx); ctx.Err() == nil {
		t.Fatalf("a client no drained entry forwarded was closed: %v", err)
	}
}

func shortPings(t *testing.T, every, wait time.Duration) {
	t.Helper()
	oldEvery, oldWait := relayPingEveryNanos.Load(), relayPingWaitNanos.Load()
	relayPingEveryNanos.Store(int64(every))
	relayPingWaitNanos.Store(int64(wait))
	t.Cleanup(func() {
		relayPingEveryNanos.Store(oldEvery)
		relayPingWaitNanos.Store(oldWait)
	})
}

// reading answers the relay's pings on conn until the test ends.
func reading(t *testing.T, conn *websocket.Conn) <-chan []byte {
	t.Helper()
	got := make(chan []byte, 4)
	go func() {
		for {
			_, data, err := conn.Read(context.Background())
			if err != nil {
				close(got)
				return
			}
			got <- data
		}
	}()
	return got
}

func TestRelayPingsFreeTheRoleOfAMemberThatStopsAnswering(t *testing.T) {
	shortPings(t, 100*time.Millisecond, 200*time.Millisecond)
	base := newTestRelay(t)
	room := nextRoom(t)
	dead := rawPeer(t, base, room, "provider") // never reads, so never answers a ping
	waitRoom(t, room, "joined", func(r *relayRoom) bool { return r.provider != nil })
	if code := closeStatus(t, dialRole(t, base, room, "provider")); code != websocket.StatusPolicyViolation {
		t.Fatalf("a newcomer to a held role closed with %v, want 1008", code)
	}
	// Within a ping and its wait the silent holder is closed and its role free.
	_ = dead.SetReadDeadline(time.Now().Add(testtime.Slack(5 * time.Second)))
	if _, err := io.Copy(io.Discard, dead); err != nil {
		t.Fatalf("the silent holder was not closed: %v", err)
	}
	provider := dialRole(t, base, room, "provider")
	consumer := dialRole(t, base, room, "consumer")
	got := reading(t, provider)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	if err := consumer.Write(ctx, websocket.MessageText, []byte("back")); err != nil {
		t.Fatal(err)
	}
	if data := <-got; string(data) != "back" {
		t.Fatalf("the role's new holder got %q", data)
	}

	// A holder that answers keeps its role through many pings.
	held := nextRoom(t)
	live := dialRole(t, base, held, "provider")
	reading(t, live)
	waitRoom(t, held, "joined", func(r *relayRoom) bool { return r.provider != nil })
	time.Sleep(time.Second)
	if code := closeStatus(t, dialRole(t, base, held, "provider")); code != websocket.StatusPolicyViolation {
		t.Fatalf("a newcomer to an answering holder's role closed with %v, want 1008", code)
	}
}

func TestRelayPingsSpareAMemberWhoseAnswerWaitsBehindATransfer(t *testing.T) {
	shortPings(t, 100*time.Millisecond, 200*time.Millisecond)
	provider, consumer := pairedRoom(t)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(30*time.Second))
	defer cancel()
	// More than every buffer on the way holds: the relay's write to the
	// consumer waits while it reads nothing, and its pongs wait with it.
	big := bytes.Repeat([]byte("p"), 48<<20)
	sent := make(chan error, 1)
	go func() { sent <- provider.Write(ctx, websocket.MessageBinary, big) }()
	time.Sleep(testtime.Slack(1500 * time.Millisecond))
	_, data, err := consumer.Read(ctx)
	if err != nil || len(data) != len(big) {
		t.Fatalf("the slow receiver got %d bytes, %v: pings closed a member that was busy", len(data), err)
	}
	if err := <-sent; err != nil {
		t.Fatalf("the sender: %v", err)
	}
}

func TestRelayHealthNamesTheInstanceOnlyAmongSeveral(t *testing.T) {
	srv := httptest.NewServer(relayHealth("v1.2.3"))
	t.Cleanup(srv.Close)
	read := func() map[string]json.RawMessage {
		resp, err := http.Get(srv.URL)
		if err != nil {
			t.Fatal(err)
		}
		defer resp.Body.Close()
		var fields map[string]json.RawMessage
		if err := json.NewDecoder(resp.Body).Decode(&fields); err != nil {
			t.Fatal(err)
		}
		return fields
	}
	if fields := read(); fields["instance"] != nil || fields["peers"] != nil {
		t.Fatalf("a relay alone reports %s and %s", fields["instance"], fields["peers"])
	}
	c := newRelayCluster("unused", relayPeerPortDefault, testPeerAuth(t, nil), newFakeLocal())
	relayClusterNow.Store(c)
	t.Cleanup(func() { relayClusterNow.Store(nil) })
	fields := read()
	if string(fields["instance"]) != `"`+relayInstance+`"` || string(fields["peers"]) != "0" {
		t.Fatalf("among several: instance %s, peers %s", fields["instance"], fields["peers"])
	}
}
