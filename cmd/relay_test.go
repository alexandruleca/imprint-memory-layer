package cmd

import (
	"bufio"
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/hunter/imprint/internal/testtime"
	"nhooyr.io/websocket"
)

// newTestRelay spins up relayHandler on an httptest.Server.
// Returns the ws:// base URL (e.g. "ws://127.0.0.1:PORT").
func newTestRelay(t *testing.T) string {
	t.Helper()
	srv := httptest.NewServer(relayHandler(relayPage))
	t.Cleanup(srv.Close)
	u, err := url.Parse(srv.URL)
	if err != nil {
		t.Fatalf("parse httptest URL: %v", err)
	}
	return "ws://" + u.Host
}

// dialRole opens a WebSocket to the relay as the given role.
func dialRole(t *testing.T, base, roomID, role string) *websocket.Conn {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	wsURL := fmt.Sprintf("%s/%s?role=%s", base, roomID, role)
	conn, _, err := websocket.Dial(ctx, wsURL, nil)
	if err != nil {
		t.Fatalf("dial %s: %v", role, err)
	}
	t.Cleanup(func() { conn.Close(websocket.StatusNormalClosure, "") })
	return conn
}

// waitRoom waits until roomID exists and done holds for it, under the room's lock.
func waitRoom(t *testing.T, roomID, what string, done func(*relayRoom) bool) {
	t.Helper()
	for deadline := time.Now().Add(testtime.Slack(10 * time.Second)); time.Now().Before(deadline); time.Sleep(5 * time.Millisecond) {
		roomsMu.Lock()
		room := rooms[roomID]
		roomsMu.Unlock()
		if room == nil {
			continue
		}
		room.mu.Lock()
		ok := done(room)
		room.mu.Unlock()
		if ok {
			return
		}
	}
	t.Fatalf("room %s never %s", roomID, what)
}

// waitJoined waits until the relay forwards to role in roomID: a peer that
// sends before then is held, and more than relayHeldLimit is refused.
func waitJoined(t *testing.T, roomID, role string) {
	t.Helper()
	waitRoom(t, roomID, "forwarded to its "+role, func(room *relayRoom) bool {
		if role == "provider" {
			return room.providerReady
		}
		return room.consumerReady
	})
}

// uniqueRoomID keeps tests from colliding on the package-global rooms map.
var roomCounter int

func nextRoom(t *testing.T) string {
	t.Helper()
	roomCounter++
	return fmt.Sprintf("t%d%d", time.Now().UnixNano(), roomCounter)
}

// TestRelayForwardsLargePayload exercises the fix for the 32 KiB default
// read limit: a multi-MB message must traverse provider → relay → consumer
// without being dropped or truncated.
func TestRelayForwardsLargePayload(t *testing.T) {
	base := newTestRelay(t)
	room := nextRoom(t)

	// 2 MiB payload — well over the old 32 KiB default.
	payload := make([]byte, 2*1024*1024)
	for i := range payload {
		payload[i] = byte(i % 251)
	}

	var got []byte
	done := make(chan struct{})
	consumer := dialRole(t, base, room, "consumer")
	consumer.SetReadLimit(-1)
	// The 2 MiB message is more than the relay holds for an absent peer.
	waitJoined(t, room, "consumer")

	go func() {
		defer close(done)
		conn := consumer
		ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
		defer cancel()
		_, data, err := conn.Read(ctx)
		if err != nil {
			t.Errorf("consumer read: %v", err)
			return
		}
		got = data
	}()

	conn := dialRole(t, base, room, "provider")
	conn.SetReadLimit(-1)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	if err := conn.Write(ctx, websocket.MessageBinary, payload); err != nil {
		t.Fatalf("provider write: %v", err)
	}

	select {
	case <-done:
	case <-time.After(testtime.Slack(10 * time.Second)):
		t.Fatal("consumer hung — read-limit still pinching?")
	}

	if len(got) != len(payload) {
		t.Fatalf("payload size mismatch: got %d, want %d", len(got), len(payload))
	}
	for i := range got {
		if got[i] != payload[i] {
			t.Fatalf("payload byte %d differs: got %d, want %d", i, got[i], payload[i])
		}
	}
}

// TestRelayClosesPeerOnDisconnect covers the secondary bug: when one side
// errors or closes, the relay must close the peer too so the peer does not
// hang on Read until TCP keepalive.
func TestRelayClosesPeerOnDisconnect(t *testing.T) {
	base := newTestRelay(t)
	room := nextRoom(t)

	consumer := dialRole(t, base, room, "consumer")
	consumer.SetReadLimit(-1)

	waitJoined(t, room, "consumer")

	provider := dialRole(t, base, room, "provider")
	provider.SetReadLimit(-1)

	// Provider slams the door.
	provider.Close(websocket.StatusNormalClosure, "bye")

	// Consumer Read must return promptly, not block indefinitely.
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	_, _, err := consumer.Read(ctx)
	if err == nil {
		t.Fatal("consumer Read returned nil error — peer close not propagated")
	}
	if ctx.Err() != nil {
		t.Fatalf("consumer Read timed out — relay did not close peer (got ctx err %v)", ctx.Err())
	}
}

func TestRelayRejectsUnknownRole(t *testing.T) {
	base := newTestRelay(t)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	_, resp, err := websocket.Dial(ctx, fmt.Sprintf("%s/%s?role=observer", base, nextRoom(t)), nil)
	if err == nil {
		t.Fatal("dial with an unknown role succeeded")
	}
	if resp == nil || resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("want 400, got %v", resp)
	}
}

