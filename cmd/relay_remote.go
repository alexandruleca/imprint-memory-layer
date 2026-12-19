package cmd

// Remote control (ADR 0511). A device keeps one WebSocket to /_remote and
// announces on it a hash of each of its controllers' keys. A controller, a
// browser page, opens /_remote/<id>, and the relay joins it to the
// connection that announced the hash its id comes from. What passes between
// them is sealed end to end: the relay passes each frame on unchanged and
// never reads it. It keeps only in-memory maps.
//
// On the device's connection, text frames are JSON control and binary
// frames carry data:
//
//	device → relay  {"op":"announce","keys":["<key hash>",…]}
//	                {"op":"withdraw","keys":[…]}
//	                {"op":"close","conn":N}
//	relay → device  {"op":"announced","ids":["<id>",…]}
//	                {"op":"withdrawn","ids":[…]}
//	                {"op":"open","conn":N,"id":"<id>"}
//	                {"op":"closed","conn":N,"reason":"…"}
//	both ways       binary: N as 4 bytes big-endian, then the payload
//
// A key hash is 32 bytes in base64url without padding. The device computes
// it from the controller's public key (SHA-256 of "imprint-remote-key-v1",
// a zero byte and the raw key), so the relay never sees a key. A controller
// of the device's, or a browser that has just scanned its pairing QR, has
// one. The relay derives the id from the hash as a Public link's id comes
// from its proof (shareLinkID), with a label of its own: only a device that
// knows the hash can answer for the id, and the id is never the hash.
//
// The relay answers announce and withdraw with the ids in the order of the
// keys. Withdrawing a key stops new controllers reaching the device by it;
// one already joined goes on until the device closes it. The relay numbers
// the controllers it joins to a connection from 1 and tells the device with
// open, and with closed when one leaves, giving why: left, replaced, fell
// behind (it took the device's frames too slowly), device behind (it sent
// faster than the device took) or broke a limit. A close the device asked
// for gets no closed. A malformed message, a bad key hash, more than 64 key
// hashes, an unknown op or a frame for a number the relay never sent ends
// the connection with 1008; a frame for a controller that already left is
// dropped.
//
// A controller sends and receives binary frames, each one payload, passed
// on unchanged. The relay refuses its upgrade with 404 when no device here,
// or anywhere among several instances, announces its id, and with 503 when
// the device already has 16 controllers. A newer controller on the same id
// replaces the older, which is closed with reason "replaced". A text frame
// closes it with 1008.
//
// Limits: a payload is at most 1 MiB (a larger frame closes its sender with
// 1009). Each connection has a token bucket of frames: a controller's holds
// 100 and refills 50 a second, a device's 400 and 200, as it carries all its
// controllers; a frame that finds it empty closes the sender with 1008.
// Each direction of each join may hold 4 MiB waiting at the relay, and all
// of them on one instance 128 MiB: past that the join ends with 1013, never
// the device's other joins. Every connection counts against the relay's
// connection limits (ADR 0383), as /_share's do.
//
// Among several instances (ADR 0415) an id has a home, chosen as a link's
// is. The device's connection stays on the instance it reached, which
// registers each id it announces with the id's home; a controller is
// forwarded to the home, and from there to the instance that holds the id.

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net/http"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"nhooyr.io/websocket"
)

const (
	remotePath = "/_remote"

	// A frame's payload, either way; a device's binary frame adds its
	// 4-byte connection number.
	remotePayloadLimit = 1 << 20
	// Key hashes one device connection announces.
	remoteKeysPerDevice = 64
	// Controllers joined to one device connection at once.
	remoteControllersPerDevice = 16
	// What one direction of one join may hold waiting at the relay, and
	// what every join of an instance holds together.
	remoteQueueDefault    = 4 << 20
	remoteQueueAllDefault = 128 << 20
	remoteFrameOverhead   = 64 // charged per frame besides its bytes
	// How long a connection whose queue was dropped has to take the frame
	// being written to it and the close after it (cutAfterGrace).
	remoteCutGrace = 5 * time.Second
	// Each connection's token bucket of frames: it holds the burst and
	// refills the rate a second.
	remoteControllerBurst = 100
	remoteControllerRate  = 50
	remoteDeviceBurst     = 400
	remoteDeviceRate      = 200

	remoteKeyHashSize = 32
	remoteKeyHashText = 43 // base64url without padding of 32 bytes

	// Why a controller's join ended, as the device hears it in closed.
	remoteLeft         = "left"
	remoteReplaced     = "replaced"
	remoteFellBehind   = "fell behind"
	remoteDeviceBehind = "device behind"
	remoteBrokeLimit   = "broke a limit"
)

