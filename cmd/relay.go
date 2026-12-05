package cmd

import (
	"bytes"
	"context"
	_ "embed"
	"encoding/json"
	"fmt"
	"html"
	"io"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/hunter/imprint/internal/output"
	"nhooyr.io/websocket"
)

type relayFrame struct {
	kind websocket.MessageType
	data []byte
}

type relayRoom struct {
	provider *websocket.Conn
	consumer *websocket.Conn
	// A peer receives forwarded frames once ready: after the frames held for
	// it are written, so they arrive first and in order.
	providerReady, consumerReady bool
	// Frames the connected peer sent before the other one joined. Paired
	// devices connect at the same moment and the consumer opens the key
	// exchange; dropping that frame left both sides waiting for each other.
	held       []relayFrame
	heldBytes  int // includes frames being written to a newly joined peer
	heldFrames int
	closed     bool
	created    time.Time
	mu         sync.Mutex
}

var (
	rooms              = make(map[string]*relayRoom)
	roomsMu            sync.Mutex
	relayConnections   int
	relayAddressCounts = make(map[netip.Addr]int)
	relayHeldBytes     atomic.Int64
	relayFrameSlots    = make(chan struct{}, relayConcurrentFrames)

	// Rooms both machines joined since this relay started: the sessions it
	// has relayed. Kept in memory like everything else, so a restart resets it.
	relayedSessions atomic.Int64
	relayStarted    = time.Now().UTC().Truncate(time.Second)
)

// What a browser gets from the relay: what this server is, with no scripts
// or third-party requests unless the operator adds analytics (relayPageFor).
//
//go:embed relay.html
var relayPage []byte

// The relay page's consent banner: Google Analytics loads only after the
// visitor accepts (ADR 0194). The website asks with Volenti instead (ADR 0231).
//
//go:embed relay-consent.js
var relayConsent []byte

var ga4IDPattern = regexp.MustCompile(`^G-[A-Z0-9]+$`)

const (
	// Peers cap frames at 64 MiB (imprint/sync_ws.py MAX_FRAME_BYTES); this
	// leaves room for framing and refuses anything larger.
	relayMaxMessage = 80 << 20
	// A peer that stops reading must not hold a forwarded frame forever.
	relayFrameTimeout = 2 * time.Minute
	// A room still waiting for its second peer after this long is closed.
	relayUnpairedTTL = time.Hour
	relayPairedIdle  = 10 * time.Minute
	// Until both peers are in a room, a peer only opens the handshake. A
	// peer sending more than this before the other joins is disconnected.
	relayHeldLimit      = 1 << 20
	relayHeldFrameLimit = 64
	relayAllHeldLimit   = 32 << 20

	relayConnectionLimit        = 256
	relayAddressConnectionLimit = 64
	relayRoomLimit              = 128
	relayRoomIDLimit            = 128
	// This many paired messages may be buffered at once. The existing per-
	// message limit still applies while they wait for the other peer to read.
	relayConcurrentFrames = 4
)

func Relay(args []string, version string) {
	port := 8430
	ga4ID := ""
	privacyURL := ""
	for i, arg := range args {
		if arg == "--port" && i+1 < len(args) {
			p, err := strconv.Atoi(args[i+1])
			if err == nil {
				port = p
			}
		}
		if arg == "--ga4-id" && i+1 < len(args) {
			ga4ID = args[i+1]
		}
		if arg == "--privacy-url" && i+1 < len(args) {
			privacyURL = args[i+1]
		}
	}
	if ga4ID != "" && !ga4IDPattern.MatchString(ga4ID) {
		output.Fail("--ga4-id takes a GA4 measurement ID such as G-XXXXXXXXXX")
	}
	if privacyURL != "" && !validPrivacyURL(privacyURL) {
		output.Fail("--privacy-url takes an https:// address")
	}

	// Close rooms that never paired. Paired rooms live as long as their
	// transfer: closing them would cut off a large sync mid-stream.
	go func() {
		for {
			time.Sleep(5 * time.Minute)
			expireRelayRooms(time.Now())
		}
	}()

	mux := http.NewServeMux()
	mux.HandleFunc("/health", relayHealth(version))
	mux.HandleFunc("/", relayHandler(relayPageFor(ga4ID, privacyURL)))

	addr := fmt.Sprintf("0.0.0.0:%d", port)
	fmt.Println()
	output.Header("═══ Imprint Relay ═══")
	fmt.Printf("  Listening on %s\n", addr)
	fmt.Printf("  Unpaired rooms expire after 1 hour\n")
	if ga4ID != "" {
		fmt.Printf("  Browser page reports views to Google Analytics %s once a visitor accepts\n", ga4ID)
	}
	fmt.Println()

	server := &http.Server{
		Addr: addr, Handler: mux,
		ReadHeaderTimeout: 10 * time.Second,
		IdleTimeout:       time.Minute,
	}
	if err := server.ListenAndServe(); err != nil {
		output.Fail("Relay error: " + err.Error())
	}
}

