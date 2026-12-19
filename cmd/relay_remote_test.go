package cmd

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"strings"
	"testing"
	"time"

	"github.com/hunter/imprint/internal/testtime"
	"nhooyr.io/websocket"
)

type remoteTest struct {
	t   *testing.T
	rr  *remoteRelay
	srv *httptest.Server
}

// newRemoteTest runs the relay with its /_remote channel, as relayServer
// builds it, keeping the channel's state for the test to inspect.
func newRemoteTest(t *testing.T) *remoteTest {
	t.Helper()
	return newRemoteTestWith(t, func(*remoteRelay) {})
}

// newRemoteTestWith changes the channel's limits before it serves anything.
func newRemoteTestWith(t *testing.T, set func(*remoteRelay)) *remoteTest {
	t.Helper()
	rr := newRemoteRelay()
	set(rr)
	srv := httptest.NewServer(relayServer("v1.2.3", relayPage, nil, rr))
	t.Cleanup(srv.Close)
	return &remoteTest{t: t, rr: rr, srv: srv}
}

func (rt *remoteTest) wsURL(path string) string {
	return "ws" + strings.TrimPrefix(rt.srv.URL, "http") + path
}

// testRemoteKey is a key hash, as a device announces it, and its id.
func testRemoteKey(seed string) (key, id string) {
	sum := sha256.Sum256([]byte("remote " + seed))
	return base64.RawURLEncoding.EncodeToString(sum[:]), remoteID(sum[:])
}

func remoteTestContext() (context.Context, context.CancelFunc) {
	return context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
}

type testRemoteDevice struct {
	t    *testing.T
	conn *websocket.Conn
}

func (rt *remoteTest) device() *testRemoteDevice {
	rt.t.Helper()
	return dialRemoteDevice(rt.t, rt.wsURL(remotePath), nil)
}

func dialRemoteDevice(t *testing.T, url string, options *websocket.DialOptions) *testRemoteDevice {
	t.Helper()
	ctx, cancel := remoteTestContext()
	defer cancel()
	conn, _, err := websocket.Dial(ctx, url, options)
	if err != nil {
		t.Fatalf("dial the device path: %v", err)
	}
	conn.SetReadLimit(-1)
	t.Cleanup(func() { conn.CloseNow() })
	return &testRemoteDevice{t: t, conn: conn}
}

func (d *testRemoteDevice) raw(kind websocket.MessageType, data []byte) error {
	ctx, cancel := remoteTestContext()
	defer cancel()
	return d.conn.Write(ctx, kind, data)
}

func (d *testRemoteDevice) send(message any) {
	d.t.Helper()
	data, err := json.Marshal(message)
	if err != nil {
		d.t.Fatal(err)
	}
	if err := d.raw(websocket.MessageText, data); err != nil {
		d.t.Fatalf("device write %s: %v", data, err)
	}
}

func (d *testRemoteDevice) data(conn uint32, payload []byte) {
	d.t.Helper()
	if err := d.raw(websocket.MessageBinary, append(binary.BigEndian.AppendUint32(nil, conn), payload...)); err != nil {
		d.t.Fatalf("device data: %v", err)
	}
}

type remoteTestMessage struct {
	Op     string   `json:"op"`
	IDs    []string `json:"ids"`
	Conn   uint32   `json:"conn"`
	ID     string   `json:"id"`
	Reason string   `json:"reason"`
	frame  []byte   // a binary frame, whose Op is ""
}

func (d *testRemoteDevice) next() remoteTestMessage {
	d.t.Helper()
	ctx, cancel := remoteTestContext()
	defer cancel()
	kind, data, err := d.conn.Read(ctx)
	if err != nil {
		d.t.Fatalf("device read: %v", err)
	}
	if kind == websocket.MessageBinary {
		return remoteTestMessage{frame: data}
	}
	var m remoteTestMessage
	if err := json.Unmarshal(data, &m); err != nil || m.Op == "" {
		d.t.Fatalf("the relay sent the device %q", data)
	}
	return m
}

func (d *testRemoteDevice) expect(op string) remoteTestMessage {
	d.t.Helper()
	m := d.next()
	if m.Op != op {
		d.t.Fatalf("the device got %+v (a frame of %d bytes), want %s", m, len(m.frame), op)
	}
	return m
}

// expectData reads one binary frame and checks it is payload for conn.
func (d *testRemoteDevice) expectData(conn uint32, payload []byte) {
	d.t.Helper()
	m := d.next()
	if m.frame == nil || len(m.frame) < 4 {
		d.t.Fatalf("the device got %+v, want data for %d", m, conn)
	}
	if got := binary.BigEndian.Uint32(m.frame); got != conn || !bytes.Equal(m.frame[4:], payload) {
		d.t.Fatalf("the device got %d bytes for %d, want %d for %d", len(m.frame)-4, got, len(payload), conn)
	}
}

func (d *testRemoteDevice) announce(keys ...string) []string {
	d.t.Helper()
	d.send(map[string]any{"op": "announce", "keys": keys})
	return d.expect("announced").IDs
}

func (d *testRemoteDevice) withdraw(keys ...string) []string {
	d.t.Helper()
	d.send(map[string]any{"op": "withdraw", "keys": keys})
	return d.expect("withdrawn").IDs
}