func TestRelayRefusesConnectionsBeyondTheSocketAddressLimit(t *testing.T) {
	ip := relayAddress("203.0.113.23:1234")
	if mapped := relayAddress("[::ffff:203.0.113.23]:5678"); mapped != ip {
		t.Fatalf("IPv4-mapped address got a different connection limit: %s", mapped)
	}
	for i := 0; i < relayAddressConnectionLimit; i++ {
		if !reserveRelayConnection(ip) {
			t.Fatalf("could not reserve slot %d", i+1)
		}
		t.Cleanup(func() { releaseRelayConnection(ip) })
	}
	request := httptest.NewRequest(http.MethodGet, "/room?role=consumer", nil)
	request.RemoteAddr = "203.0.113.23:5678"
	request.Header.Set("Upgrade", "websocket")
	request.Header.Set("X-Forwarded-For", "192.0.2.1")
	response := httptest.NewRecorder()
	relayHandler(relayPage).ServeHTTP(response, request)
	if response.Code != http.StatusTooManyRequests {
		t.Fatalf("got HTTP %d after the connection limit, want %d", response.Code, http.StatusTooManyRequests)
	}
}

func TestRelayReadsOnlyWithinTheAvailableHeldBudget(t *testing.T) {
	const limit = 3
	noop := func() {}
	reader := strings.NewReader("a message that does not fit")
	before := reader.Len()
	data, fits, err := readRelayHeld(reader, limit, noop)
	if err != nil || fits || data != nil || before-reader.Len() != limit+1 {
		t.Fatalf("held read consumed %d bytes, returned %q, fits=%t, err=%v", before-reader.Len(), data, fits, err)
	}
	data, fits, err = readRelayHeld(strings.NewReader("abc"), limit, noop)
	if err != nil || !fits || string(data) != "abc" {
		t.Fatalf("held read at capacity returned %q, fits=%t, err=%v", data, fits, err)
	}
}

// bigSliceReader returns one large slice per Read, like a websocket body that
// fills io.ReadAll's growing buffer in a single call.
type bigSliceReader struct {
	left int
	size int
}

func (r *bigSliceReader) Read(p []byte) (int, error) {
	if r.left <= 0 {
		return 0, io.EOF
	}
	n := r.size
	if n > r.left {
		n = r.left
	}
	if n > len(p) {
		n = len(p)
	}
	for i := 0; i < n; i++ {
		p[i] = 'x'
	}
	r.left -= n
	return n, nil
}

// TestRelayReadBodyRearmsProgressEveryChunk: even when the source fills a
// large buffer in one Read, progress runs once per throughput chunk.
func TestRelayReadBodyRearmsProgressEveryChunk(t *testing.T) {
	const total = 3 * relayThroughputChunk
	calls := 0
	data, err := readRelayBody(&bigSliceReader{left: total, size: total}, func() { calls++ })
	if err != nil {
		t.Fatal(err)
	}
	if len(data) != total {
		t.Fatalf("got %d bytes", len(data))
	}
	// One Read of the whole body would fire once; chunked reads fire three times.
	if calls != 3 {
		t.Fatalf("progress called %d times, want 3", calls)
	}
}

// TestRelayRefusesATakenRole: a second consumer must not replace the one a
// session is already talking to.
func TestRelayRefusesATakenRole(t *testing.T) {
	base := newTestRelay(t)
	room := nextRoom(t)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	provider := dialRole(t, base, room, "provider")
	first := dialRole(t, base, room, "consumer")
	// The relay takes a role after the handshake completes, so a finished
	// dial does not yet hold it. A frame delivered to the first consumer
	// proves it does before the intruder dials.
	if err := provider.Write(ctx, websocket.MessageBinary, []byte("hello")); err != nil {
		t.Fatalf("provider write: %v", err)
	}
	if _, got, err := first.Read(ctx); err != nil || string(got) != "hello" {
		t.Fatalf("first consumer did not join: %q, %v", got, err)
	}
	intruder := dialRole(t, base, room, "consumer")
	if _, _, err := intruder.Read(ctx); websocket.CloseStatus(err) != websocket.StatusPolicyViolation {
		t.Fatalf("intruder not refused: %v", err)
	}
	if err := provider.Write(ctx, websocket.MessageBinary, []byte("for the first consumer")); err != nil {
		t.Fatalf("provider write: %v", err)
	}
	_, got, err := first.Read(ctx)
	if err != nil || string(got) != "for the first consumer" {
		t.Fatalf("first consumer lost its session: %q, %v", got, err)
	}
}

// TestRelayHoldsFramesUntilThePeerJoins: paired devices connect at the same
// moment, and the consumer may open the key exchange before the provider is
// in the room. Its frames reach the provider when it joins, in order and
// before anything the consumer sends after that.
func TestRelayHoldsFramesUntilThePeerJoins(t *testing.T) {
	base := newTestRelay(t)
	room := nextRoom(t)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()

	consumer := dialRole(t, base, room, "consumer")
	for _, msg := range []string{"key exchange", "one", "two"} {
		if err := consumer.Write(ctx, websocket.MessageText, []byte(msg)); err != nil {
			t.Fatalf("consumer write %q: %v", msg, err)
		}
	}
	// The relay holds them while the provider is still absent.
	waitRoom(t, room, "held the consumer's frames", func(r *relayRoom) bool { return len(r.held) == 3 })

	provider := dialRole(t, base, room, "provider")
	if err := consumer.Write(ctx, websocket.MessageText, []byte("after")); err != nil {
		t.Fatalf("consumer write: %v", err)
	}
	for _, want := range []string{"key exchange", "one", "two", "after"} {
		if _, got, err := provider.Read(ctx); err != nil || string(got) != want {
			t.Fatalf("provider read %q, %v; want %q", got, err, want)
		}
	}
	if err := provider.Write(ctx, websocket.MessageText, []byte("reply")); err != nil {
		t.Fatalf("provider write: %v", err)
	}
	if _, got, err := consumer.Read(ctx); err != nil || string(got) != "reply" {
		t.Fatalf("consumer read %q, %v; want reply", got, err)
	}
}