// relayPageFor adds the consent banner to the relay page when the operator
// passes a GA4 measurement ID: Google Analytics loads only after a visitor
// accepts, and the footer gains Cookie settings to change the choice. Every
// view is reported as the root or as /not-found (data-page-location="root"),
// so an address carrying a share code never leaves the browser. The banner
// links privacyURL when one is given; a self-hosted relay has its own policy.
func relayPageFor(ga4ID, privacyURL string) []byte {
	return withConsent(relayPage, ga4ID, privacyURL)
}

func withConsent(page []byte, ga4ID, privacyURL string) []byte {
	if ga4ID == "" {
		return page
	}
	script := fmt.Sprintf("<script data-ga4=\"%s\" data-page-location=\"root\" data-privacy=\"%s\">\n%s</script>\n</body>",
		ga4ID, html.EscapeString(privacyURL), relayConsent)
	return withCookieSettings(bytes.Replace(page, []byte("</body>"), []byte(script), 1))
}

// withCookieSettings adds the link that reopens the banner after the footer's
// last link. It finds the footer's </nav> by tags, not by the whitespace
// around them: a Windows checkout gives relay.html CRLF line endings.
func withCookieSettings(page []byte) []byte {
	footer := bytes.LastIndex(page, []byte("</footer>"))
	if footer < 0 {
		return page
	}
	end := bytes.LastIndex(page[:footer], []byte("</nav>"))
	if end < 0 {
		return page
	}
	at := len(bytes.TrimRight(page[:end], " \t\r\n"))
	link := ` <a href="#" data-consent-open data-track-ignore>Cookie settings</a>`
	out := make([]byte, 0, len(page)+len(link))
	out = append(out, page[:at]...)
	out = append(out, link...)
	return append(out, page[at:]...)
}

func validPrivacyURL(raw string) bool {
	u, err := url.Parse(raw)
	return err == nil && u.Scheme == "https" && u.Host != "" && u.User == nil
}

// serveRelayPage answers 404 off the root, so no other path, such as one
// carrying a share code, reads as a page of its own.
func serveRelayPage(w http.ResponseWriter, r *http.Request, page []byte) {
	status := http.StatusOK
	if r.URL.Path != "/" {
		status = http.StatusNotFound
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.WriteHeader(status)
	_, _ = w.Write(page)
}

// relayHealth reports liveness, the running release (a deploy waits for it),
// the number of open rooms and the sessions relayed since the relay started.
// Any origin may read it: the Imprint website shows it live.
func relayHealth(version string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		roomsMu.Lock()
		count := len(rooms)
		roomsMu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("Access-Control-Allow-Origin", "*")
		_ = json.NewEncoder(w).Encode(struct {
			Status   string    `json:"status"`
			Version  string    `json:"version"`
			Rooms    int       `json:"rooms"`
			Sessions int64     `json:"sessions"`
			Since    time.Time `json:"since"`
		}{"ok", version, count, relayedSessions.Load(), relayStarted})
	}
}

func relayHandler(page []byte) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		// Sync peers always open a WebSocket, and only they see protocol errors.
		if !strings.EqualFold(r.Header.Get("Upgrade"), "websocket") {
			serveRelayPage(w, r, page)
			return
		}
		relayPeer(w, r)
	}
}

func relayAddress(remote string) netip.Addr {
	host, _, _ := net.SplitHostPort(remote)
	ip, _ := netip.ParseAddr(host)
	// Use the socket peer. Treat IPv4 and IPv4-mapped IPv6 as one address.
	return ip.Unmap().WithZone("")
}