// closedWith reads until the relay closes conn and returns its close frame.
func closedWith(t *testing.T, conn *websocket.Conn) websocket.CloseError {
	t.Helper()
	ctx, cancel := remoteTestContext()
	defer cancel()
	for {
		_, _, err := conn.Read(ctx)
		if err == nil {
			continue
		}
		var closed websocket.CloseError
		if !errors.As(err, &closed) {
			t.Fatalf("the connection ended without a close frame: %v", err)
		}
		return closed
	}
}

// dialController opens id's controller connection, as a page on another
// origin does.
func (rt *remoteTest) dialController(id string, options *websocket.DialOptions) (*websocket.Conn, *http.Response, error) {
	return dialRemoteController(rt.t, rt.wsURL(remotePath+"/"+id), options)
}

func dialRemoteController(t *testing.T, url string, options *websocket.DialOptions) (*websocket.Conn, *http.Response, error) {
	t.Helper()
	if options == nil {
		options = &websocket.DialOptions{}
	}
	if options.HTTPHeader == nil {
		options.HTTPHeader = http.Header{}
	}
	options.HTTPHeader.Set("Origin", "https://controller.example")
	ctx, cancel := remoteTestContext()
	defer cancel()
	conn, resp, err := websocket.Dial(ctx, url, options)
	if conn != nil {
		conn.SetReadLimit(-1)
		t.Cleanup(func() { conn.CloseNow() })
	}
	return conn, resp, err
}

func (rt *remoteTest) controller(id string) *websocket.Conn {
	rt.t.Helper()
	conn, _, err := rt.dialController(id, nil)
	if err != nil {
		rt.t.Fatalf("a controller of %s: %v", id, err)
	}
	return conn
}

// refused checks that a controller of id is refused with want before any
// WebSocket opens.
func (rt *remoteTest) refused(id string, want int) {
	rt.t.Helper()
	refusedAt(rt.t, rt.wsURL(remotePath+"/"+id), want)
}

func refusedAt(t *testing.T, url string, want int) {
	t.Helper()
	conn, resp, err := dialRemoteController(t, url, nil)
	if err == nil || resp == nil || resp.StatusCode != want {
		status := 0
		if resp != nil {
			status = resp.StatusCode
		}
		t.Fatalf("a controller at %s: status %d, %v (a WebSocket: %v), want %d", url, status, err, conn != nil, want)
	}
}

func sendRemote(t *testing.T, conn *websocket.Conn, payload []byte) {
	t.Helper()
	ctx, cancel := remoteTestContext()
	defer cancel()
	if err := conn.Write(ctx, websocket.MessageBinary, payload); err != nil {
		t.Fatalf("controller write: %v", err)
	}
}

func readRemote(t *testing.T, conn *websocket.Conn) []byte {
	t.Helper()
	ctx, cancel := remoteTestContext()
	defer cancel()
	kind, data, err := conn.Read(ctx)
	if err != nil || kind != websocket.MessageBinary {
		t.Fatalf("controller read: kind %v, %v", kind, err)
	}
	return data
}

func (rt *remoteTest) waitGone(id string) {
	rt.t.Helper()
	for deadline := time.Now().Add(testtime.Slack(10 * time.Second)); rt.rr.announces(id); time.Sleep(2 * time.Millisecond) {
		if time.Now().After(deadline) {
			rt.t.Fatalf("id %s is still announced", id)
		}
	}
}

func TestRemoteIDFollowsItsVector(t *testing.T) {
	// Devices and controllers derive the same id: SHA-256 of
	// "imprint-remote-v1", a zero byte and the key hash, its first 15 bytes
	// in base32 lower case. The vector was computed apart from this code.
	hash := make([]byte, 32)
	for i := range hash {
		hash[i] = byte(i)
	}
	if got := remoteID(hash); got != "rkebuoixomphjpvw2l4a6w7z" {
		t.Fatalf("remoteID = %s", got)
	}
	ids, problem := remoteIDs([]string{"AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"})
	if problem != "" || len(ids) != 1 || ids[0] != "rkebuoixomphjpvw2l4a6w7z" {
		t.Fatalf("remoteIDs = %v, %q", ids, problem)
	}
	// A Public link's id from the same bytes is another: the two never meet.
	if remoteID(hash) == shareLinkID(hash) {
		t.Fatal("a remote id is a link id")
	}
}

// TestRemoteControllersReachOnlyAnnouncedIDs: a controller joins only a
// device that announced its key hash; every other id is refused before the
// upgrade, as are withdrawn ids and those of a device that left.
func TestRemoteControllersReachOnlyAnnouncedIDs(t *testing.T) {
	rt := newRemoteTest(t)
	key, id := testRemoteKey("announced")
	_, other := testRemoteKey("never announced")
	rt.refused(id, http.StatusNotFound)
	for _, path := range []string{"NOT-AN-ID", id + "/more", strings.ToUpper(id), ""} {
		refusedAt(t, rt.wsURL(remotePath+"/"+path), http.StatusNotFound)
	}

	d := rt.device()
	if ids := d.announce(key); len(ids) != 1 || ids[0] != id {
		t.Fatalf("announced %v, want [%s]", ids, id)
	}
	rt.refused(other, http.StatusNotFound)
	ctrl := rt.controller(id)
	if open := d.expect("open"); open.Conn != 1 || open.ID != id {
		t.Fatalf("open %+v", open)
	}

	// Withdrawn: no new controller reaches the device by it, and the one
	// joined goes on until the device closes it.
	if ids := d.withdraw(key); len(ids) != 1 || ids[0] != id {
		t.Fatalf("withdrawn %v", ids)
	}
	rt.refused(id, http.StatusNotFound)
	sendRemote(t, ctrl, []byte("still joined"))
	d.expectData(1, []byte("still joined"))
	d.send(map[string]any{"op": "close", "conn": 1})
	if got := closedWith(t, ctrl); got.Code != websocket.StatusNormalClosure || got.Reason != "closed by the device" {
		t.Fatalf("a controller the device closed: %v", got)
	}

	// A device that left takes its ids with it.
	again, againID := testRemoteKey("announced by a device that leaves")
	d.announce(again)
	d.conn.Close(websocket.StatusNormalClosure, "")
	rt.waitGone(againID)
	rt.refused(againID, http.StatusNotFound)
	rt.rr.mu.Lock()
	left := len(rt.rr.announced) + len(rt.rr.joined)
	rt.rr.mu.Unlock()
	if left != 0 {
		t.Fatalf("the relay still holds %d ids", left)
	}
}