var remoteIDLabel = []byte("imprint-remote-v1\x00")

// remoteID is the id a controller connects by: the first 15 bytes of
// SHA-256 of the label, a zero byte and the key hash, in base32 lower case
// without padding.
func remoteID(keyHash []byte) string {
	sum := sha256.Sum256(append(append([]byte{}, remoteIDLabel...), keyHash...))
	return strings.ToLower(shareIDEncoding.EncodeToString(sum[:15]))
}

// remoteIDs computes the ids of key hashes: each exactly 32 bytes in
// base64url without padding, so each hash has one spelling.
func remoteIDs(keys []string) ([]string, string) {
	if len(keys) > remoteKeysPerDevice {
		return nil, fmt.Sprintf("a device announces at most %d key hashes", remoteKeysPerDevice)
	}
	ids := make([]string, 0, len(keys))
	for _, text := range keys {
		hash, err := shareProofEncoding.DecodeString(text)
		if len(text) != remoteKeyHashText || err != nil || len(hash) != remoteKeyHashSize {
			return nil, "a key hash is 32 bytes in base64url without padding"
		}
		ids = append(ids, remoteID(hash))
	}
	return ids, ""
}

// remoteRelay is the /_remote channel of one relay instance.
type remoteRelay struct {
	// The instances this relay acts as one with, or nil (ADR 0415).
	cluster *relayCluster
	// What one direction of one join may hold, and every join together.
	// Tests lower them.
	queueLimit, queueAll int64
	queued               atomic.Int64
	// remoteCutGrace; tests lower it.
	cutGrace time.Duration

	mu sync.Mutex
	// id → the device connections that announced it, the latest last: a
	// device that reconnects is reached on its new connection at once.
	announced map[string][]*remoteDevice
	// id → the controller joined by it here.
	joined map[string]*remoteController
}

type remoteDevice struct {
	conn *websocket.Conn
	cl   *relayClient
	out  *remoteQueue // what waits to be written to the device
	// Under remoteRelay.mu.
	ids         map[string]struct{}
	controllers map[uint32]*remoteController
	joining     int    // controllers between their reservation and joining
	issued      uint32 // the last connection number given on it
	gone        bool
}

type remoteController struct {
	id     string
	device *remoteDevice
	conn   *websocket.Conn
	cl     *relayClient
	out    *remoteQueue // the device's frames waiting for the controller
	num    uint32       // set when it joins, under remoteRelay.mu
	// Under device.out.mu: its frames waiting in the device's queue, and
	// whether its join ended, after which nothing more of it is queued.
	toDevice int64
	ended    bool
}

// remoteQueue holds what waits to be written to one connection. Its reader
// never waits for the writer: what does not fit ends a join instead.
type remoteQueue struct {
	pool  *atomic.Int64
	ready chan struct{}
	cut   chan struct{} // closed once the queue is dropped (cutAfterGrace)

	mu      sync.Mutex
	items   []remoteItem
	held    int64 // bytes of the items no controller sent (from nil)
	code    websocket.StatusCode
	reason  string // set with code: the queue closes once empty
	dropped bool
}

type remoteItem struct {
	kind websocket.MessageType
	data []byte
	cost int64
	// The controller whose frame this is, in a device's queue: charged to
	// it rather than to the queue.
	from *remoteController
}

func newRemoteRelay() *remoteRelay {
	return &remoteRelay{
		queueLimit: remoteQueueDefault,
		queueAll:   remoteQueueAllDefault,
		cutGrace:   remoteCutGrace,
		announced:  make(map[string][]*remoteDevice),
		joined:     make(map[string]*remoteController),
	}
}

func (rr *remoteRelay) newQueue() *remoteQueue {
	return &remoteQueue{pool: &rr.queued, ready: make(chan struct{}, 1), cut: make(chan struct{})}
}