func reserveRelayConnection(ip netip.Addr) bool {
	roomsMu.Lock()
	defer roomsMu.Unlock()
	if relayConnections >= relayConnectionLimit || relayAddressCounts[ip] >= relayAddressConnectionLimit {
		return false
	}
	relayConnections++
	relayAddressCounts[ip]++
	return true
}

func releaseRelayConnection(ip netip.Addr) {
	roomsMu.Lock()
	defer roomsMu.Unlock()
	relayConnections--
	relayAddressCounts[ip]--
	if relayAddressCounts[ip] == 0 {
		delete(relayAddressCounts, ip)
	}
}

// close detaches the sockets and releases queued frames under room.mu. A batch
// already being written keeps its reservation until that write returns.
func (room *relayRoom) close() {
	room.closed = true
	room.provider, room.consumer = nil, nil
	room.releaseFrames(room.held)
	room.held = nil
}

func (room *relayRoom) releaseFrames(frames []relayFrame) {
	bytes := 0
	for _, frame := range frames {
		bytes += len(frame.data)
	}
	room.heldBytes -= bytes
	room.heldFrames -= len(frames)
	relayHeldBytes.Add(-int64(bytes))
}

func expireRelayRooms(now time.Time) {
	var expired []*websocket.Conn
	roomsMu.Lock()
	for id, room := range rooms {
		room.mu.Lock()
		if (room.provider == nil || room.consumer == nil) && now.Sub(room.created) >= relayUnpairedTTL {
			if room.provider != nil {
				expired = append(expired, room.provider)
			}
			if room.consumer != nil {
				expired = append(expired, room.consumer)
			}
			room.close()
			delete(rooms, id)
		}
		room.mu.Unlock()
	}
	roomsMu.Unlock()
	for _, conn := range expired {
		conn.CloseNow()
	}
}

func relayPeer(w http.ResponseWriter, r *http.Request) {
	id := r.URL.Path[1:]
	if id == "" || len(id) > relayRoomIDLimit {
		http.Error(w, "invalid room ID", http.StatusBadRequest)
		return
	}
	role := r.URL.Query().Get("role")
	if role != "provider" && role != "consumer" {
		http.Error(w, "role must be provider or consumer", 400)
		return
	}
	ip := relayAddress(r.RemoteAddr)
	if !reserveRelayConnection(ip) {
		http.Error(w, "relay connection limit reached", http.StatusTooManyRequests)
		return
	}
	defer releaseRelayConnection(ip)

	conn, err := websocket.Accept(w, r, &websocket.AcceptOptions{
		InsecureSkipVerify: true,
	})
	if err != nil {
		return
	}
	// Above the 32 KiB default — sync batches are MBs — but bounded.
	conn.SetReadLimit(relayMaxMessage)

	roomsMu.Lock()
	room, exists := rooms[id]
	if !exists {
		if len(rooms) >= relayRoomLimit {
			roomsMu.Unlock()
			conn.Close(websocket.StatusTryAgainLater, "relay room limit reached")
			return
		}
		room = &relayRoom{created: time.Now()}
		rooms[id] = room
	}
	room.mu.Lock()
	slot, ready := &room.consumer, &room.consumerReady
	if role == "provider" {
		slot, ready = &room.provider, &room.providerReady
	}
	// A taken role is refused: a later connection must not replace the
	// peer a session is already talking to.
	taken := *slot != nil
	if !taken {
		*slot = conn
		if room.provider != nil && room.consumer != nil {
			relayedSessions.Add(1)
		}
	}
	room.mu.Unlock()
	roomsMu.Unlock()
	if taken {
		conn.Close(websocket.StatusPolicyViolation, "role already taken in this room")
		return
	}

	// Deliver what the other peer sent before this one joined, including
	// frames it sends while that is under way, then receive directly.
	if room.flushHeld(conn, ready) {
		for room.relayFrame(conn, role) {
		}
	}

	// Close both slots for this room, without deleting a room with the same
	// ID created after this one had already expired or disconnected.
	roomsMu.Lock()
	room.mu.Lock()
	var peer *websocket.Conn
	if !room.closed {
		peer = room.provider
		if peer == conn {
			peer = room.consumer
		}
		room.close()
		delete(rooms, id)
	}
	room.mu.Unlock()
	roomsMu.Unlock()
	conn.Close(websocket.StatusNormalClosure, "done")
	if peer != nil {
		peer.Close(websocket.StatusGoingAway, "peer disconnected")
	}
}