// TestRemotePassesFramesBothWaysUnchanged: every byte, empty frames and
// bytes that are not UTF-8 included, and the device learns which
// connection each frame is on.
func TestRemotePassesFramesBothWaysUnchanged(t *testing.T) {
	rt := newRemoteTest(t)
	key, id := testRemoteKey("frames")
	key2, id2 := testRemoteKey("frames, another controller")
	d := rt.device()
	d.announce(key, key2)
	first := rt.controller(id)
	if open := d.expect("open"); open.Conn != 1 || open.ID != id {
		t.Fatalf("open %+v", open)
	}
	second := rt.controller(id2)
	if open := d.expect("open"); open.Conn != 2 || open.ID != id2 {
		t.Fatalf("open %+v", open)
	}

	whole := make([]byte, remotePayloadLimit)
	for i := range whole {
		whole[i] = byte(i * 7)
	}
	payloads := [][]byte{{0xff, 0xfe, 0x00, 0x80, 0xc3}, {}, []byte(`{"op":"announce"}`), whole}
	for _, payload := range payloads {
		sendRemote(t, first, payload)
		d.expectData(1, payload)
		d.data(1, payload)
		if got := readRemote(t, first); !bytes.Equal(got, payload) {
			t.Fatalf("the controller got %d bytes, want %d", len(got), len(payload))
		}
	}
	// Each controller hears only its own connection.
	d.data(2, []byte("for the second"))
	d.data(1, []byte("for the first"))
	if got := readRemote(t, second); string(got) != "for the second" {
		t.Fatalf("the second controller got %q", got)
	}
	if got := readRemote(t, first); string(got) != "for the first" {
		t.Fatalf("the first controller got %q", got)
	}
	sendRemote(t, second, []byte{0x01})
	d.expectData(2, []byte{0x01})

	// A controller that leaves: its device is told, and what comes for it
	// later is dropped.
	first.Close(websocket.StatusNormalClosure, "")
	if closed := d.expect("closed"); closed.Conn != 1 || closed.Reason != remoteLeft {
		t.Fatalf("closed %+v", closed)
	}
	d.data(1, []byte("too late"))
	d.data(2, []byte("still here"))
	if got := readRemote(t, second); string(got) != "still here" {
		t.Fatalf("the second controller got %q", got)
	}
}

// TestRemoteClosesDevicesThatBreakTheProtocol: each bad message ends the
// device's connection with 1008 and why.
func TestRemoteClosesDevicesThatBreakTheProtocol(t *testing.T) {
	rt := newRemoteTest(t)
	key, _ := testRemoteKey("good")
	sum := sha256.Sum256([]byte("33 bytes"))
	// The last character carries two bits past the 32 bytes: set, they spell
	// the same hash another way.
	const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
	twoWays := key[:42] + string(alphabet[strings.IndexByte(alphabet, key[42])|1])
	tooMany := make([]string, remoteKeysPerDevice+1)
	for i := range tooMany {
		tooMany[i], _ = testRemoteKey(fmt.Sprint("many ", i))
	}
	text := func(message any) []byte {
		data, _ := json.Marshal(message)
		return data
	}
	for name, c := range map[string]struct {
		kind   websocket.MessageType
		data   []byte
		reason string
	}{
		"a short hash":      {websocket.MessageText, text(map[string]any{"op": "announce", "keys": []string{key[:42]}}), "a key hash is 32 bytes"},
		"a padded hash":     {websocket.MessageText, text(map[string]any{"op": "announce", "keys": []string{key + "="}}), "a key hash is 32 bytes"},
		"standard base64":   {websocket.MessageText, text(map[string]any{"op": "announce", "keys": []string{"+" + key[1:]}}), "a key hash is 32 bytes"},
		"33 bytes":          {websocket.MessageText, text(map[string]any{"op": "announce", "keys": []string{base64.RawURLEncoding.EncodeToString(append(sum[:], 0))}}), "a key hash is 32 bytes"},
		"another spelling":  {websocket.MessageText, text(map[string]any{"op": "announce", "keys": []string{twoWays}}), "a key hash is 32 bytes"},
		"a bad withdrawal":  {websocket.MessageText, text(map[string]any{"op": "withdraw", "keys": []string{"x"}}), "a key hash is 32 bytes"},
		"65 hashes":         {websocket.MessageText, text(map[string]any{"op": "announce", "keys": tooMany}), "at most 64 key hashes"},
		"no JSON":           {websocket.MessageText, []byte("announce"), "one JSON message"},
		"an unknown op":     {websocket.MessageText, text(map[string]any{"op": "present"}), "unknown op"},
		"a close of 0":      {websocket.MessageText, text(map[string]any{"op": "close", "conn": 0}), "did not open"},
		"a close of 7":      {websocket.MessageText, text(map[string]any{"op": "close", "conn": 7}), "did not open"},
		"a close of none":   {websocket.MessageText, text(map[string]any{"op": "close"}), "names its connection"},
		"a short frame":     {websocket.MessageBinary, []byte{0, 0, 1}, "4-byte connection number"},
		"data for 7":        {websocket.MessageBinary, []byte{0, 0, 0, 7, 'x'}, "did not open"},
		"data for 0, empty": {websocket.MessageBinary, []byte{0, 0, 0, 0}, "did not open"},
	} {
		d := rt.device()
		if err := d.raw(c.kind, c.data); err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		if got := closedWith(t, d.conn); got.Code != websocket.StatusPolicyViolation || !strings.Contains(got.Reason, c.reason) {
			t.Errorf("%s: closed with %v, want 1008 %q", name, got, c.reason)
		}
	}

	// 64 hashes fit, over as many messages as the device likes; one more
	// does not.
	d := rt.device()
	d.announce(tooMany[:40]...)
	d.announce(tooMany[30:64]...) // ten of them again
	d.send(map[string]any{"op": "announce", "keys": tooMany[64:]})
	if got := closedWith(t, d.conn); got.Code != websocket.StatusPolicyViolation || !strings.Contains(got.Reason, "at most 64") {
		t.Fatalf("a 65th hash: %v", got)
	}
}