// TestRelayDisconnectsAPeerSendingTooMuchAlone bounds what a peer can make
// the relay hold before the other one joins.
func TestRelayDisconnectsAPeerSendingTooMuchAlone(t *testing.T) {
	base := newTestRelay(t)
	room := nextRoom(t)
	consumer := dialRole(t, base, room, "consumer")

	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	chunk := make([]byte, 256<<10)
	for i := 0; i < 8; i++ {
		if err := consumer.Write(ctx, websocket.MessageBinary, chunk); err != nil {
			break
		}
	}
	if _, _, err := consumer.Read(ctx); websocket.CloseStatus(err) != websocket.StatusPolicyViolation {
		t.Fatalf("peer alone in a room was not stopped: %v", err)
	}
}

// TestRelayClosesOversizedMessages bounds what one client can make the
// relay buffer.
func TestRelayClosesOversizedMessages(t *testing.T) {
	base := newTestRelay(t)
	room := nextRoom(t)
	consumer := dialRole(t, base, room, "consumer")
	consumer.SetReadLimit(-1)
	waitJoined(t, room, "consumer")
	// The relay streams the message to the consumer as it reads it, then
	// ends the consumer's connection once the message passes the limit: the
	// consumer must see an error, never the part it got as a whole message.
	received := make(chan error, 1)
	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(20*time.Second))
		defer cancel()
		_, reader, err := consumer.Reader(ctx)
		if err == nil {
			_, err = io.Copy(io.Discard, reader)
		}
		received <- err
	}()

	// The relay refuses the frame once it has read past the limit, while the
	// rest is still being sent. A websocket client still writing holds its
	// write side, so it cannot answer the relay's close and its read waits
	// for the deadline instead (a flake on busy CI hosts); a raw connection
	// reads the close while it writes.
	host := strings.TrimPrefix(base, "ws://")
	conn, err := net.DialTimeout("tcp", host, testtime.Slack(10*time.Second))
	if err != nil {
		t.Fatalf("dial relay: %v", err)
	}
	defer conn.Close()
	conn.SetDeadline(time.Now().Add(testtime.Slack(10 * time.Second)))
	fmt.Fprintf(conn, "GET /%s?role=provider HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"+
		"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n", room, host)
	reader := bufio.NewReader(conn)
	resp, err := http.ReadResponse(reader, nil)
	if err != nil || resp.StatusCode != http.StatusSwitchingProtocols {
		t.Fatalf("websocket handshake: %v %v", resp, err)
	}
	waitJoined(t, room, "provider")
	// A final binary frame, masked as a client's must be, with a 64-bit length.
	// A zero mask leaves the zero payload as it is.
	header := binary.BigEndian.AppendUint64([]byte{0x82, 0x80 | 127}, relayMaxMessage+1)
	go conn.Write(append(append(header, 0, 0, 0, 0), make([]byte, relayMaxMessage+1)...))
	// The relay's reply: an unmasked close frame whose payload starts with the status.
	frame := make([]byte, 4)
	if _, err := io.ReadFull(reader, frame); err != nil {
		t.Fatalf("oversized message not refused: %v", err)
	}
	if frame[0] != 0x88 || websocket.StatusCode(binary.BigEndian.Uint16(frame[2:])) != websocket.StatusMessageTooBig {
		t.Fatalf("oversized message not refused with %v: frame % x", websocket.StatusMessageTooBig, frame)
	}
	select {
	case err := <-received:
		if err == nil {
			t.Fatal("the consumer received part of an oversized message as a whole message")
		}
	case <-time.After(testtime.Slack(20 * time.Second)):
		t.Fatal("the consumer's connection was not ended after the oversized message")
	}
}

// TestRelayShowsBrowsersAPage: a browser on any path gets the page about the
// relay, never the protocol errors meant for sync peers.
func TestRelayShowsBrowsersAPage(t *testing.T) {
	srv := httptest.NewServer(relayHandler(relayPage))
	t.Cleanup(srv.Close)
	for path, want := range map[string]int{
		"/":                       http.StatusOK,
		"/asfsafas":               http.StatusNotFound,
		"/7f3a9c21?role=consumer": http.StatusNotFound,
	} {
		resp, err := http.Get(srv.URL + path)
		if err != nil {
			t.Fatalf("GET %s: %v", path, err)
		}
		body, err := io.ReadAll(resp.Body)
		resp.Body.Close()
		if err != nil {
			t.Fatalf("read %s: %v", path, err)
		}
		if resp.StatusCode != want || resp.Header.Get("Content-Type") != "text/html; charset=utf-8" {
			t.Errorf("GET %s = %d %q, want %d text/html", path, resp.StatusCode, resp.Header.Get("Content-Type"), want)
		}
		if !bytes.Equal(body, relayPage) {
			t.Errorf("GET %s did not serve the relay page: %.80q", path, body)
		}
	}
}

// TestRelayHealthReportsVersion: a deploy waits until /health names the
// release it rolled out, and the website reads it from another origin.
func TestRelayHealthReportsVersion(t *testing.T) {
	health := getHealth(t)
	if health.Status != "ok" || health.Version != "v1.2.3" {
		t.Fatalf("health = %+v, want status ok and version v1.2.3", health)
	}
	if !health.Since.Equal(relayStarted) {
		t.Fatalf("since = %v, want the relay's start %v", health.Since, relayStarted)
	}
}

type relayHealthBody struct {
	Status   string    `json:"status"`
	Version  string    `json:"version"`
	Rooms    int       `json:"rooms"`
	Sessions int64     `json:"sessions"`
	Since    time.Time `json:"since"`
}

func getHealth(t *testing.T) relayHealthBody {
	t.Helper()
	srv := httptest.NewServer(relayHealth("v1.2.3"))
	t.Cleanup(srv.Close)
	resp, err := http.Get(srv.URL + "/health")
	if err != nil {
		t.Fatalf("GET /health: %v", err)
	}
	defer resp.Body.Close()
	if got := resp.Header.Get("Access-Control-Allow-Origin"); got != "*" {
		t.Fatalf("Access-Control-Allow-Origin = %q, want *", got)
	}
	var health relayHealthBody
	if err := json.NewDecoder(resp.Body).Decode(&health); err != nil {
		t.Fatalf("decode: %v", err)
	}
	return health
}