// cutAfterGrace closes conn's socket rr.cutGrace after q is dropped, as when
// a join ends because it fell behind, unless done closes first. The frame
// being written to it and the close frame after that get this long: a
// reader that takes neither is cut off then, not after the write timeout.
func (rr *remoteRelay) cutAfterGrace(q *remoteQueue, conn *websocket.Conn, done <-chan struct{}) {
	select {
	case <-q.cut:
	case <-done:
		return
	}
	grace := time.NewTimer(rr.cutGrace)
	defer grace.Stop()
	select {
	case <-grace.C:
		conn.CloseNow()
	case <-done:
	}
}

// remoteHandler serves /_remote and /_remote/<id> on the relay's own names.
// Without the channel (--no-remote), or for anything but a WebSocket, they
// are pages that do not exist, as any other path off the root.
func remoteHandler(rr *remoteRelay, page []byte) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if rr == nil || !strings.EqualFold(r.Header.Get("Upgrade"), "websocket") {
			serveRelayPage(w, r, page)
			return
		}
		if r.URL.Path == remotePath {
			if relayFromPeer(r) {
				// A device stays on the instance it reached: no instance
				// forwards one.
				http.NotFound(w, r)
				return
			}
			rr.serveDevice(w, r)
			return
		}
		id := strings.TrimPrefix(r.URL.Path, remotePath+"/")
		if !shareIDPattern.MatchString(id) {
			http.NotFound(w, r)
			return
		}
		rr.controller(w, r, id)
	}
}

// ── The device's side ──

func (rr *remoteRelay) serveDevice(w http.ResponseWriter, r *http.Request) {
	// Browsers send Origin with every WebSocket and devices send none: no
	// web page answers for a device's controllers, as none shares (/_share).
	if r.Header.Get("Origin") != "" {
		http.Error(w, "a remote-control device is a device, not a web page", http.StatusForbidden)
		return
	}
	ip := relayClientAddress(r)
	if !reserveRelayConnection(ip) {
		http.Error(w, "relay connection limit reached", http.StatusTooManyRequests)
		return
	}
	defer releaseRelayConnection(ip)
	conn, err := websocket.Accept(w, r, &websocket.AcceptOptions{InsecureSkipVerify: true})
	if err != nil {
		return
	}
	// remoteRead stops a frame one byte past its limit, before the
	// library's own limit would close the connection without saying why.
	conn.SetReadLimit(4 + remotePayloadLimit + 1)
	cl := relayTrack(conn, nil)
	defer relayUntrack(cl)
	d := &remoteDevice{conn: conn, cl: cl, out: rr.newQueue(),
		ids: make(map[string]struct{}), controllers: make(map[uint32]*remoteController)}
	served := make(chan struct{})
	defer close(served)
	go rr.cutAfterGrace(d.out, conn, served)
	alive, stop := context.WithCancel(context.Background())
	go cl.keepAlive(alive)
	written := make(chan struct{})
	go func() {
		defer close(written)
		rr.writeDevice(alive, d)
	}()
	code, reason := rr.readDevice(d)
	rr.dropDevice(d)
	stop()
	<-written
	d.out.close(websocket.StatusNormalClosure, "", true) // lets go of what it still held
	if code != 0 {
		conn.Close(code, reason)
		return
	}
	conn.CloseNow()
}

// readDevice reads the device's frames until it leaves, or until a frame
// breaks the protocol or a limit: then it returns how to close it.
func (rr *remoteRelay) readDevice(d *remoteDevice) (websocket.StatusCode, string) {
	bucket := remoteBucket{burst: remoteDeviceBurst, refill: time.Second / remoteDeviceRate}
	for {
		kind, data, tooBig, err := remoteRead(d.conn, 4+remotePayloadLimit)
		if err != nil {
			return 0, ""
		}
		d.cl.hear()
		if tooBig {
			return websocket.StatusMessageTooBig, "a frame carries at most 1 MiB"
		}
		if !bucket.take(time.Now()) {
			return websocket.StatusPolicyViolation, fmt.Sprintf("a device sends at most %d frames at once, and %d a second",
				remoteDeviceBurst, remoteDeviceRate)
		}
		var problem string
		if kind == websocket.MessageBinary {
			problem = rr.fromDevice(d, data)
		} else {
			problem = rr.command(d, data)
		}
		if problem != "" {
			return websocket.StatusPolicyViolation, problem
		}
	}
}

