package cmd

// A relay told to stop drains (ADR 0416): it takes no new connections,
// answers /health with 503 "draining", closes every client socket with 1012
// "service restart", so devices reconnect at once, and ends once the last
// one closed or 10 seconds passed. Pings to every room member free the role
// of a client that stopped answering, so a half-open socket does not lock
// its device out of its own room.

import (
	"context"
	"log"
	"net/http"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"nhooyr.io/websocket"
)

const (
	relayDrainLimit = 10 * time.Second
	// The close reason devices see with 1012.
	relayRestartReason = "service restart"
	relayMovedReason   = "this room is open on another relay instance; reconnect"
)

var (
	relayDraining atomic.Bool

	relayClientsMu sync.Mutex
	relayClients   = make(map[*websocket.Conn]*relayClient)

	// Every room member is pinged this often and must answer within the
	// wait. Held in variables tests shorten.
	relayPingEveryNanos atomic.Int64
	relayPingWaitNanos  atomic.Int64
)

func init() {
	relayPingEveryNanos.Store(int64(30 * time.Second))
	relayPingWaitNanos.Store(int64(10 * time.Second))
}

func relayPingEvery() time.Duration { return time.Duration(relayPingEveryNanos.Load()) }
func relayPingWait() time.Duration  { return time.Duration(relayPingWaitNanos.Load()) }

// relayClient is one client WebSocket this instance serves: a room member
// or a device's /_share connection.
type relayClient struct {
	conn *websocket.Conn
	// The instances it was forwarded through: it is closed with 1012 when
	// one of them drains.
	path []string
	room atomic.Pointer[relayRoom] // the room it holds a role in

	// For pings: when a frame or part of one last came from it, how many
	// writes to it, or of its data to its room's other member, wait right
	// now, and when the last of them ended. While the relay waits on such a
	// write it reads nothing from this client, so a pong cannot arrive: the
	// transfer deadline judges it then, not the ping.
	heard atomic.Int64
	busy  atomic.Int32
	freed atomic.Int64
}

// relayTrack records a client socket. One accepted while a drain began is
// closed at once.
func relayTrack(conn *websocket.Conn, path []string) *relayClient {
	cl := &relayClient{conn: conn, path: path}
	cl.heard.Store(time.Now().UnixNano())
	relayClientsMu.Lock()
	relayClients[conn] = cl
	relayClientsMu.Unlock()
	if relayDraining.Load() {
		go conn.Close(websocket.StatusServiceRestart, relayRestartReason)
	}
	return cl
}

func relayUntrack(cl *relayClient) {
	relayClientsMu.Lock()
	delete(relayClients, cl.conn)
	relayClientsMu.Unlock()
}

// relayClientOf is the client conn belongs to, or nil.
func relayClientOf(conn *websocket.Conn) *relayClient {
	if conn == nil {
		return nil
	}
	relayClientsMu.Lock()
	defer relayClientsMu.Unlock()
	return relayClients[conn]
}

func (cl *relayClient) hear() {
	if cl != nil {
		cl.heard.Store(time.Now().UnixNano())
	}
}

// waiting marks a write that holds up cl's pong; call the result when the
// write ends. A nil client is fine.
func (cl *relayClient) waiting() func() {
	if cl == nil {
		return func() {}
	}
	cl.busy.Add(1)
	return func() {
		cl.freed.Store(time.Now().UnixNano())
		cl.busy.Add(-1)
	}
}

// keepAlive pings a room member until ctx ends. One that neither answers
// within the wait nor sends anything, while nothing it waits on holds up its
// answer, is closed, and its role in the room is free. A role whose holder
// answers stays refused to newcomers.
func (cl *relayClient) keepAlive(ctx context.Context) {
	tick := time.NewTicker(relayPingEvery())
	defer tick.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
		}
		if cl.busy.Load() > 0 {
			continue
		}
		sent := time.Now().UnixNano()
		ping, cancel := context.WithTimeout(ctx, relayPingWait())
		err := cl.conn.Ping(ping)
		cancel()
		if ctx.Err() != nil {
			return
		}
		if err == nil || cl.heard.Load() >= sent || cl.busy.Load() > 0 || cl.freed.Load() >= sent {
			continue
		}
		cl.conn.CloseNow()
		return
	}
}