// TestRelayCountsPairedSessions: a room counts once both machines join it,
// and a room still waiting for its second machine does not.
func TestRelayCountsPairedSessions(t *testing.T) {
	base := newTestRelay(t)
	before := getHealth(t).Sessions

	waiting := nextRoom(t)
	_ = dialRole(t, base, waiting, "provider")
	paired := nextRoom(t)
	consumer := dialRole(t, base, paired, "consumer")
	provider := dialRole(t, base, paired, "provider")

	// The relay has registered both peers once a frame crosses the room.
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	if err := provider.Write(ctx, websocket.MessageBinary, []byte("hello")); err != nil {
		t.Fatalf("provider write: %v", err)
	}
	if _, _, err := consumer.Read(ctx); err != nil {
		t.Fatalf("consumer read: %v", err)
	}
	if got := getHealth(t).Sessions - before; got != 1 {
		t.Fatalf("sessions grew by %d, want 1", got)
	}
}

// TestRelayPageAnalytics: the page stays script-free without a measurement
// ID; with one it carries the consent banner, which loads Google Analytics
// only after the visitor accepts and reports views without the address,
// which may hold a code.
func TestRelayPageAnalytics(t *testing.T) {
	if !bytes.Equal(relayPageFor("", ""), relayPage) {
		t.Fatal("the page changed without a measurement ID")
	}
	// relay.html is checked out with LF here and CRLF on Windows; both must work.
	lf := bytes.ReplaceAll(relayPage, []byte("\r\n"), []byte("\n"))
	for name, source := range map[string][]byte{"LF": lf, "CRLF": bytes.ReplaceAll(lf, []byte("\n"), []byte("\r\n"))} {
		page := string(withConsent(source, "G-TEST123", ""))
		script := "<script data-ga4=\"G-TEST123\" data-page-location=\"root\" data-privacy=\"\">\n" + string(relayConsent) + "</script>\n</body>"
		if !strings.Contains(page[strings.Index(page, "</head>"):], script) {
			t.Errorf("%s: the banner is not before </body>", name)
		}
		// Cookie settings follows the footer's last link, inside its nav.
		link := strings.Index(page, `GitHub</a> <a href="#" data-consent-open data-track-ignore>Cookie settings</a>`)
		footerNav := strings.LastIndex(page[:strings.LastIndex(page, "</footer>")], "</nav>")
		if link < 0 || link < strings.LastIndex(page, "<footer") || strings.TrimSpace(page[link+len(`GitHub</a> <a href="#" data-consent-open data-track-ignore>Cookie settings</a>`):footerNav]) != "" {
			t.Errorf("%s: Cookie settings is not the footer nav's last link", name)
		}
		// Nothing from Google loads with the page itself: only the banner's
		// script adds gtag.js, after a visitor accepts.
		if strings.Contains(page, "<script async") || strings.Contains(page, `src="https://www.googletagmanager.com`) {
			t.Errorf("%s: the page loads Google Analytics before consent", name)
		}
		// The script's own text names these attributes; count the tags.
		if strings.Count(page, "<script data-ga4=") != 1 || strings.Count(page, ">Cookie settings</a>") != 1 || strings.Count(page, "</body>") != 1 {
			t.Errorf("%s: the banner was not added exactly once", name)
		}
	}
	if string(relayPageFor("G-TEST123", "")) != string(withConsent(relayPage, "G-TEST123", "")) {
		t.Fatal("relayPageFor does not serve the embedded page with the banner")
	}
	if bytes.Contains(relayConsent, []byte("</script")) || !bytes.Contains(relayConsent, []byte("pageLocation === 'root'")) {
		t.Fatal("the consent script cannot be inlined, or lost its root-only page location")
	}
	linked := string(relayPageFor("G-TEST123", `https://example.com/privacy?a=1&b="2"`))
	if !strings.Contains(linked, `data-privacy="https://example.com/privacy?a=1&amp;b=&#34;2&#34;"`) {
		t.Error("the privacy address is not escaped into its attribute")
	}
	for _, raw := range []string{"https://imprintmcp.alexandruleca.com/privacy/#relay", "https://example.com/p"} {
		if !validPrivacyURL(raw) {
			t.Errorf("%s refused", raw)
		}
	}
	for _, raw := range []string{"http://example.com/p", "javascript:alert(1)", "https://user@example.com/", "/privacy/", "https://"} {
		if validPrivacyURL(raw) {
			t.Errorf("%q accepted", raw)
		}
	}
	for _, id := range []string{"G-TEST123", "G-ZPW1M6BCC7"} {
		if !ga4IDPattern.MatchString(id) {
			t.Errorf("%s refused", id)
		}
	}
	for _, id := range []string{"UA-1234-1", "G-abc", "G-1');alert(1)//", ""} {
		if ga4IDPattern.MatchString(id) {
			t.Errorf("%q accepted", id)
		}
	}
}

// rawPeer completes a websocket handshake by hand so the test can send a
// frame header without finishing its payload.
func rawPeer(t *testing.T, base, room, role string) net.Conn {
	t.Helper()
	host := strings.TrimPrefix(base, "ws://")
	conn, err := net.DialTimeout("tcp", host, testtime.Slack(10*time.Second))
	if err != nil {
		t.Fatalf("dial: %v", err)
	}
	t.Cleanup(func() { conn.Close() })
	fmt.Fprintf(conn, "GET /%s?role=%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"+
		"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n", room, role, host)
	resp, err := http.ReadResponse(bufio.NewReader(conn), nil)
	if err != nil || resp.StatusCode != http.StatusSwitchingProtocols {
		t.Fatalf("handshake: %v %v", resp, err)
	}
	return conn
}