// TestRemoteTakesSixteenControllersPerDevice: the 17th is refused with 503
// before the upgrade, though a controller replacing one already joined
// still comes in.
func TestRemoteTakesSixteenControllersPerDevice(t *testing.T) {
	rt := newRemoteTest(t)
	d := rt.device()
	keys := make([]string, remoteControllersPerDevice+1)
	ids := make([]string, len(keys))
	for i := range keys {
		keys[i], ids[i] = testRemoteKey(fmt.Sprint("controller ", i))
	}
	d.announce(keys...)
	joined := make([]*websocket.Conn, remoteControllersPerDevice)
	for i := range joined {
		joined[i] = rt.controller(ids[i])
		d.expect("open")
	}
	rt.refused(ids[remoteControllersPerDevice], http.StatusServiceUnavailable)
	rt.controller(ids[0]) // replaces the first
	if closed := d.expect("closed"); closed.Conn != 1 || closed.Reason != remoteReplaced {
		t.Fatalf("closed %+v", closed)
	}
	if open := d.expect("open"); open.Conn != 17 || open.ID != ids[0] {
		t.Fatalf("open %+v", open)
	}
	rt.refused(ids[remoteControllersPerDevice], http.StatusServiceUnavailable)
	// One leaves, and there is room again.
	joined[5].Close(websocket.StatusNormalClosure, "")
	d.expect("closed")
	rt.controller(ids[remoteControllersPerDevice])
	if open := d.expect("open"); open.ID != ids[remoteControllersPerDevice] {
		t.Fatalf("open %+v", open)
	}
}

// TestRemoteReplacesTheOlderControllerOnAnID: one connection per id.
func TestRemoteReplacesTheOlderControllerOnAnID(t *testing.T) {
	rt := newRemoteTest(t)
	key, id := testRemoteKey("replaced")
	d := rt.device()
	d.announce(key)
	older := rt.controller(id)
	d.expect("open")
	newer := rt.controller(id)
	if got := closedWith(t, older); got.Code != websocket.StatusNormalClosure || got.Reason != remoteReplaced {
		t.Fatalf("the older controller: %v", got)
	}
	if closed := d.expect("closed"); closed.Conn != 1 || closed.Reason != remoteReplaced {
		t.Fatalf("closed %+v", closed)
	}
	if open := d.expect("open"); open.Conn != 2 || open.ID != id {
		t.Fatalf("open %+v", open)
	}
	d.data(1, []byte("to the older"))
	d.data(2, []byte("to the newer"))
	if got := readRemote(t, newer); string(got) != "to the newer" {
		t.Fatalf("the newer controller got %q", got)
	}
}

// TestRemoteClosesASenderOfAFrameOverTheLimit, either side.
func TestRemoteClosesASenderOfAFrameOverTheLimit(t *testing.T) {
	rt := newRemoteTest(t)
	key, id := testRemoteKey("too big")
	d := rt.device()
	d.announce(key)
	ctrl := rt.controller(id)
	d.expect("open")
	sendRemote(t, ctrl, make([]byte, remotePayloadLimit+1))
	if got := closedWith(t, ctrl); got.Code != websocket.StatusMessageTooBig {
		t.Fatalf("a controller's frame over 1 MiB: %v", got)
	}
	if closed := d.expect("closed"); closed.Conn != 1 || closed.Reason != remoteBrokeLimit {
		t.Fatalf("closed %+v", closed)
	}

	other := rt.controller(id)
	d.expect("open")
	d.data(2, make([]byte, remotePayloadLimit+1))
	if got := closedWith(t, d.conn); got.Code != websocket.StatusMessageTooBig {
		t.Fatalf("a device's frame over 1 MiB: %v", got)
	}
	if got := closedWith(t, other); got.Code != websocket.StatusGoingAway {
		t.Fatalf("the controller of a device closed for a big frame: %v", got)
	}
}