// relayActive is how many client sockets and forwarded requests are open.
func relayActive() int {
	relayClientsMu.Lock()
	n := len(relayClients)
	relayClientsMu.Unlock()
	return n + int(relayForwardsActive.Load())
}

// relayCloseClients closes, with 1012, every client that match picks. A
// room member's room is marked restarting, so its other member, whose peer
// is gone, gets 1012 too and comes back as soon.
func relayCloseClients(reason string, match func(*relayClient) bool) int {
	relayClientsMu.Lock()
	var closing []*relayClient
	for _, cl := range relayClients {
		if match(cl) {
			closing = append(closing, cl)
		}
	}
	relayClientsMu.Unlock()
	for _, cl := range closing {
		if room := cl.room.Load(); room != nil {
			room.mu.Lock()
			room.restart = true
			room.mu.Unlock()
		}
		go cl.conn.Close(websocket.StatusServiceRestart, reason)
	}
	return len(closing)
}

// relayCloseForwardedFrom closes the clients forwarded through instance.
func relayCloseForwardedFrom(instance string) {
	if instance == "" {
		return
	}
	n := relayCloseClients(relayRestartReason, func(cl *relayClient) bool { return slices.Contains(cl.path, instance) })
	if n > 0 {
		log.Printf("relay peers: instance %s drains; closed the %d client(s) it forwarded here", instance, n)
	}
}

// relayCloseUnpaired closes the one client of room id, if it waits alone.
func relayCloseUnpaired(id string) {
	var conn *websocket.Conn
	roomsMu.Lock()
	if room := rooms[id]; room != nil {
		room.mu.Lock()
		if !room.closed && (room.provider == nil) != (room.consumer == nil) {
			conn = room.provider
			if conn == nil {
				conn = room.consumer
			}
		}
		room.mu.Unlock()
	}
	roomsMu.Unlock()
	if conn != nil {
		go conn.Close(websocket.StatusServiceRestart, relayMovedReason)
	}
}

// relayRefuseDraining answers a client that arrives while this relay
// drains: a WebSocket is closed with 1012 at once, so its device tries
// again within seconds and reaches another instance; any other request
// gets 503.
func relayRefuseDraining(w http.ResponseWriter, r *http.Request) {
	if strings.EqualFold(r.Header.Get("Upgrade"), "websocket") {
		conn, err := websocket.Accept(w, r, &websocket.AcceptOptions{InsecureSkipVerify: true})
		if err == nil {
			conn.Close(websocket.StatusServiceRestart, relayRestartReason)
		}
		return
	}
	w.Header().Set("Retry-After", "1")
	http.Error(w, "this relay is restarting; try again", http.StatusServiceUnavailable)
}

// relayGate sends every request but /health away while the relay drains.
func relayGate(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if relayDraining.Load() && r.URL.Path != "/health" && !strings.HasPrefix(r.URL.Path, visitorPrefix) {
			relayRefuseDraining(w, r)
			return
		}
		next.ServeHTTP(w, r)
	})
}

// relayDrain drains this relay and returns once every client socket and
// forwarded request is closed, or limit passed.
func relayDrain(c *relayCluster, limit time.Duration) {
	deadline := time.Now().Add(limit)
	relayDraining.Store(true)
	if c != nil {
		c.draining.Store(true)
		// Peers stop sending clients here before they come back, and close
		// those they serve through here.
		c.announceDraining(min(time.Second, limit/4))
	}
	relayCloseClients(relayRestartReason, func(*relayClient) bool { return true })
	for relayActive() > 0 && time.Now().Before(deadline) {
		time.Sleep(50 * time.Millisecond)
	}
}