// TestRelayForwardsWhileOtherRoomsStallMidMessage: a peer that starts a
// message and stalls only delays its own room.
func TestRelayForwardsWhileOtherRoomsStallMidMessage(t *testing.T) {
	base := newTestRelay(t)
	for i := 0; i < 4; i++ {
		room := nextRoom(t)
		_ = dialRole(t, base, room, "consumer")
		waitJoined(t, room, "consumer")
		p := rawPeer(t, base, room, "provider")
		waitJoined(t, room, "provider")
		// FIN|binary, masked, 16-bit length 60000, zero mask, 10 of 60000 bytes.
		if _, err := p.Write([]byte{0x82, 0x80 | 126, 0xEA, 0x60, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10}); err != nil {
			t.Fatal(err)
		}
	}
	time.Sleep(200 * time.Millisecond)
	room := nextRoom(t)
	consumer := dialRole(t, base, room, "consumer")
	waitJoined(t, room, "consumer")
	provider := dialRole(t, base, room, "provider")
	waitJoined(t, room, "provider")
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(3*time.Second))
	defer cancel()
	if err := provider.Write(ctx, websocket.MessageBinary, []byte("hello")); err != nil {
		t.Fatalf("provider write: %v", err)
	}
	start := time.Now()
	_, got, err := consumer.Read(ctx)
	if err != nil {
		t.Fatalf("an unrelated paired room stalled for %v: %v", time.Since(start).Round(time.Millisecond), err)
	}
	if string(got) != "hello" {
		t.Fatalf("got %q", got)
	}
}

// TestRelayKeepsOneWayPairedStreamsOpen: the silent peer of a one-shot pull
// only receives; the room must not close between the provider's frames.
func TestRelayKeepsOneWayPairedStreamsOpen(t *testing.T) {
	base := newTestRelay(t)
	room := nextRoom(t)
	consumer := dialRole(t, base, room, "consumer")
	waitJoined(t, room, "consumer")
	provider := dialRole(t, base, room, "provider")
	waitJoined(t, room, "provider")
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(15*time.Second))
	defer cancel()
	if err := consumer.Write(ctx, websocket.MessageBinary, []byte("GET /sync/pull")); err != nil {
		t.Fatal(err)
	}
	if _, _, err := provider.Read(ctx); err != nil {
		t.Fatal(err)
	}
	// The consumer, the silent side, never sends: its connection outlives
	// the transfer deadline several times over between messages.
	shortTransferDeadline(t, 150*time.Millisecond)
	const frames = 12
	go func() {
		for i := 0; i < frames; i++ {
			if provider.Write(ctx, websocket.MessageBinary, []byte{byte(i)}) != nil {
				return
			}
			time.Sleep(200 * time.Millisecond)
		}
	}()
	for i := 0; i < frames; i++ {
		if _, _, err := consumer.Read(ctx); err != nil {
			t.Fatalf("one-way stream cut after %d of %d frames: %v", i, frames, err)
		}
	}
}

// TestRelayKeepsAHandshakeWhenSharedHeldBudgetIsFull: a new room can still
// hold its key-exchange allowance after other waiting rooms fill the shared
// and per-address budgets.
func TestRelayKeepsAHandshakeWhenSharedHeldBudgetIsFull(t *testing.T) {
	base := newTestRelay(t)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(30*time.Second))
	defer cancel()
	fillers := int(relayHeldAddressShare / (1 << 20))
	if fillers < 1 {
		t.Fatal("address share smaller than one held message")
	}
	for i := 0; i < fillers; i++ {
		room := nextRoom(t)
		c := dialRole(t, base, room, "consumer")
		if err := c.Write(ctx, websocket.MessageBinary, make([]byte, 1<<20)); err != nil {
			t.Fatalf("filler %d: %v", i, err)
		}
		waitRoom(t, room, "held the filler", func(r *relayRoom) bool { return len(r.held) == 1 })
	}
	room := nextRoom(t)
	consumer := dialRole(t, base, room, "consumer")
	pake := []byte(`{"method":"PAKE","version":2,"msg":"ok"}`)
	if len(pake) > relayHeldRoomReserve {
		t.Fatalf("test PAKE larger than room reserve")
	}
	if err := consumer.Write(ctx, websocket.MessageText, pake); err != nil {
		t.Fatalf("consumer write: %v", err)
	}
	waitRoom(t, room, "held the handshake", func(r *relayRoom) bool { return len(r.held) == 1 })
	provider := dialRole(t, base, room, "provider")
	rctx, rcancel := context.WithTimeout(ctx, testtime.Slack(5*time.Second))
	defer rcancel()
	_, got, err := provider.Read(rctx)
	if err != nil {
		t.Fatalf("handshake dropped while shared held budget was full: %v", err)
	}
	if string(got) != string(pake) {
		t.Fatalf("got %q", got)
	}
}

// TestRelayRefusesHeldDataBeyondRoomCapacityBeforeBuffering covers the
// end-to-end waiting path, not only readRelayHeld.
func TestRelayRefusesHeldDataBeyondRoomCapacityBeforeBuffering(t *testing.T) {
	base := newTestRelay(t)
	room := nextRoom(t)
	consumer := dialRole(t, base, room, "consumer")
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	if err := consumer.Write(ctx, websocket.MessageBinary, make([]byte, relayHeldLimit)); err != nil {
		t.Fatalf("fill room: %v", err)
	}
	waitRoom(t, room, "held the room limit", func(r *relayRoom) bool {
		return r.heldBytes == relayHeldLimit
	})
	err := consumer.Write(ctx, websocket.MessageBinary, []byte("x"))
	if err == nil {
		_, _, err = consumer.Read(ctx)
	}
	if err == nil {
		t.Fatal("expected refusal after the room's held limit")
	}
}

// shortTransferDeadline lets a test cross the per-transfer deadline.
func shortTransferDeadline(t *testing.T, d time.Duration) {
	t.Helper()
	saved := relayFrameNanos.Load()
	relayFrameNanos.Store(int64(d))
	t.Cleanup(func() { relayFrameNanos.Store(saved) })
}

// pairedRoom joins a consumer, then a provider, both ready to forward.
func pairedRoom(t *testing.T) (provider, consumer *websocket.Conn) {
	t.Helper()
	provider, consumer, _ = pairedRoomID(t)
	return provider, consumer
}