func TestRemoteBucketTakesItsBurstThenItsRate(t *testing.T) {
	b := remoteBucket{burst: 3, refill: 100 * time.Millisecond}
	now := time.Unix(1000, 0)
	for i := range 3 {
		if !b.take(now) {
			t.Fatalf("frame %d of the burst refused", i+1)
		}
	}
	if b.take(now) {
		t.Fatal("a frame past the burst taken")
	}
	// The refused frame counts too: one refill later the bucket is still
	// empty, two later it holds one.
	if b.take(now.Add(100 * time.Millisecond)) {
		t.Fatal("a frame taken before the bucket refilled")
	}
	b = remoteBucket{burst: 3, refill: 100 * time.Millisecond}
	for range 3 {
		b.take(now)
	}
	if !b.take(now.Add(100 * time.Millisecond)) {
		t.Fatal("a frame refused after one refill")
	}
}

// TestRemoteClosesASenderPastItsFrameRate, either side, and a controller
// that sends text.
func TestRemoteClosesASenderPastItsFrameRate(t *testing.T) {
	rt := newRemoteTest(t)
	key, id := testRemoteKey("fast")
	d := rt.device()
	d.announce(key)

	flood := func(write func() error) {
		for range 5000 {
			if write() != nil {
				return
			}
		}
	}
	ctrl := rt.controller(id)
	d.expect("open")
	go flood(func() error {
		ctx, cancel := remoteTestContext()
		defer cancel()
		return ctrl.Write(ctx, websocket.MessageBinary, []byte("x"))
	})
	if got := closedWith(t, ctrl); got.Code != websocket.StatusPolicyViolation || !strings.Contains(got.Reason, "at most 100 frames") {
		t.Fatalf("a controller past its rate: %v", got)
	}
	for {
		if m := d.next(); m.Op == "closed" {
			if m.Conn != 1 || m.Reason != remoteBrokeLimit {
				t.Fatalf("closed %+v", m)
			}
			break
		}
	}

	text := rt.controller(id)
	d.expect("open")
	ctx, cancel := remoteTestContext()
	defer cancel()
	if err := text.Write(ctx, websocket.MessageText, []byte("hello")); err != nil {
		t.Fatal(err)
	}
	if got := closedWith(t, text); got.Code != websocket.StatusPolicyViolation || got.Reason != "a controller sends binary frames" {
		t.Fatalf("a controller's text frame: %v", got)
	}
	if closed := d.expect("closed"); closed.Conn != 2 || closed.Reason != remoteBrokeLimit {
		t.Fatalf("closed %+v", closed)
	}

	// The device's bucket is larger, as it carries all its controllers.
	frame := binary.BigEndian.AppendUint32(nil, 2) // a controller that left: dropped
	go flood(func() error { return d.raw(websocket.MessageBinary, frame) })
	if got := closedWith(t, d.conn); got.Code != websocket.StatusPolicyViolation || !strings.Contains(got.Reason, "at most 400 frames") {
		t.Fatalf("a device past its rate: %v", got)
	}
}

// TestRemoteDeviceThatLeavesClosesItsControllers.
func TestRemoteDeviceThatLeavesClosesItsControllers(t *testing.T) {
	rt := newRemoteTest(t)
	key, id := testRemoteKey("leaving device")
	key2, id2 := testRemoteKey("leaving device, second")
	d := rt.device()
	d.announce(key, key2)
	first, second := rt.controller(id), rt.controller(id2)
	d.expect("open")
	d.expect("open")
	d.conn.Close(websocket.StatusNormalClosure, "")
	for _, ctrl := range []*websocket.Conn{first, second} {
		if got := closedWith(t, ctrl); got.Code != websocket.StatusGoingAway || got.Reason != "the device left" {
			t.Fatalf("a controller of a device that left: %v", got)
		}
	}
	rt.waitGone(id)
	rt.refused(id2, http.StatusNotFound)
}

// pausedReaderDial dials for a reader that stops reading and may start
// again. Its receive buffer is fixed, so what the kernels hold for it is
// bounded, and above loopback's 64 KiB segment: once it reads again it
// takes what waits at once. Below the segment it would be fed by
// zero-window probes a few KiB at a time, on a loaded machine more slowly
// than the relay's write timeout allows.
func pausedReaderDial() *websocket.DialOptions { return receiveBufferDial(256 << 10) }

// stoppedReaderDial dials for a reader that never reads again: with 4 KiB
// to receive into, the relay's write of a larger frame stops in its middle.
func stoppedReaderDial() *websocket.DialOptions { return receiveBufferDial(4 << 10) }

func receiveBufferDial(size int) *websocket.DialOptions {
	return &websocket.DialOptions{HTTPClient: &http.Client{Transport: &http.Transport{
		DialContext: func(ctx context.Context, network, addr string) (net.Conn, error) {
			conn, err := (&net.Dialer{}).DialContext(ctx, network, addr)
			if err == nil {
				_ = conn.(*net.TCPConn).SetReadBuffer(size)
			}
			return conn, err
		},
	}}}
}

// relayTrackedNow is the set of client sockets the relay tracks now.
func relayTrackedNow() map[*websocket.Conn]bool {
	relayClientsMu.Lock()
	defer relayClientsMu.Unlock()
	now := make(map[*websocket.Conn]bool, len(relayClients))
	for conn := range relayClients {
		now[conn] = true
	}
	return now
}