type remoteCommand struct {
	Op   string   `json:"op"`
	Keys []string `json:"keys"`
	Conn *uint32  `json:"conn"`
}

func (rr *remoteRelay) command(d *remoteDevice, data []byte) string {
	var c remoteCommand
	if err := json.Unmarshal(data, &c); err != nil {
		return "a text frame is one JSON message"
	}
	switch c.Op {
	case "announce", "withdraw":
		ids, problem := remoteIDs(c.Keys)
		if problem != "" {
			return problem
		}
		if c.Op == "withdraw" {
			rr.withdraw(d, ids)
			rr.tell(d, map[string]any{"op": "withdrawn", "ids": ids})
		} else {
			if !rr.announce(d, ids) {
				return fmt.Sprintf("a device announces at most %d key hashes", remoteKeysPerDevice)
			}
			rr.tell(d, map[string]any{"op": "announced", "ids": ids})
		}
		// Among several instances, the ids' homes learn where they are.
		rr.clusterChanged()
		return ""
	case "close":
		if c.Conn == nil {
			return "close names its connection in conn"
		}
		ctrl, opened := rr.controllerOf(d, *c.Conn)
		if !opened {
			return "close for a connection the relay did not open"
		}
		if ctrl != nil {
			// What the device sent before it is written out first.
			rr.end(ctrl, websocket.StatusNormalClosure, "closed by the device", "", true)
		}
		return ""
	}
	return "unknown op"
}

// fromDevice queues a device's frame for the controller it names.
func (rr *remoteRelay) fromDevice(d *remoteDevice, data []byte) string {
	if len(data) < 4 {
		return "a binary frame starts with its 4-byte connection number"
	}
	ctrl, opened := rr.controllerOf(d, binary.BigEndian.Uint32(data))
	if !opened {
		return "data for a connection the relay did not open"
	}
	if ctrl == nil {
		return "" // it left: what was on its way to it is dropped
	}
	// What the frame's buffer holds, not only its length.
	item := remoteItem{kind: websocket.MessageBinary, data: data[4:], cost: int64(cap(data)) + remoteFrameOverhead}
	if !ctrl.out.add(item, rr.queueLimit, rr.queueAll) {
		rr.end(ctrl, websocket.StatusTryAgainLater, "fell behind; reconnect", remoteFellBehind, false)
	}
	return ""
}

func (rr *remoteRelay) announce(d *remoteDevice, ids []string) bool {
	rr.mu.Lock()
	defer rr.mu.Unlock()
	fresh := make(map[string]struct{})
	for _, id := range ids {
		if _, held := d.ids[id]; !held {
			fresh[id] = struct{}{}
		}
	}
	if len(d.ids)+len(fresh) > remoteKeysPerDevice {
		return false
	}
	for _, id := range ids {
		d.ids[id] = struct{}{}
		// Announced again, it is this device's latest connection for id.
		rr.announced[id] = append(remoteWithout(rr.announced[id], d), d)
	}
	return true
}

// withdraw stops new controllers reaching d by ids; those joined go on.
func (rr *remoteRelay) withdraw(d *remoteDevice, ids []string) {
	rr.mu.Lock()
	defer rr.mu.Unlock()
	for _, id := range ids {
		rr.unannounceLocked(d, id)
	}
}

func (rr *remoteRelay) unannounceLocked(d *remoteDevice, id string) {
	delete(d.ids, id)
	if devices := remoteWithout(rr.announced[id], d); len(devices) > 0 {
		rr.announced[id] = devices
	} else {
		delete(rr.announced, id)
	}
}

func remoteWithout(devices []*remoteDevice, d *remoteDevice) []*remoteDevice {
	out := devices[:0:0]
	for _, other := range devices {
		if other != d {
			out = append(out, other)
		}
	}
	return out
}