func pairedRoomID(t *testing.T) (provider, consumer *websocket.Conn, room string) {
	t.Helper()
	base := newTestRelay(t)
	room = nextRoom(t)
	consumer = dialRole(t, base, room, "consumer")
	consumer.SetReadLimit(-1)
	waitJoined(t, room, "consumer")
	provider = dialRole(t, base, room, "provider")
	provider.SetReadLimit(-1)
	waitJoined(t, room, "provider")
	return provider, consumer, room
}

// TestRelayStreamsAPairedMessageAsItArrives: a paired room passes each piece
// on as it arrives, so the relay holds a piece per connection, never the
// message: the consumer reads the start of a 48 MiB message while the provider
// has not finished it, and the relay's heap stays far below the message.
func TestRelayStreamsAPairedMessageAsItArrives(t *testing.T) {
	provider, consumer := pairedRoom(t)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(30*time.Second))
	defer cancel()
	const sent = 48 << 20
	piece := make([]byte, relayThroughputChunk)
	for i := range piece {
		piece[i] = byte(i % 251)
	}
	got := make(chan int64, 1)
	var receivedSoFar atomic.Int64
	go func() {
		_, reader, err := consumer.Reader(ctx)
		if err != nil {
			got <- -1
			return
		}
		buf := make([]byte, relayThroughputChunk)
		for {
			n, err := reader.Read(buf)
			receivedSoFar.Add(int64(n))
			if err != nil {
				got <- receivedSoFar.Load()
				return
			}
		}
	}()
	runtime.GC()
	var before runtime.MemStats
	runtime.ReadMemStats(&before)
	w, err := provider.Writer(ctx, websocket.MessageBinary)
	if err != nil {
		t.Fatal(err)
	}
	for written := 0; written < sent; written += len(piece) {
		if _, err := w.Write(piece); err != nil {
			t.Fatalf("provider write after %d bytes: %v", written, err)
		}
	}
	// The message is not finished: the consumer must already have it all but
	// the last piece, which the provider's client keeps until the message ends.
	for deadline := time.Now().Add(testtime.Slack(15 * time.Second)); receivedSoFar.Load() < sent-relayThroughputChunk; {
		if time.Now().After(deadline) {
			t.Fatalf("the consumer got %d of %d bytes before the message ended: the relay waits for whole messages",
				receivedSoFar.Load(), sent)
		}
		time.Sleep(10 * time.Millisecond)
	}
	runtime.GC()
	var during runtime.MemStats
	runtime.ReadMemStats(&during)
	if grown := int64(during.HeapAlloc) - int64(before.HeapAlloc); grown > 8<<20 {
		t.Fatalf("the heap grew %d bytes with a %d-byte message in flight", grown, sent)
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	select {
	case n := <-got:
		if n != sent {
			t.Fatalf("the consumer got %d bytes, want %d", n, sent)
		}
	case <-ctx.Done():
		t.Fatal("the message never ended at the consumer")
	}
}

// maskedFrame is a client frame with a zero mask and a payload under 126
// bytes: first is FIN and the opcode (0x02 binary, 0x00 continuation).
func maskedFrame(first byte, payload ...byte) []byte {
	return append([]byte{first, 0x80 | byte(len(payload)), 0, 0, 0, 0}, payload...)
}

// TestRelayCutsAStalledTransferButNotASlowOne: a message that keeps moving,
// however slowly, goes on; one that moves at neither end within the deadline
// is cut, and the consumer sees an error, never a message.
func TestRelayCutsAStalledTransferButNotASlowOne(t *testing.T) {
	shortTransferDeadline(t, 300*time.Millisecond)
	base := newTestRelay(t)
	room := nextRoom(t)
	consumer := dialRole(t, base, room, "consumer")
	waitJoined(t, room, "consumer")
	provider := rawPeer(t, base, room, "provider")
	waitJoined(t, room, "provider")
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(20*time.Second))
	defer cancel()
	// Six one-byte pieces, 200 ms apart: 1.2 s in all, with a 300 ms deadline.
	if _, err := provider.Write(maskedFrame(0x02, 0)); err != nil {
		t.Fatal(err)
	}
	for i := byte(1); i < 6; i++ {
		time.Sleep(200 * time.Millisecond)
		first := byte(0x00)
		if i == 5 {
			first = 0x80
		}
		if _, err := provider.Write(maskedFrame(first, i)); err != nil {
			t.Fatalf("slow transfer cut after %d pieces: %v", i, err)
		}
	}
	if _, data, err := consumer.Read(ctx); err != nil || !bytes.Equal(data, []byte{0, 1, 2, 3, 4, 5}) {
		t.Fatalf("slow message: %v, %v", data, err)
	}
	// Now a message that starts, then stops.
	if _, err := provider.Write(maskedFrame(0x02, 's')); err != nil {
		t.Fatal(err)
	}
	if _, data, err := consumer.Read(ctx); err == nil {
		t.Fatalf("a stalled message reached the consumer as %q", data)
	}
	if ctx.Err() != nil {
		t.Fatal("the stalled transfer was never cut")
	}
}

// TestRelayCutsATransferWhoseReceiverStopsReading: a consumer that never
// reads cannot hold a paired room past the deadline once the relay's writes
// to it stop moving.
func TestRelayCutsATransferWhoseReceiverStopsReading(t *testing.T) {
	shortTransferDeadline(t, 300*time.Millisecond)
	provider, _, room := pairedRoomID(t)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(15*time.Second))
	defer cancel()
	// The relay cuts the consumer at the deadline, then reads what is left of
	// the message while it closes the provider: the write ends either way.
	_ = provider.Write(ctx, websocket.MessageBinary, make([]byte, 64<<20))
	if ctx.Err() != nil {
		t.Fatal("the room outlived the deadline with its consumer not reading")
	}
	// The room, and the consumer's connection with it, is gone: nothing still
	// waits on the write to the consumer.
	for deadline := time.Now().Add(testtime.Slack(10 * time.Second)); ; time.Sleep(10 * time.Millisecond) {
		roomsMu.Lock()
		_, open := rooms[room]
		roomsMu.Unlock()
		if !open {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("the room stayed open with a write to its consumer stuck")
		}
	}
}