// TestRemoteEndsAJoinThatFallsBehind: a controller that stops reading is
// cut once its queue is full, and so is one that sends faster than its
// device reads; the device and its other controllers go on.
func TestRemoteEndsAJoinThatFallsBehind(t *testing.T) {
	rt := newRemoteTestWith(t, func(rr *remoteRelay) { rr.queueLimit = 256 << 10 })
	key, id := testRemoteKey("behind")
	d := rt.device()
	d.announce(key)
	stuck, _, err := rt.dialController(id, pausedReaderDial())
	if err != nil {
		t.Fatal(err)
	}
	d.expect("open")
	payload := make([]byte, 128<<10)
	for range 200 { // more than the kernels' buffers take before the queue fills
		d.data(1, payload) // dropped once the controller is cut
	}
	if closed := d.expect("closed"); closed.Conn != 1 || closed.Reason != remoteFellBehind {
		t.Fatalf("closed %+v", closed)
	}
	if got := closedWith(t, stuck); got.Code != websocket.StatusTryAgainLater {
		t.Fatalf("a controller that fell behind: %v", got)
	}
	rt.rr.mu.Lock()
	joined := len(rt.rr.joined)
	rt.rr.mu.Unlock()
	if joined != 0 {
		t.Fatal("the relay kept the controller that fell behind")
	}

	// A device that reads too slowly for its controller: the controller is
	// cut, not the device.
	slowKey, slowID := testRemoteKey("slow device")
	slow := dialRemoteDevice(t, rt.wsURL(remotePath), pausedReaderDial())
	slow.announce(slowKey)
	flooding := rt.controller(slowID)
	slow.expect("open")
	go func() {
		for range 96 { // within the controller's burst, and more than the kernels take
			ctx, cancel := remoteTestContext()
			err := flooding.Write(ctx, websocket.MessageBinary, payload)
			cancel()
			if err != nil {
				return
			}
		}
	}()
	if got := closedWith(t, flooding); got.Code != websocket.StatusTryAgainLater || got.Reason != "the device fell behind; reconnect" {
		t.Fatalf("a controller whose device falls behind: %v", got)
	}
	for {
		if m := slow.next(); m.Op == "closed" {
			if m.Conn != 1 || m.Reason != remoteDeviceBehind {
				t.Fatalf("closed %+v", m)
			}
			break
		}
	}
	slow.announce() // the device's connection still answers
	// Nothing waits any more, and the pool holds nothing.
	for deadline := time.Now().Add(testtime.Slack(5 * time.Second)); rt.rr.queued.Load() != 0; time.Sleep(5 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatalf("the pool still holds %d bytes", rt.rr.queued.Load())
		}
	}
}

// TestRemoteCutsAControllerThatNeverReadsAgain: once its join ends, the
// frame the relay is writing to it gets the cut grace, and then its socket
// closes, long before the write timeout. (A close the relay has begun
// writing is bounded by the websocket library itself: 5 s, then 5 s for
// the answer.)
func TestRemoteCutsAControllerThatNeverReadsAgain(t *testing.T) {
	const grace = 200 * time.Millisecond
	rt := newRemoteTestWith(t, func(rr *remoteRelay) { rr.queueLimit, rr.cutGrace = 256<<10, grace })
	key, id := testRemoteKey("never reads")
	d := rt.device()
	d.announce(key)
	before := relayTrackedNow()
	if _, _, err := rt.dialController(id, stoppedReaderDial()); err != nil {
		t.Fatal(err)
	}
	d.expect("open")
	var socket *websocket.Conn // the relay's side of it
	for socket == nil {
		for conn := range relayTrackedNow() {
			if !before[conn] {
				socket = conn
			}
		}
		time.Sleep(time.Millisecond)
	}
	payload := make([]byte, 128<<10)
	for range 200 { // more than the kernels' buffers take before the queue fills
		d.data(1, payload)
	}
	if closed := d.expect("closed"); closed.Conn != 1 || closed.Reason != remoteFellBehind {
		t.Fatalf("closed %+v", closed)
	}
	// The relay's writer may already have finished its last frame and begun
	// the close handshake, which CloseNow cannot interrupt: nhooyr.io/websocket
	// v1.8.17 gives it 5 s to write the close frame and 5 s for the answer.
	// Without the cut, the writer instead waits out the write timeout.
	const closeHandshake = 10 * time.Second
	limit := testtime.Slack(grace + closeHandshake + time.Second)
	if limit >= shareWriteTimeout() {
		t.Skip("the slack reaches the write timeout, which would close it anyway")
	}
	for deadline := time.Now().Add(limit); relayTrackedNow()[socket]; time.Sleep(5 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatal("the relay still holds the socket of a controller that fell behind and reads nothing")
		}
	}
	d.announce() // the device goes on
}