// dropDevice forgets a connection that left: its ids vanish and its
// controllers are closed.
func (rr *remoteRelay) dropDevice(d *remoteDevice) {
	rr.mu.Lock()
	d.gone = true
	had := len(d.ids) > 0
	for id := range d.ids {
		rr.unannounceLocked(d, id)
	}
	controllers := make([]*remoteController, 0, len(d.controllers))
	for _, ctrl := range d.controllers {
		controllers = append(controllers, ctrl)
	}
	rr.mu.Unlock()
	// A drain closes the device with 1012: its controllers then come back
	// as soon as it does.
	code, reason := websocket.StatusGoingAway, "the device left"
	if relayDraining.Load() {
		code, reason = websocket.StatusServiceRestart, relayRestartReason
	}
	for _, ctrl := range controllers {
		rr.end(ctrl, code, reason, "", false)
	}
	if had {
		rr.clusterChanged()
	}
}

// controllerOf finds controller num on d: opened is false for a number the
// relay never gave on this connection, and ctrl nil for one that left.
func (rr *remoteRelay) controllerOf(d *remoteDevice, num uint32) (ctrl *remoteController, opened bool) {
	rr.mu.Lock()
	defer rr.mu.Unlock()
	if num == 0 || num > d.issued {
		return nil, false
	}
	return d.controllers[num], true
}

// tell queues a message of the relay's own for the device. A device that
// leaves 4 MiB of them unread is closed.
func (rr *remoteRelay) tell(d *remoteDevice, message map[string]any) {
	d.out.mu.Lock()
	rr.tellLocked(d, message)
	d.out.mu.Unlock()
	d.out.signal()
}

// tellLocked runs under d.out.mu.
func (rr *remoteRelay) tellLocked(d *remoteDevice, message map[string]any) {
	data, err := json.Marshal(message)
	if err != nil {
		return
	}
	item := remoteItem{kind: websocket.MessageText, data: data, cost: int64(len(data)) + remoteFrameOverhead}
	if !d.out.addLocked(item, rr.queueLimit, rr.queueAll) {
		d.out.closeLocked(websocket.StatusTryAgainLater, "fell behind; reconnect", true)
	}
}

// writeDevice writes the device's queue out at its pace until it leaves.
func (rr *remoteRelay) writeDevice(ctx context.Context, d *remoteDevice) {
	for {
		item, ok, code, reason := d.out.take()
		if ok {
			if !remoteWrite(ctx, d.cl, item.kind, item.data) {
				d.conn.CloseNow()
				return
			}
			continue
		}
		if code != 0 {
			d.conn.Close(code, reason)
			return
		}
		select {
		case <-ctx.Done():
			return
		case <-d.out.ready:
		}
	}
}

func (rr *remoteRelay) clusterChanged() {
	if rr.cluster != nil {
		rr.cluster.changed()
	}
}

// announces says whether a device connected here announced id.
func (rr *remoteRelay) announces(id string) bool {
	rr.mu.Lock()
	defer rr.mu.Unlock()
	return len(rr.announced[id]) > 0
}