func TestRelayCountsClientsBehindATrustedProxy(t *testing.T) {
	request := func(remote string, forwarded ...string) *http.Request {
		r := httptest.NewRequest(http.MethodGet, "/room?role=consumer", nil)
		r.RemoteAddr = remote
		for _, value := range forwarded {
			r.Header.Add("X-Forwarded-For", value)
		}
		return r
	}
	saved := relayTrustedProxies
	t.Cleanup(func() { relayTrustedProxies = saved })
	relayTrustedProxies = nil
	if got := relayClientAddress(request("10.0.0.5:1", "198.51.100.7")); got.String() != "10.0.0.5" {
		t.Fatalf("with no trusted proxy the header counted: %s", got)
	}
	var err error
	relayTrustedProxies, err = parseTrustedProxies("10.0.0.0/8, 192.0.2.9,::ffff:172.16.0.0/108")
	if got := relayClientAddress(request("172.16.5.5:1", "198.51.100.7")); got.String() != "198.51.100.7" {
		t.Fatalf("a range written as IPv4-mapped IPv6 trusted nothing: counted as %s", got)
	}
	chain := strings.TrimSuffix(strings.Repeat("192.0.2.9,", relayForwardedHops+4), ",")
	if got := relayClientAddress(request("10.0.0.5:1", "198.51.100.7,"+chain)); got.String() != "192.0.2.9" {
		t.Fatalf("past %d trusted hops: counted as %s, want the last proxy read", relayForwardedHops, got)
	}
	huge := request("10.0.0.5:1", strings.Repeat(",", 1<<20)+"198.51.100.7")
	var before, after runtime.MemStats
	runtime.ReadMemStats(&before)
	got := relayClientAddress(huge)
	runtime.ReadMemStats(&after)
	if got.String() != "198.51.100.7" || after.TotalAlloc-before.TotalAlloc > 64<<10 {
		t.Fatalf("a 1 MiB header: counted as %s, allocating %d bytes", got, after.TotalAlloc-before.TotalAlloc)
	}
	if err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct {
		remote    string
		forwarded []string
		want      string
	}{
		{"10.0.0.5:1", []string{"198.51.100.7"}, "198.51.100.7"},
		{"10.0.0.5:1", []string{"203.0.113.1, 198.51.100.7, 192.0.2.9"}, "198.51.100.7"}, // trusted hops skipped
		{"10.0.0.5:1", []string{"203.0.113.1", "198.51.100.7"}, "198.51.100.7"},          // several headers
		{"10.0.0.5:1", []string{"not an address"}, "10.0.0.5"},
		{"10.0.0.5:1", []string{"198.51.100.7, not an address"}, "10.0.0.5"},
		{"10.0.0.5:1", nil, "10.0.0.5"},
		{"10.0.0.5:1", []string{"192.0.2.9"}, "192.0.2.9"},           // only proxies: the last one
		{"203.0.113.23:1", []string{"198.51.100.7"}, "203.0.113.23"}, // untrusted socket: header ignored
		{"[::ffff:10.1.2.3]:1", []string{"[2001:db8::1]"}, "10.1.2.3"},
		{"[::ffff:10.1.2.3]:1", []string{"2001:db8::1"}, "2001:db8::1"},
	} {
		if got := relayClientAddress(request(c.remote, c.forwarded...)); got.String() != c.want {
			t.Errorf("%s %q: counted as %s, want %s", c.remote, c.forwarded, got, c.want)
		}
	}
	if _, err := parseTrustedProxies("10.0.0.0/8,nope"); err == nil {
		t.Fatal("an unparsable proxy range was accepted")
	}
	// One client behind the proxy reaches its own limit; another still gets in.
	full := netip.MustParseAddr("198.51.100.8")
	for i := 0; i < relayAddressConnectionLimit; i++ {
		if !reserveRelayConnection(full) {
			t.Fatalf("could not reserve slot %d", i+1)
		}
		t.Cleanup(func() { releaseRelayConnection(full) })
	}
	for forwarded, want := range map[string]bool{"198.51.100.8": true, "198.51.100.9": false} {
		r := request("10.0.0.5:1", forwarded)
		r.Header.Set("Upgrade", "websocket")
		response := httptest.NewRecorder()
		relayHandler(relayPage).ServeHTTP(response, r)
		if refused := response.Code == http.StatusTooManyRequests; refused != want {
			t.Errorf("client %s: HTTP %d, refused %v, want %v", forwarded, response.Code, refused, want)
		}
	}
}