func (room *relayRoom) flushHeld(conn *websocket.Conn, ready *bool) bool {
	for {
		room.mu.Lock()
		if room.closed {
			room.mu.Unlock()
			return false
		}
		frames := room.held
		room.held = nil
		if len(frames) == 0 {
			*ready = true
			room.mu.Unlock()
			return true
		}
		room.mu.Unlock()
		var err error
		for _, frame := range frames {
			err = writeRelayFrame(conn, frame)
			if err != nil {
				break
			}
		}
		room.mu.Lock()
		room.releaseFrames(frames)
		room.mu.Unlock()
		if err != nil {
			return false
		}
	}
}

func (room *relayRoom) readyPeer(role string) *websocket.Conn {
	if role == "provider" && room.consumerReady {
		return room.consumer
	}
	if role == "consumer" && room.providerReady {
		return room.provider
	}
	return nil
}

func (room *relayRoom) relayFrame(conn *websocket.Conn, role string) bool {
	room.mu.Lock()
	idle := relayUnpairedTTL
	if room.provider != nil && room.consumer != nil {
		idle = relayPairedIdle
	}
	room.mu.Unlock()
	ctx, cancel := context.WithTimeout(context.Background(), idle)
	defer cancel()
	kind, reader, err := conn.Reader(ctx)
	if err != nil {
		return false
	}
	timer := time.AfterFunc(relayFrameTimeout, cancel)
	defer timer.Stop()

	room.mu.Lock()
	peer := room.readyPeer(role)
	limit := min(relayHeldLimit-room.heldBytes, int(relayAllHeldLimit-relayHeldBytes.Load()))
	if room.heldFrames >= relayHeldFrameLimit {
		limit = -1
	}
	room.mu.Unlock()
	if peer != nil {
		select {
		case relayFrameSlots <- struct{}{}:
			defer func() { <-relayFrameSlots }()
		case <-ctx.Done():
			return false
		}
		data, err := io.ReadAll(reader) // websocket.SetReadLimit bounds a complete paired message.
		if err != nil {
			return false
		}
		timer.Stop()
		return writeRelayFrame(peer, relayFrame{kind, data}) == nil
	}
	data, fits, err := readRelayHeld(reader, limit)
	if err != nil {
		return false
	}
	timer.Stop()
	if fits {
		frame := relayFrame{kind, data}
		room.mu.Lock()
		if room.closed {
			room.mu.Unlock()
			return false
		}
		peer = room.readyPeer(role)
		if peer != nil {
			room.mu.Unlock()
			return writeRelayFrame(peer, frame) == nil
		}
		fits = room.hold(frame)
		room.mu.Unlock()
	}
	if !fits {
		conn.Close(websocket.StatusPolicyViolation, "too much data before the other peer joined")
	}
	return fits
}

func readRelayHeld(reader io.Reader, limit int) ([]byte, bool, error) {
	if limit < 0 {
		return nil, false, nil
	}
	// At most one byte past the available capacity is read, and only a
	// complete message within the capacity can be queued.
	data, err := io.ReadAll(io.LimitReader(reader, int64(limit)+1))
	if len(data) > limit {
		return nil, false, err
	}
	return data, err == nil, err
}

func (room *relayRoom) hold(frame relayFrame) bool {
	if room.heldBytes+len(frame.data) > relayHeldLimit || room.heldFrames >= relayHeldFrameLimit {
		return false
	}
	size := int64(len(frame.data))
	for {
		used := relayHeldBytes.Load()
		if used+size > relayAllHeldLimit {
			return false
		}
		if relayHeldBytes.CompareAndSwap(used, used+size) {
			break
		}
	}
	room.held = append(room.held, frame)
	room.heldBytes += len(frame.data)
	room.heldFrames++
	return true
}

func writeRelayFrame(conn *websocket.Conn, frame relayFrame) error {
	ctx, cancel := context.WithTimeout(context.Background(), relayFrameTimeout)
	defer cancel()
	return conn.Write(ctx, frame.kind, frame.data)
}