// TestRemoteConnectionsCountAgainstTheConnectionLimits and never become
// rooms.
func TestRemoteConnectionsCountAgainstTheConnectionLimits(t *testing.T) {
	saved := relayTrustedProxies
	relayTrustedProxies = []netip.Prefix{netip.MustParsePrefix("127.0.0.1/32")}
	t.Cleanup(func() { relayTrustedProxies = saved })
	rt := newRemoteTest(t)
	counted := func(addr string) int {
		roomsMu.Lock()
		defer roomsMu.Unlock()
		return relayAddressCounts[netip.MustParseAddr(addr)]
	}
	from := func(addr string) *websocket.DialOptions {
		return &websocket.DialOptions{HTTPHeader: http.Header{"X-Forwarded-For": {addr}}}
	}
	client := "198.51.100.61"
	roomsMu.Lock()
	roomsBefore := len(rooms)
	roomsMu.Unlock()
	key, id := testRemoteKey("counted")
	d := dialRemoteDevice(t, rt.wsURL(remotePath), from(client))
	d.announce(key)
	ctrl, _, err := rt.dialController(id, from(client))
	if err != nil {
		t.Fatal(err)
	}
	d.expect("open")
	roomsMu.Lock()
	roomsDuring := len(rooms)
	roomsMu.Unlock()
	if got := counted(client); got != 2 || roomsDuring != roomsBefore {
		t.Fatalf("a device and a controller counted %d connections and %d→%d rooms", got, roomsBefore, roomsDuring)
	}
	ctrl.Close(websocket.StatusNormalClosure, "")
	d.conn.Close(websocket.StatusNormalClosure, "")
	for deadline := time.Now().Add(testtime.Slack(5 * time.Second)); counted(client) != 0; time.Sleep(5 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatalf("the connections were not released: %d", counted(client))
		}
	}

	// An address at its limit is refused on both paths, before any upgrade.
	full := "198.51.100.62"
	for i := 0; i < relayAddressConnectionLimit; i++ {
		ip := netip.MustParseAddr(full)
		if !reserveRelayConnection(ip) {
			t.Fatalf("could not reserve slot %d", i+1)
		}
		t.Cleanup(func() { releaseRelayConnection(ip) })
	}
	d = rt.device()
	d.announce(key)
	ctx, cancel := remoteTestContext()
	defer cancel()
	if _, resp, err := websocket.Dial(ctx, rt.wsURL(remotePath), from(full)); err == nil || resp == nil || resp.StatusCode != http.StatusTooManyRequests {
		t.Fatalf("a device past the address limit: %v, %v", resp, err)
	}
	if _, resp, err := rt.dialController(id, from(full)); err == nil || resp == nil || resp.StatusCode != http.StatusTooManyRequests {
		t.Fatalf("a controller past the address limit: %v, %v", resp, err)
	}
}

// TestRemoteRefusesDevicesFromWebPagesAndOtherInstances: no web page
// answers for controllers, and no instance forwards a device.
func TestRemoteRefusesDevicesFromWebPagesAndOtherInstances(t *testing.T) {
	rt := newRemoteTest(t)
	ctx, cancel := remoteTestContext()
	defer cancel()
	_, resp, err := websocket.Dial(ctx, rt.wsURL(remotePath), &websocket.DialOptions{
		HTTPHeader: http.Header{"Origin": {"https://example.com"}},
	})
	if err == nil || resp == nil || resp.StatusCode != http.StatusForbidden {
		t.Fatalf("a device from a web page: %v, %v", resp, err)
	}
	r := httptest.NewRequest(http.MethodGet, remotePath, nil)
	r.Header.Set("Upgrade", "websocket")
	r = r.WithContext(context.WithValue(r.Context(), relayPeerConnKey{}, true))
	w := httptest.NewRecorder()
	rt.srv.Config.Handler.ServeHTTP(w, r)
	if w.Code != http.StatusNotFound {
		t.Fatalf("a device forwarded by another instance: %d, want 404", w.Code)
	}
}