// announcedIDs is every id a device connected here announced.
func (rr *remoteRelay) announcedIDs() []string {
	rr.mu.Lock()
	defer rr.mu.Unlock()
	ids := make([]string, 0, len(rr.announced))
	for id := range rr.announced {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	return ids
}

// ── The controller's side ──

// controller takes a controller's upgrade: it counts against the
// connection limits wherever it arrives, and among several instances goes
// to where its id is served.
func (rr *remoteRelay) controller(w http.ResponseWriter, r *http.Request, id string) {
	ip := relayClientAddress(r)
	if !reserveRelayConnection(ip) {
		http.Error(w, "relay connection limit reached", http.StatusTooManyRequests)
		return
	}
	defer releaseRelayConnection(ip)
	if c := rr.cluster; c != nil && rr.routeElsewhere(w, r, c, id) {
		return
	}
	rr.serveController(w, r, id)
}

// routeElsewhere sends a controller to where its id is served among
// several instances (ADR 0415), and says whether it did: to the id's home,
// which serves it when a device announced the id there and otherwise
// forwards it to an instance where one did. When an instance cannot be
// reached, it is left out and the next in line is tried; anything else is
// served here, which refuses an id no device here announced.
func (rr *remoteRelay) routeElsewhere(w http.ResponseWriter, r *http.Request, c *relayCluster, id string) bool {
	route := relayRouteOf(r)
	if route == relayRouteHolder {
		return false
	}
	again := func(w http.ResponseWriter, r *http.Request, unreachable bool) {
		if unreachable && rr.routeElsewhere(w, r, c, id) {
			return
		}
		rr.serveController(w, r, id)
	}
	client := relayClientAddress(r)
	if route == "" {
		if home := c.remoteHome(id); home != "" {
			c.forward(w, r, &relayForwarding{addr: home, route: relayRouteHome, client: client, fallback: again})
			return true
		}
	}
	if rr.announces(id) {
		return false
	}
	holder := c.remoteHolder(id)
	if holder == "" {
		return false
	}
	c.forward(w, r, &relayForwarding{addr: holder, route: relayRouteHolder, client: client, fallback: again})
	return true
}

// serveController joins a controller to the device here that announced id.
func (rr *remoteRelay) serveController(w http.ResponseWriter, r *http.Request, id string) {
	d, status := rr.reserve(id)
	switch status {
	case http.StatusNotFound:
		http.Error(w, "no device answers for this id", status)
		return
	case http.StatusServiceUnavailable:
		http.Error(w, "this device has as many controllers as it takes", status)
		return
	}
	// The controller's page lives on another origin, and the connection
	// carries no cookie or other ambient credential: any origin may open
	// it, as any may open a sync room.
	conn, err := websocket.Accept(w, r, &websocket.AcceptOptions{
		InsecureSkipVerify: true, CompressionMode: websocket.CompressionDisabled,
	})
	if err != nil {
		rr.unreserve(d)
		return
	}
	conn.SetReadLimit(remotePayloadLimit + 1) // remoteRead stops first
	cl := relayTrack(conn, relayPathOf(r))
	defer relayUntrack(cl)
	ctrl := &remoteController{id: id, device: d, conn: conn, cl: cl, out: rr.newQueue()}
	if code, reason := rr.join(ctrl); code != 0 {
		conn.Close(code, reason)
		return
	}
	served := make(chan struct{})
	defer close(served)
	go rr.cutAfterGrace(ctrl.out, conn, served)
	alive, lost := context.WithCancel(context.Background())
	defer lost()
	go cl.keepAlive(alive)
	go func() {
		if rr.readController(ctrl) {
			lost()
		}
	}()
	code, reason := rr.writeController(alive, ctrl)
	rr.end(ctrl, websocket.StatusNormalClosure, "", remoteLeft, false) // when it left by itself
	ctrl.out.close(websocket.StatusNormalClosure, "", true)            // lets go of what it still held
	if code != 0 {
		conn.Close(code, reason)
		return
	}
	conn.CloseNow()
}

// reserve takes a place among the controllers of the device that announced
// id last, before the upgrade, so one too many is refused with a status.
// A controller that will replace the one joined by its id takes the place
// that one leaves.
func (rr *remoteRelay) reserve(id string) (*remoteDevice, int) {
	rr.mu.Lock()
	defer rr.mu.Unlock()
	devices := rr.announced[id]
	if len(devices) == 0 {
		return nil, http.StatusNotFound
	}
	d := devices[len(devices)-1]
	replacing := rr.joined[id] != nil && rr.joined[id].device == d
	if (!replacing && len(d.controllers)+d.joining >= remoteControllersPerDevice) || d.issued == math.MaxUint32 {
		return nil, http.StatusServiceUnavailable
	}
	d.joining++
	return d, 0
}

func (rr *remoteRelay) unreserve(d *remoteDevice) {
	rr.mu.Lock()
	defer rr.mu.Unlock()
	d.joining--
}

// join numbers a connected controller and tells its device, after closing
// the controller joined by the same id before it.
func (rr *remoteRelay) join(ctrl *remoteController) (websocket.StatusCode, string) {
	rr.mu.Lock()
	defer rr.mu.Unlock()
	d := ctrl.device
	d.joining--
	if old := rr.joined[ctrl.id]; old != nil {
		rr.endLocked(old, websocket.StatusNormalClosure, remoteReplaced, remoteReplaced, false)
	}
	switch {
	case d.gone:
		return websocket.StatusGoingAway, "the device left"
	case len(d.controllers) >= remoteControllersPerDevice || d.issued == math.MaxUint32:
		return websocket.StatusTryAgainLater, "this device has as many controllers as it takes"
	}
	d.issued++
	ctrl.num = d.issued
	d.controllers[ctrl.num] = ctrl
	rr.joined[ctrl.id] = ctrl
	// Queued under rr.mu, so the device hears open before anything that
	// ends this join.
	rr.tell(d, map[string]any{"op": "open", "conn": ctrl.num, "id": ctrl.id})
	return 0, ""
}

// end ends a controller's join once: told is why its device hears it ended,
// or "" for no closed. flush lets the controller have what was queued for
// it before it is closed with code.
func (rr *remoteRelay) end(ctrl *remoteController, code websocket.StatusCode, reason, told string, flush bool) {
	rr.mu.Lock()
	defer rr.mu.Unlock()
	rr.endLocked(ctrl, code, reason, told, flush)
}

// endLocked runs under rr.mu.
func (rr *remoteRelay) endLocked(ctrl *remoteController, code websocket.StatusCode, reason, told string, flush bool) {
	d := ctrl.device
	if d.controllers[ctrl.num] == ctrl {
		delete(d.controllers, ctrl.num)
	}
	if rr.joined[ctrl.id] == ctrl {
		delete(rr.joined, ctrl.id)
	}
	d.out.mu.Lock()
	first := !ctrl.ended
	ctrl.ended = true
	if first && told != "" && !d.gone {
		rr.tellLocked(d, map[string]any{"op": "closed", "conn": ctrl.num, "reason": told})
	}
	d.out.mu.Unlock()
	d.out.signal()
	if first {
		ctrl.out.close(code, reason, !flush)
	}
}

// readController passes the controller's frames to its device until the
// connection ends (true) or the controller breaks a limit (false): then its
// join is ended and it reads no more, and the close handshake reads what is
// left. It never waits for the device: toDevice only queues.
func (rr *remoteRelay) readController(ctrl *remoteController) bool {
	bucket := remoteBucket{burst: remoteControllerBurst, refill: time.Second / remoteControllerRate}
	for {
		kind, data, tooBig, err := remoteRead(ctrl.conn, remotePayloadLimit)
		if err != nil {
			return true
		}
		ctrl.cl.hear()
		var code websocket.StatusCode
		var reason string
		switch {
		case tooBig:
			code, reason = websocket.StatusMessageTooBig, "a frame carries at most 1 MiB"
		case kind != websocket.MessageBinary:
			code, reason = websocket.StatusPolicyViolation, "a controller sends binary frames"
		case !bucket.take(time.Now()):
			code, reason = websocket.StatusPolicyViolation, fmt.Sprintf("a controller sends at most %d frames at once, and %d a second",
				remoteControllerBurst, remoteControllerRate)
		}
		if code != 0 {
			rr.end(ctrl, code, reason, remoteBrokeLimit, false)
			return false
		}
		if !rr.toDevice(ctrl, data) {
			rr.end(ctrl, websocket.StatusTryAgainLater, "the device fell behind; reconnect", remoteDeviceBehind, false)
			return false
		}
	}
}

// toDevice queues a controller's payload for its device, behind its
// connection number. It is false when the device has 4 MiB of this
// controller's frames waiting already, or the instance's pool is full.
func (rr *remoteRelay) toDevice(ctrl *remoteController, payload []byte) bool {
	frame := make([]byte, 4+len(payload))
	binary.BigEndian.PutUint32(frame, ctrl.num)
	copy(frame[4:], payload)
	d := ctrl.device
	d.out.mu.Lock()
	ok := true
	if !ctrl.ended {
		ok = d.out.addLocked(remoteItem{kind: websocket.MessageBinary, data: frame,
			cost: int64(len(frame)) + remoteFrameOverhead, from: ctrl}, rr.queueLimit, rr.queueAll)
	}
	d.out.mu.Unlock()
	d.out.signal()
	return ok
}

// writeController writes the controller's queue out at its pace until it
// leaves or is to be closed: then it returns how.
func (rr *remoteRelay) writeController(ctx context.Context, ctrl *remoteController) (websocket.StatusCode, string) {
	for {
		item, ok, code, reason := ctrl.out.take()
		if ok {
			if !remoteWrite(ctx, ctrl.cl, item.kind, item.data) {
				return 0, ""
			}
			continue
		}
		if code != 0 {
			return code, reason
		}
		select {
		case <-ctx.Done():
			return 0, ""
		case <-ctrl.out.ready:
		}
	}
}

// ── Queues, reads, writes and buckets ──

// add queues item within limit and the pool, and says whether it fitted.
func (q *remoteQueue) add(item remoteItem, limit, all int64) bool {
	q.mu.Lock()
	ok := q.addLocked(item, limit, all)
	q.mu.Unlock()
	q.signal()
	return ok
}

// addLocked runs under q.mu. A queue that is closing drops item.
func (q *remoteQueue) addLocked(item remoteItem, limit, all int64) bool {
	if q.code != 0 {
		return true
	}
	held := &q.held
	if item.from != nil {
		held = &item.from.toDevice
	}
	if *held+item.cost > limit {
		return false
	}
	if q.pool.Add(item.cost) > all {
		q.pool.Add(-item.cost)
		return false
	}
	*held += item.cost
	q.items = append(q.items, item)
	return true
}

// take is the next item to write, or, once the queue is empty, how the
// connection is to be closed.
func (q *remoteQueue) take() (item remoteItem, ok bool, code websocket.StatusCode, reason string) {
	q.mu.Lock()
	defer q.mu.Unlock()
	if len(q.items) == 0 {
		return remoteItem{}, false, q.code, q.reason
	}
	item = q.items[0]
	q.items[0] = remoteItem{}
	q.items = q.items[1:]
	q.releaseLocked(item)
	return item, true, 0, ""
}

func (q *remoteQueue) releaseLocked(item remoteItem) {
	if item.from != nil {
		item.from.toDevice -= item.cost
	} else {
		q.held -= item.cost
	}
	q.pool.Add(-item.cost)
}

// close has the queue close its connection with code once it is empty;
// drop empties it now.
func (q *remoteQueue) close(code websocket.StatusCode, reason string, drop bool) {
	q.mu.Lock()
	q.closeLocked(code, reason, drop)
	q.mu.Unlock()
	q.signal()
}

// closeLocked runs under q.mu. The first close decides the code; a later
// one may still drop what waits.
func (q *remoteQueue) closeLocked(code websocket.StatusCode, reason string, drop bool) {
	if drop {
		for _, item := range q.items {
			q.releaseLocked(item)
		}
		q.items = nil
		if !q.dropped {
			q.dropped = true
			close(q.cut)
		}
	}
	if q.code == 0 {
		q.code, q.reason = code, reason
	}
}

func (q *remoteQueue) signal() {
	select {
	case q.ready <- struct{}{}:
	default:
	}
}

// remoteRead reads one message of at most limit bytes. It stops one byte
// past the limit, and tooBig says the message was longer.
func remoteRead(conn *websocket.Conn, limit int) (kind websocket.MessageType, data []byte, tooBig bool, err error) {
	kind, r, err := conn.Reader(context.Background())
	if err != nil {
		return 0, nil, false, err
	}
	data, err = io.ReadAll(io.LimitReader(r, int64(limit)+1))
	if err != nil {
		return 0, nil, false, err
	}
	return kind, data, len(data) > limit, nil
}

// remoteWrite writes one message within the time a client has to take it.
// While it waits, the client's pong cannot be read in time, so its pings
// judge it by the write instead (relayClient.keepAlive).
func remoteWrite(ctx context.Context, cl *relayClient, kind websocket.MessageType, data []byte) bool {
	write, cancel := context.WithTimeout(ctx, shareWriteTimeout())
	defer cancel()
	done := cl.waiting()
	defer done()
	return cl.conn.Write(write, kind, data) == nil
}

// remoteBucket is a connection's token bucket of frames, kept as the time
// it is full again: a frame takes a token, refill of refilling, and one
// that would leave it more than a full bucket's refill short finds it
// empty. Its read loop's alone.
type remoteBucket struct {
	full   time.Time
	burst  int
	refill time.Duration
}

func (b *remoteBucket) take(now time.Time) bool {
	if b.full.Before(now) {
		b.full = now
	}
	b.full = b.full.Add(b.refill)
	return b.full.Sub(now) <= time.Duration(b.burst)*b.refill
}