func TestRelayCountsCloudflaresVisitorsByTheAddressCloudflareNames(t *testing.T) {
	request := func(remote, forwarded string, connecting ...string) *http.Request {
		r := httptest.NewRequest(http.MethodGet, "/room?role=consumer", nil)
		r.RemoteAddr = remote
		if forwarded != "" {
			r.Header.Set("X-Forwarded-For", forwarded)
		}
		for _, value := range connecting {
			r.Header.Add("CF-Connecting-IP", value)
		}
		return r
	}
	savedProxies, savedCloudflare := relayTrustedProxies, relayCloudflare
	t.Cleanup(func() { relayTrustedProxies, relayCloudflare = savedProxies, savedCloudflare })
	relayTrustedProxies = []netip.Prefix{netip.MustParsePrefix("10.0.1.0/24")}
	relayCloudflare = nil
	// Without --cloudflare the header names nobody.
	if got := relayClientAddress(request("10.0.1.5:1", "173.245.48.10", "203.0.113.7")); got.String() != "173.245.48.10" {
		t.Fatalf("without --cloudflare: counted as %s", got)
	}
	ranges := filepath.Join(t.TempDir(), "cloudflare-ips")
	if err := os.WriteFile(ranges, []byte("# Cloudflare's ranges\n173.245.48.0/20\n\n2400:cb00::/32  # IPv6\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	var err error
	if relayCloudflare, err = parseCloudflareRanges("@" + ranges); err != nil || len(relayCloudflare) != 2 {
		t.Fatalf("@FILE read %v, %v", relayCloudflare, err)
	}
	for _, c := range []struct {
		name, remote, forwarded string
		connecting              []string
		want                    string
	}{
		{"Traefik names Cloudflare's edge", "10.0.1.5:1", "173.245.48.10", []string{"203.0.113.7"}, "203.0.113.7"},
		{"an IPv6 edge and visitor", "10.0.1.5:1", "2400:cb00::9", []string{"2001:db8::7"}, "2001:db8::7"},
		{"Cloudflare connects without a proxy between", "173.245.48.10:1", "", []string{"203.0.113.7"}, "203.0.113.7"},
		{"a visitor who reached the server directly forges it", "10.0.1.5:1", "198.51.100.9", []string{"203.0.113.7"}, "198.51.100.9"},
		{"a direct socket forges it", "198.51.100.9:1", "", []string{"203.0.113.7"}, "198.51.100.9"},
		{"the edge sends none", "10.0.1.5:1", "173.245.48.10", nil, "173.245.48.10"},
		{"the edge sends nonsense", "10.0.1.5:1", "173.245.48.10", []string{"not an address"}, "173.245.48.10"},
		{"two headers are not Cloudflare's one", "10.0.1.5:1", "173.245.48.10", []string{"203.0.113.7", "203.0.113.8"}, "173.245.48.10"},
	} {
		if got := relayClientAddress(request(c.remote, c.forwarded, c.connecting...)); got.String() != c.want {
			t.Errorf("%s: counted as %s, want %s", c.name, got, c.want)
		}
	}
	for _, bad := range []string{"", "@" + filepath.Join(t.TempDir(), "missing"), "173.245.48.0/20,nope"} {
		if _, err := parseCloudflareRanges(bad); err == nil {
			t.Errorf("%q was accepted", bad)
		}
	}
}

func TestRelayRefusesInvalidPortsBeforeListening(t *testing.T) {
	if value, ok := os.LookupEnv("ISTARYO_TEST_RELAY_PORT"); ok {
		// Even a broken implementation must not bind a listener in this test.
		// An unrelated peer option without --peers fails after port parsing.
		args := []string{"--port", value}
		if strings.HasPrefix(value, "=") {
			args = []string{"--port" + value}
		}
		Relay(append(args, "--peer-port", "8431"), "test")
		return
	}
	for _, value := range []string{"84x0", "--help", "=bad", "=", "0", "-1", "=65536", "1", "=65535", "8430"} {
		t.Run(value, func(t *testing.T) {
			c := exec.Command(os.Args[0], "-test.run=^TestRelayRefusesInvalidPortsBeforeListening$")
			c.Env = append(os.Environ(), "ISTARYO_TEST_RELAY_PORT="+value)
			out, err := c.CombinedOutput()
			want := "--port takes a port number from 1 to 65535"
			if value == "1" || value == "=65535" || value == "8430" {
				want = "--peer-port, --peer-tls-* and --peer-secret apply only with --peers"
			}
			if err == nil || !strings.Contains(string(out), want) {
				t.Fatalf("relay --port %q returned %v, %s; want error %q", value, err, out, want)
			}
		})
	}
}

func TestRelayArgsRefuseAValueFlagWithNothingAfterIt(t *testing.T) {
	// A shell-form command whose ${CF_IPS} expands to nothing ends with a
	// bare --cloudflare: the relay must not start without its ranges.
	for _, flag := range []string{"--cloudflare", "--trusted-proxy", "--peers", "--peer-secret", "--peer-tls-cert", "--peer-tls-key", "--peer-tls-ca", "--port"} {
		if got, err := relayArgs([]string{"--port", "8430", flag}); err == nil {
			t.Errorf("relayArgs took a bare trailing %s: %q", flag, got)
		}
	}
	if _, err := relayArgs([]string{"--cloudflare", "@/run/share/cloudflare-ips", "--public-links-open"}); err != nil {
		t.Fatalf("relayArgs refused a flag with its value: %v", err)
	}
}

// `istaryo relay --help` on a server must not start a second relay nobody
// meant to run: it prints every flag the relay takes and returns.
func TestRelayHelpPrintsItsFlagsWithoutStartingARelay(t *testing.T) {
	for _, args := range [][]string{{"--help"}, {"-h"}, {"--port", "0", "--help"}} {
		t.Run(strings.Join(args, " "), func(t *testing.T) {
			read, write, err := os.Pipe()
			if err != nil {
				t.Fatal(err)
			}
			stdout := os.Stdout
			os.Stdout = write
			done := make(chan struct{})
			go func() {
				defer close(done)
				Relay(args, "test")
			}()
			select {
			case <-done:
			case <-time.After(5 * time.Second):
				os.Stdout = stdout
				t.Fatalf("relay %v kept running instead of printing its usage", args)
			}
			os.Stdout = stdout
			write.Close()
			printed, _ := io.ReadAll(read)
			for flag := range relayValueFlags {
				if !strings.Contains(string(printed), flag) {
					t.Errorf("usage does not name %s:\n%s", flag, printed)
				}
			}
			for flag := range relayShareFlags {
				if !strings.Contains(string(printed), flag) {
					t.Errorf("usage does not name %s", flag)
				}
			}
		})
	}
}

func TestRelayHelpIsNotReadFromAFlagsValue(t *testing.T) {
	if relayHelp([]string{"--privacy-url", "--help"}) {
		t.Error("--help as --privacy-url's value was read as a request for help")
	}
	if !relayHelp([]string{"--port", "8430", "-h"}) {
		t.Error("-h after a flag's value was not read as a request for help")
	}
}