// TestRemoteChannelCanBeTurnedOff: with --no-remote both paths answer 404,
// none of them a room, and /health says so.
func TestRemoteChannelCanBeTurnedOff(t *testing.T) {
	health := func(srv *httptest.Server) map[string]json.RawMessage {
		t.Helper()
		resp, err := http.Get(srv.URL + "/health")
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
	on := newRemoteTest(t)
	if got := string(health(on.srv)["remote"]); got != "true" {
		t.Fatalf("/health with the channel: remote %s", got)
	}

	off := httptest.NewServer(relayServer("v1.2.3", relayPage, nil, nil))
	t.Cleanup(off.Close)
	if got := string(health(off)["remote"]); got != "false" {
		t.Fatalf("/health without the channel: remote %s", got)
	}
	_, id := testRemoteKey("off")
	ws := "ws" + strings.TrimPrefix(off.URL, "http")
	for _, path := range []string{remotePath, remotePath + "/" + id, remotePath + "/" + id + "?role=consumer", remotePath + "?role=provider"} {
		refusedAt(t, ws+path, http.StatusNotFound)
	}
	resp, err := http.Get(off.URL + remotePath)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusNotFound {
		t.Fatalf("GET %s: %d", remotePath, resp.StatusCode)
	}

	if got, err := relayArgs([]string{"--no-remote", "--port=8430"}); err != nil || strings.Join(got, " ") != "--no-remote --port 8430" {
		t.Fatalf("relayArgs = %q, %v", got, err)
	}
	if _, err := relayArgs([]string{"--no-remote=true"}); err == nil {
		t.Fatal("relayArgs took --no-remote with a value")
	}
}

// remoteInstance is one relay instance with its /_remote channel among
// several.
type remoteInstance struct {
	*testInstance
	rt *remoteTest
}

func newRemoteInstance(t *testing.T) *remoteInstance {
	t.Helper()
	rr := newRemoteRelay()
	handler := relayServer("v1.2.3", relayPage, nil, rr)
	in := newTestInstance(t, testPeerSecret, handler)
	in.relayCluster.local = relayProcess{remote: rr}
	rr.cluster = in.relayCluster
	srv := httptest.NewServer(handler)
	t.Cleanup(srv.Close)
	return &remoteInstance{testInstance: in, rt: &remoteTest{t: t, rr: rr, srv: srv}}
}

// remoteKeyHomedAt is a key hash, and its id, whose home is want.
func remoteKeyHomedAt(t *testing.T, seed, want string, members []string) (string, string) {
	t.Helper()
	for i := range 10000 {
		key, id := testRemoteKey(fmt.Sprintf("%s%d", seed, i))
		if relayHome("remote:"+id, members) == want {
			return key, id
		}
	}
	t.Fatalf("no remote id homed at %s", want)
	return "", ""
}

// TestRemoteControllersReachDevicesOnOtherInstances: a device's connection
// stays on its instance; a controller arriving anywhere reaches it, through
// the id's home when that is another instance.
func TestRemoteControllersReachDevicesOnOtherInstances(t *testing.T) {
	a, b, c := newRemoteInstance(t), newRemoteInstance(t), newRemoteInstance(t)
	listAll(a.testInstance, b.testInstance, c.testInstance)
	members := membersOf(a.testInstance)
	if len(members) != 3 {
		t.Fatalf("members %v", members)
	}
	// One id whose home is the device's own instance, one whose home is
	// another.
	near, nearID := remoteKeyHomedAt(t, "near", a.addr, members)
	far, farID := remoteKeyHomedAt(t, "far", b.addr, members)
	d := a.rt.device()
	d.announce(near, far)
	if !a.registerAll() {
		t.Fatal("registering the ids failed")
	}
	if at := b.remoteHolder(farID); at != a.addr {
		t.Fatalf("the id's home says it is announced at %q, want %s", at, a.addr)
	}
	if at := b.linkHolder(farID); at != "" {
		t.Fatalf("a remote id took a link's place at its home: %q", at)
	}

	pass := func(ctrl *websocket.Conn, conn uint32) {
		t.Helper()
		sendRemote(t, ctrl, []byte{0xff, byte(conn), 0x00})
		d.expectData(conn, []byte{0xff, byte(conn), 0x00})
		d.data(conn, []byte{0xfe, byte(conn)})
		if got := readRemote(t, ctrl); !bytes.Equal(got, []byte{0xfe, byte(conn)}) {
			t.Fatalf("controller %d got %v", conn, got)
		}
	}
	// Home a: the instance it reached forwards it to the home, which holds
	// the device.
	nearCtrl := b.rt.controller(nearID)
	if open := d.expect("open"); open.ID != nearID {
		t.Fatalf("open %+v", open)
	}
	pass(nearCtrl, 1)
	// Home b, held at a: a controller reaching the home goes on to a.
	farCtrl := b.rt.controller(farID)
	if open := d.expect("open"); open.ID != farID {
		t.Fatalf("open %+v", open)
	}
	pass(farCtrl, 2)
	// From a third instance: to the home, then to the holder. It replaces
	// the controller joined by the same id, though that one came another way.
	again := c.rt.controller(farID)
	if got := closedWith(t, farCtrl); got.Reason != remoteReplaced {
		t.Fatalf("the controller replaced across instances: %v", got)
	}
	d.expect("closed")
	if open := d.expect("open"); open.ID != farID || open.Conn != 3 {
		t.Fatalf("open %+v", open)
	}
	pass(again, 3)
	_, nowhere := testRemoteKey("announced nowhere")
	c.rt.refused(nowhere, http.StatusNotFound)

	// The device leaves: its controllers close, its ids leave their homes,
	// and a controller is refused wherever it arrives.
	d.conn.Close(websocket.StatusNormalClosure, "")
	for _, ctrl := range []*websocket.Conn{nearCtrl, again} {
		if got := closedWith(t, ctrl); got.Code != websocket.StatusGoingAway {
			t.Fatalf("a controller of a device that left: %v", got)
		}
	}
	a.rt.waitGone(farID)
	if !a.registerAll() {
		t.Fatal("withdrawing the ids failed")
	}
	if at := b.remoteHolder(farID); at != "" {
		t.Fatalf("the home still says %s is announced at %q", farID, at)
	}
	c.rt.refused(farID, http.StatusNotFound)
	b.rt.refused(nearID, http.StatusNotFound)
}

// TestRelayHomeKeepsRemoteIDsApartFromLinks: a holder registers its remote
// ids in a set of their own, and the home forgets them with the holder.
func TestRelayHomeKeepsRemoteIDsApartFromLinks(t *testing.T) {
	home, holder := newTestInstance(t, testPeerSecret, nil), newTestInstance(t, testPeerSecret, nil)
	listAll(home, holder)
	members := sorted(home.addr, holder.addr)
	_, id := remoteKeyHomedAt(t, "apart", home.addr, members)
	holder.local.mu.Lock()
	holder.local.remoteIDs = []string{id}
	holder.local.mu.Unlock()
	if !holder.registerAll() {
		t.Fatal("registering failed")
	}
	if at := home.remoteHolder(id); at != holder.addr {
		t.Fatalf("the home says %s is announced at %q, want %s", id, at, holder.addr)
	}
	if home.linkHolder(id) != "" || holder.remoteHome(id) != home.addr || home.remoteHome(id) != "" {
		t.Fatal("a remote id is homed or held as a link")
	}
	home.mu.Lock()
	home.purgeLocked(holder.addr)
	home.mu.Unlock()
	if at := home.remoteHolder(id); at != "" {
		t.Fatalf("the home kept a purged holder's id: %q", at)
	}
}
