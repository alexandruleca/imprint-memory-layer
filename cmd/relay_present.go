package cmd

// Presentations (ADR 0418; the contract is docs/public-link-channels.md). A
// device presents a link it announced on its /_share connection, and the
// relay fans every sealed piece out to the link's visitors, who follow on a
// WebSocket at /.imprint/present on the link's own name. The relay reads
// none of it: it keeps, in memory, who presents each link and who follows.
//
//	device → relay   {"type":"present","link":"<id>"}
//	                 {"type":"frame","link":"<id>","key":bool,"more":bool,"data":"<sealed piece>"}
//	                 {"type":"stop","link":"<id>","reason":"stopped"|"presenter-gone"|"link-ended"}
//	relay → device   {"type":"snapshot","link":"<id>"}
//	                 {"type":"visitors","link":"<id>","count":N}
//	                 {"type":"ended","link":"<id>","reason":"link-ended"}
//	relay → visitor  {"type":"state","presenting":bool}
//	                 {"type":"frame","key":bool,"more":bool,"data":"<sealed piece>"}
//	                 {"type":"end","reason":"stopped"|"link-ended"|"presenter-gone"}
//
// present, frame and stop are taken only for a link the connection
// announced; otherwise, or for a piece over 1 MiB of text or not base64url,
// the connection ends. A stop's reason is "stopped" when it gives none. A
// present starts the link's Presentation, or a new stream of it: every
// visitor follows from the next key batch on, and the device is asked for
// one when a visitor waits a second later. A visitor who joins waits for the
// next key batch too, and the device is asked for one at most once a second.
//
// Each visitor has a bounded queue: one who falls a queue behind is closed
// with 1013 and reconnects to a fresh key batch, so it never stalls the
// device or the others. Every queue of the instance, visitors' and those
// held for links' homes, draws on one pool of presentPoolDefault bytes, a
// piece that many visitors wait for counted once: when it is full, the
// queue furthest behind is cut the same way. A link takes
// --presentation-visitors visitors (50 by default); one more is refused
// with HTTP 503. A Presentation ends when its
// device stops it, when the link ends (the device withdraws it, or the
// operator takes it down: its visitors are then closed) or when the device's
// connection is lost. The relay tells the device only of an end it did not
// ask for: a takedown, with ended.
//
// Among several instances (ADR 0415) the channel lives at the link's home:
// a visitor is forwarded there like every request on the link's names, and
// the instance a device reached carries its present, frame and stop to the
// home over a WebSocket on the peer port (/_present?link=<id>), which
// carries snapshot and visitors back. When the home changes, the device's
// instance moves the stream, and the old home closes its visitors with 1012
// so they reconnect to the new one.
//
// Visitors' presence (ADR 0425): each visitor sends its name, pointer and
// pings sealed on the same socket, and the relay passes them, with the
// number it gave the visitor's connection, to the connection that presents
// the link and to no other. The device merges them into its own pieces.
//
//	relay → visitor  {"type":"welcome","id":N}     first, on connecting
//	visitor → relay  {"type":"presence","data":"<sealed>"}
//	relay → device   {"type":"presence","link":"<id>","from":N,"data":"<sealed>"}
//	                 {"type":"gone","link":"<id>","from":N}
//
// N is random, from 1 to 2147483647, and no other visitor connection of the
// link here has it while this one lasts. A visitor's text frame is at most
// 1 KiB (1009 past it); a binary frame, anything but a presence, data that
// is not base64url text, or a frame that finds the visitor's token bucket
// (60, refilled 20 a second) empty closes the socket with 1008. Presence
// while nobody presents the link is dropped, and gone is sent for a
// visitor who leaves while it is presented, or whom a move of the link's
// home closes with 1012. Presence is lossy: what a presenter has not taken
// yet is bounded, and past that new presence is dropped, so a slow device
// never holds up visitors or the channel (presentOutbox). Among several
// instances both travel from the link's home to the device's instance like
// snapshot and visitors.

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log"
	"math"
	"math/rand/v2"
	"net/http"
	"net/netip"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"nhooyr.io/websocket"
)

const (
	presentPath     = "/.imprint/present"
	presentPeerPath = "/_present" // between instances, on the peer port only
	// The mark of a device's stream that an instance sends a link's home
	// itself. A forward drops every Imprint-Peer- header (rewrite), so a
	// client forwarded to the home never carries it.
	presentPeerHeader = "Imprint-Peer-Present"

	// A sealed piece of at most 512 KiB of deflated batch is under 700,000
	// characters of base64url; the relay takes up to 1 MiB of it.
	presentPieceLimit = 1 << 20
	// A frame message is its piece and at most this much JSON around it.
	presentMessageLimit = presentPieceLimit + 512

	presentVisitorsDefault = 50
	// Visitor connections on one instance, across links.
	presentVisitorsAll = 4096
	// Visitor connections from one address, across links, unless one link
	// takes more.
	presentVisitorsPerAddress = 64
	// Snapshot requests to a device for one link come at most this often.
	presentSnapshotEvery = time.Second
	// What one visitor may fall behind, and what the device's instance holds
	// for the link's home, before the visitor is cut or the stream starts
	// over from a key batch.
	presentQueueDefault    = 8 << 20
	presentUpstreamDefault = 16 << 20
	presentQueueOverhead   = 64 // charged per message besides its bytes
	// What every Presentation queue of an instance holds at most, apart
	// from the bundles' pool: thousands of presented links with one slow
	// visitor each would otherwise hold tens of GiB.
	presentPoolDefault = 128 << 20

	// A visitor's presence frame (ADR 0425): a sealed pointer, ping or
	// hello fits in it, and the viewer cuts a spot's path until it does.
	presentPresenceLimit = 1024
	// Each visitor's token bucket: it holds presentPresenceBurst frames
	// and refills presentPresenceRate a second, and a frame that finds it
	// empty closes the socket. A visitor sends about 14 a second at most
	// (pointers, where, pings, hellos); the burst takes the frames a
	// network stall of a second or two bunched up, which would otherwise
	// cut the Presentation the visitor follows on the same socket.
	presentPresenceBurst  = 60
	presentPresenceRate   = 20
	presentPresenceRefill = time.Second / presentPresenceRate // one token
	// What one presenter's presence may hold before newer presence is
	// dropped, and what every presenter's presence of an instance holds
	// together. About 60 of the largest messages, a burst of a full link's
	// pointers: past that the device's downlink is slow, and what waits for
	// it is already stale.
	presentPresenceQueueDefault = 64 << 10
	presentPresenceAllDefault   = 16 << 20
	// What a link's home sends the device's instance: snapshot, visitors
	// and ended, and visitors' presence and gone. The largest is a presence
	// frame with the link and the visitor's number added, about 1.1 KiB.
	presentHomeLimit = 4 << 10

	presentStopped       = "stopped"
	presentLinkEnded     = "link-ended"
	presentPresenterGone = "presenter-gone"
	// Between instances only: the channel moves to the link's new home.
	presentMoved = "moved"

	presentMovedReason    = "this presentation moved to another relay instance; reconnect"
	presentBehindReason   = "fell behind the presentation; reconnect for a fresh key batch"
	presentTakenDownClose = "This link was taken down by the relay's operator"
)

// presentChannel is one link's Presentation at the instance that serves its
// visitors. Under shareRelay.pmu.
type presentChannel struct {
	link     string
	source   presentSource // who presents now, or nil
	visitors map[*presentVisitor]struct{}
	slots    int // visitors connected or connecting
	// When a key batch was last asked for, or is due anyway (a present is
	// followed by one), and the request waiting for the second to pass.
	asked   time.Time
	due     *time.Timer
	dueTurn int // which request due is, so a stopped one that fires late does nothing
	// What the source is still to be told; one goroutine tells it at a time.
	tellCount, tellSnapshot, telling bool
}

// presentSource presents a channel: a device connected here, or the
// instance a device reached, for a channel whose home is here.
type presentSource interface {
	// tell sends the device a snapshot or visitors message; it may wait up
	// to a write's timeout and is never called under a lock.
	tell(message []byte)
	// pass queues a visitor's presence or gone message for the device, or
	// drops it, without waiting (presentOutbox). Called under
	// shareRelay.pmu.
	pass(message []byte, gone bool)
}

type presentVisitor struct {
	link  string
	addr  netip.Addr
	conn  *websocket.Conn
	ready chan struct{}
	pool  *presentPool

	// Under shareRelay.pmu: the number of this connection among the link's
	// visitors here, given when it joins, by which the device names it.
	id int
	// Under shareRelay.pmu: follows from the next key batch on.
	waiting bool

	qmu   sync.Mutex
	queue []*presentPiece
	held  int64 // what its queue holds, shared pieces counted in full
	// Set when the visitor is to be closed once what is queued is written:
	// with 1013 when it fell behind (its queue dropped), or after the
	// operator took the link down.
	closeCode   websocket.StatusCode
	closeReason string
}

// presentRoute is one link a device's connection presents, as the instance
// it reached carries it: to the channel here, or to the link's home.
type presentRoute struct {
	s    *shareRelay
	p    *shareProvider
	link string
	out  *presentOutbox // visitors' presence for the device, from here or from home

	mu    sync.Mutex
	home  string           // where the channel is: "" for here
	up    *presentUpstream // the stream to home, when it is not here
	ended bool
	done  chan struct{} // closed when the route ends
}

func (r *presentRoute) tell(message []byte) { _ = r.s.sendRaw(r.p, message) }

func (r *presentRoute) pass(message []byte, gone bool) { r.out.put(message, gone) }

// ── Messages ──

func presentStateMessage(presenting bool) []byte {
	return []byte(`{"type":"state","presenting":` + strconv.FormatBool(presenting) + `}`)
}

func presentEndMessage(reason string) []byte {
	return []byte(`{"type":"end","reason":"` + reason + `"}`)
}

// presentFrameMessage is a piece as visitors get it; data is base64url, so
// it needs no escaping.
func presentFrameMessage(key, more bool, data string) []byte {
	return []byte(`{"type":"frame","key":` + strconv.FormatBool(key) + `,"more":` + strconv.FormatBool(more) +
		`,"data":"` + data + `"}`)
}

// presentLinkFrameMessage is a piece as a device sends it, which its
// instance passes on to the link's home.
func presentLinkFrameMessage(link string, key, more bool, data string) []byte {
	return []byte(`{"type":"frame","link":"` + link + `","key":` + strconv.FormatBool(key) + `,"more":` +
		strconv.FormatBool(more) + `,"data":"` + data + `"}`)
}

// presentEndedMessage tells a device the relay ended its Presentation.
func presentEndedMessage(link, reason string) []byte {
	return []byte(`{"type":"ended","link":"` + link + `","reason":"` + reason + `"}`)
}

func presentLinkMessage(kind, link string) []byte {
	return []byte(`{"type":"` + kind + `","link":"` + link + `"}`)
}

func presentVisitorsMessage(link string, count int) []byte {
	return []byte(`{"type":"visitors","link":"` + link + `","count":` + strconv.Itoa(count) + `}`)
}

func presentWelcomeMessage(id int) []byte {
	return []byte(`{"type":"welcome","id":` + strconv.Itoa(id) + `}`)
}

// presentPresenceMessage is a visitor's sealed presence as the device gets
// it; data is base64url, so it needs no escaping.
func presentPresenceMessage(link string, from int, data string) []byte {
	return []byte(`{"type":"presence","link":"` + link + `","from":` + strconv.Itoa(from) + `,"data":"` + data + `"}`)
}

func presentGoneMessage(link string, from int) []byte {
	return []byte(`{"type":"gone","link":"` + link + `","from":` + strconv.Itoa(from) + `}`)
}

// presentPieceProblem says why data is no sealed piece the relay passes on.
func presentPieceProblem(data string) string {
	if len(data) > presentPieceLimit {
		return "a sealed piece is at most 1 MiB of text"
	}
	if data == "" {
		return "a frame carries its sealed piece in data"
	}
	if !presentBase64URL(data) {
		return "a sealed piece is base64url without padding"
	}
	return ""
}

// presentBase64URL says whether data is base64url text without padding.
func presentBase64URL(data string) bool {
	for i := 0; i < len(data); i++ {
		c := data[i]
		if !(c >= 'A' && c <= 'Z' || c >= 'a' && c <= 'z' || c >= '0' && c <= '9' || c == '-' || c == '_') {
			return false
		}
	}
	return true
}

// presentPresenceData is the sealed message of a visitor's frame, or why the
// frame is none: it must be exactly {"type":"presence","data":"<sealed>"},
// with no other member, so the viewer cannot smuggle anything past it.
func presentPresenceData(frame []byte) (data string, problem string) {
	var members map[string]json.RawMessage
	if json.Unmarshal(frame, &members) != nil || len(members) != 2 {
		return "", "a visitor sends {\"type\":\"presence\",\"data\":\"<sealed>\"} alone"
	}
	var kind string
	if json.Unmarshal(members["type"], &kind) != nil || kind != "presence" {
		return "", "a visitor sends presence alone"
	}
	if json.Unmarshal(members["data"], &data) != nil || data == "" || !presentBase64URL(data) {
		return "", "presence carries its sealed message in data, base64url without padding"
	}
	return data, ""
}

// presentStopReason is the end a device's stop gives its visitors.
func presentStopReason(reason string) (string, bool) {
	switch reason {
	case "":
		return presentStopped, true
	case presentStopped, presentPresenterGone, presentLinkEnded:
		return reason, true
	}
	return "", false
}

// ── The device's side ──

// presentCommand takes a device's present, frame or stop: only for a link
// its connection announced. The read loop's alone; it never waits for a
// visitor or for the link's home.
func (s *shareRelay) presentCommand(p *shareProvider, c shareCommand) string {
	if !shareIDPattern.MatchString(c.Link) || !s.announcedOn(p, c.Link) {
		return c.Type + " names a link this connection announced"
	}
	switch c.Type {
	case "present":
		if s.takenDown(c.Link) {
			return "" // its visitors are refused; the device need not know
		}
		route := p.presents[c.Link]
		if route == nil {
			route = s.newPresentRoute(p, c.Link)
			p.presents[c.Link] = route
		}
		route.present()
	case "frame":
		if problem := presentPieceProblem(c.Data); problem != "" {
			return problem
		}
		if route := p.presents[c.Link]; route != nil {
			route.frame(c.Key, c.More, c.Data)
		}
	case "stop":
		reason, ok := presentStopReason(c.Reason)
		if !ok {
			return "a stop's reason is stopped, presenter-gone or link-ended"
		}
		s.stopRoute(p, c.Link, reason)
	}
	return ""
}

// announcedOn says whether p announced link id.
func (s *shareRelay) announcedOn(p *shareProvider, id string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	_, held := p.links[id]
	return held
}

// stopRoute ends what p presents of link id, if anything.
func (s *shareRelay) stopRoute(p *shareProvider, id, reason string) {
	route := p.presents[id]
	if route == nil {
		return
	}
	delete(p.presents, id)
	route.end(reason)
}

// stopRoutes ends everything p presents: its connection is gone.
func (s *shareRelay) stopRoutes(p *shareProvider, reason string) {
	for id := range p.presents {
		s.stopRoute(p, id, reason)
	}
}

// homeOf is where link id's channel lives: "" for this instance.
func (s *shareRelay) homeOf(id string) string {
	if s.cluster == nil {
		return ""
	}
	return s.cluster.linkHome(id)
}

func (s *shareRelay) newPresentRoute(p *shareProvider, id string) *presentRoute {
	r := &presentRoute{s: s, p: p, link: id, done: make(chan struct{})}
	r.out = newPresentOutbox(&s.presence, func(message []byte) error { return s.sendRaw(p, message) })
	if s.cluster != nil {
		go r.watch()
	}
	return r
}

// placeLocked moves the route to the link's home as the members now have
// it, and says whether it moved. The old home's visitors are closed with
// 1012 and reconnect to the new one. Under r.mu.
func (r *presentRoute) placeLocked() bool {
	home := r.s.homeOf(r.link)
	if home == r.home {
		return false
	}
	if r.up != nil {
		r.up.end(presentMoved)
		r.up = nil
	} else {
		r.s.moveChannel(r, r.link)
	}
	r.home = home
	if home != "" {
		r.up = newPresentUpstream(r, home)
	}
	return true
}

// watch moves the route when the link's home changes, though the device
// sends nothing meanwhile: a still page sends no frames.
func (r *presentRoute) watch() {
	tick := time.NewTicker(r.s.presentPlace)
	defer tick.Stop()
	for {
		select {
		case <-r.done:
			return
		case <-tick.C:
		}
		r.mu.Lock()
		if !r.ended && r.placeLocked() && r.up == nil {
			// The channel came here: its visitors reconnect, and follow
			// from the next key batch, which a snapshot asks for.
			r.s.startChannel(r, r.link)
		}
		r.mu.Unlock()
	}
}

func (r *presentRoute) present() {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.placeLocked()
	if r.up != nil {
		r.up.restart()
		return
	}
	r.s.startChannel(r, r.link)
}

func (r *presentRoute) frame(key, more bool, data string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.up != nil {
		r.up.send(presentLinkFrameMessage(r.link, key, more, data))
		return
	}
	r.s.fanOut(r, r.link, key, more, data)
}

func (r *presentRoute) end(reason string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.ended {
		return
	}
	r.ended = true
	close(r.done)
	r.out.close() // visitors' presence of a Presentation that ended is moot
	if r.up != nil {
		r.up.end(reason)
		r.up = nil
		return
	}
	r.s.endChannel(r, r.link, reason)
}

// ── The channel ──

// channelLocked is link id's channel, made if it has none. Under pmu.
func (s *shareRelay) channelLocked(id string) *presentChannel {
	ch := s.channels[id]
	if ch == nil {
		ch = &presentChannel{link: id, visitors: make(map[*presentVisitor]struct{})}
		s.channels[id] = ch
	}
	return ch
}

// forgetLocked drops a channel nobody presents or follows. Under pmu.
func (s *shareRelay) forgetLocked(ch *presentChannel) {
	if ch.source != nil || ch.slots > 0 {
		return
	}
	if ch.due != nil {
		ch.due.Stop()
		ch.due = nil
	}
	if s.channels[ch.link] == ch {
		delete(s.channels, ch.link)
	}
}

// startChannel makes src present link id: every visitor follows from the
// next key batch on, which the device sends after a present; one who still
// waits a second later has one asked for.
func (s *shareRelay) startChannel(src presentSource, id string) {
	s.pmu.Lock()
	defer s.pmu.Unlock()
	ch := s.channelLocked(id)
	was := ch.source != nil
	ch.source = src
	ch.asked = time.Now()
	for v := range ch.visitors {
		v.waiting = true
		if !was {
			v.push(newPresentPiece(presentStateMessage(true)), s.presentQueue)
		}
	}
	ch.tellCount = true
	s.kickLocked(ch)
	if len(ch.visitors) > 0 {
		s.askSnapshotLocked(ch)
	}
}

// fanOut passes one piece from src to link id's visitors, without waiting
// for any of them.
func (s *shareRelay) fanOut(src presentSource, id string, key, more bool, data string) {
	message := newPresentPiece(presentFrameMessage(key, more, data))
	s.pmu.Lock()
	defer s.pmu.Unlock()
	ch := s.channels[id]
	if ch == nil || ch.source != src {
		return // replaced by another presenter, or ended here (taken down)
	}
	for v := range ch.visitors {
		if v.waiting {
			if !key {
				continue
			}
			v.waiting = false
		}
		v.push(message, s.presentQueue)
	}
}

// endChannel ends src's Presentation of link id and tells its visitors why.
func (s *shareRelay) endChannel(src presentSource, id, reason string) {
	s.pmu.Lock()
	defer s.pmu.Unlock()
	ch := s.channels[id]
	if ch == nil || ch.source == nil || ch.source != src {
		return
	}
	s.endLocked(ch, reason)
}

func (s *shareRelay) endLocked(ch *presentChannel, reason string) {
	ch.source = nil
	ch.tellCount, ch.tellSnapshot = false, false
	if ch.due != nil {
		ch.due.Stop()
		ch.due = nil
	}
	for v := range ch.visitors {
		v.push(newPresentPiece(presentEndMessage(reason)), s.presentQueue)
		v.push(newPresentPiece(presentStateMessage(false)), s.presentQueue)
	}
	s.forgetLocked(ch)
}

// moveChannel closes, with 1012, the visitors of src's channel of link id,
// which moved to another instance: they reconnect and are forwarded there,
// with new numbers. src is told each one's gone as for a visitor who left,
// or the device would show them twice until it forgot the old numbers.
func (s *shareRelay) moveChannel(src presentSource, id string) {
	s.pmu.Lock()
	defer s.pmu.Unlock()
	ch := s.channels[id]
	if ch == nil || ch.source == nil || ch.source != src {
		return
	}
	ch.source = nil // leaveVisitor sends no second gone
	for v := range ch.visitors {
		src.pass(presentGoneMessage(id, v.id), true)
		v.closeNow(websocket.StatusServiceRestart, presentMovedReason)
	}
	s.forgetLocked(ch)
}

// takeDownChannels ends the Presentations of the links the operator took
// down, closes their visitors, and tells each presenting device.
func (s *shareRelay) takeDownChannels() {
	if s.blocks == nil {
		return
	}
	type told struct {
		src  presentSource
		link string
	}
	var tell []told
	s.pmu.Lock()
	for id, ch := range s.channels {
		if !s.blocks.has(id) {
			continue
		}
		log.Printf("share block list: ending the presentation of %s, taken down", id)
		if ch.source != nil {
			tell = append(tell, told{ch.source, id})
			s.endLocked(ch, presentLinkEnded)
		}
		for v := range ch.visitors {
			v.closeAfter(websocket.StatusNormalClosure, presentTakenDownClose)
		}
	}
	s.pmu.Unlock()
	for _, t := range tell {
		go t.src.tell(presentEndedMessage(t.link, presentLinkEnded))
	}
}

// askSnapshotLocked asks the presenter for a key batch for the visitors who
// wait: now, unless one was asked for within the second; then once the
// second passed, if anyone still waits. Under pmu.
func (s *shareRelay) askSnapshotLocked(ch *presentChannel) {
	if ch.due != nil || ch.source == nil {
		return
	}
	wait := presentSnapshotEvery - time.Since(ch.asked)
	if wait <= 0 {
		ch.asked = time.Now()
		ch.tellSnapshot = true
		s.kickLocked(ch)
		return
	}
	ch.dueTurn++
	turn := ch.dueTurn
	ch.due = time.AfterFunc(wait, func() {
		s.pmu.Lock()
		defer s.pmu.Unlock()
		if s.channels[ch.link] != ch || ch.due == nil || ch.dueTurn != turn {
			return
		}
		ch.due = nil
		if ch.source == nil {
			return
		}
		for v := range ch.visitors {
			if v.waiting {
				ch.asked = time.Now()
				ch.tellSnapshot = true
				s.kickLocked(ch)
				return
			}
		}
	})
}

// kickLocked starts the goroutine that tells the source what it waits for,
// unless it runs. Under pmu.
func (s *shareRelay) kickLocked(ch *presentChannel) {
	if ch.telling || ch.source == nil || !(ch.tellCount || ch.tellSnapshot) {
		return
	}
	ch.telling = true
	go s.tellSource(ch)
}

// tellSource sends the source the visitors' count and snapshot requests, the
// count as it is when sent, so a burst of joins sends few.
func (s *shareRelay) tellSource(ch *presentChannel) {
	for {
		s.pmu.Lock()
		src := ch.source
		var message []byte
		switch {
		case src == nil:
		case ch.tellSnapshot:
			ch.tellSnapshot = false
			message = presentLinkMessage("snapshot", ch.link)
		case ch.tellCount:
			ch.tellCount = false
			message = presentVisitorsMessage(ch.link, len(ch.visitors))
		}
		if message == nil {
			ch.telling = false
			s.forgetLocked(ch)
			s.pmu.Unlock()
			return
		}
		s.pmu.Unlock()
		src.tell(message)
	}
}

// ── The visitors' side ──

func (s *shareRelay) servePresent(w http.ResponseWriter, r *http.Request, id string, viewer string) {
	// Only the viewer follows from a browser: another site cannot make
	// visitors' browsers take the link's places.
	if site := r.Header.Get("Sec-Fetch-Site"); viewer == "" && site != "" && site != "same-origin" {
		shareRefuse(w, http.StatusForbidden)
		return
	}
	if !strings.EqualFold(r.Header.Get("Upgrade"), "websocket") {
		shareRefuse(w, http.StatusUpgradeRequired)
		return
	}
	if s.takenDown(id) {
		refuseTakenDown(w)
		return
	}
	v, status := s.reserveVisitor(id, relayClientAddress(r))
	if v == nil {
		shareRefuse(w, status)
		return
	}
	defer s.releaseVisitor(v)
	// The origin must be the link's own name, as the viewer's is; clients
	// that are not browsers send none.
	options := &websocket.AcceptOptions{CompressionMode: websocket.CompressionDisabled}
	if viewer != "" {
		options.OriginPatterns = []string{viewer}
	}
	conn, err := websocket.Accept(w, r, options)
	if err != nil {
		return
	}
	v.conn = conn
	// A visitor sends its presence here; a frame past the limit is closed
	// with 1009 by the read itself.
	conn.SetReadLimit(presentPresenceLimit)
	defer relayUntrack(relayTrack(conn, relayPathOf(r)))
	ctx, lost := context.WithCancel(context.Background())
	defer lost()
	go s.pingVisitor(ctx, conn)
	s.joinVisitor(v) // its welcome is queued first
	go func() {
		if s.readVisitor(v) {
			lost()
		}
	}()
	code, reason := s.writeVisitor(ctx, v)
	s.leaveVisitor(v)
	if code != 0 {
		conn.Close(code, reason)
		return
	}
	conn.CloseNow()
}

// reserveVisitor takes a visitor's place on link id, before the WebSocket
// is accepted, so one too many is refused with an HTTP status.
func (s *shareRelay) reserveVisitor(id string, addr netip.Addr) (*presentVisitor, int) {
	s.pmu.Lock()
	defer s.pmu.Unlock()
	ch := s.channelLocked(id)
	perAddress := max(presentVisitorsPerAddress, s.presentVisitors)
	switch {
	case ch.slots >= s.presentVisitors || s.presentAll >= presentVisitorsAll:
		s.forgetLocked(ch)
		return nil, http.StatusServiceUnavailable
	case s.presentAddrs[addr] >= perAddress:
		s.forgetLocked(ch)
		return nil, http.StatusTooManyRequests
	}
	ch.slots++
	s.presentAll++
	s.presentAddrs[addr]++
	return &presentVisitor{link: id, addr: addr, ready: make(chan struct{}, 1), pool: s.presentPool}, 0
}

func (s *shareRelay) releaseVisitor(v *presentVisitor) {
	s.pmu.Lock()
	defer s.pmu.Unlock()
	s.presentAll--
	if s.presentAddrs[v.addr]--; s.presentAddrs[v.addr] <= 0 {
		delete(s.presentAddrs, v.addr)
	}
	if ch := s.channels[v.link]; ch != nil {
		ch.slots--
		s.forgetLocked(ch)
	}
}

// joinVisitor adds a connected visitor: it learns its number and whether
// the link is presented, and follows from the next key batch on.
func (s *shareRelay) joinVisitor(v *presentVisitor) {
	s.pmu.Lock()
	defer s.pmu.Unlock()
	ch := s.channelLocked(v.link)
	v.id = s.visitorIDLocked(ch)
	ch.visitors[v] = struct{}{}
	v.pool.add(v)
	v.waiting = true
	v.push(newPresentPiece(presentWelcomeMessage(v.id)), s.presentQueue)
	v.push(newPresentPiece(presentStateMessage(ch.source != nil)), s.presentQueue)
	if ch.source != nil {
		ch.tellCount = true
		s.kickLocked(ch)
		s.askSnapshotLocked(ch)
	}
	if s.cluster != nil && !s.homesWatched {
		s.homesWatched = true
		go s.watchHomes()
	}
}

// watchHomes closes, with 1012, the visitors of links presented nowhere
// here whose home is now another instance, after the members changed: the
// device presents at the new home, and they reconnect to it. A channel with
// a source moves with it (moveChannel). It runs while channels are served.
func (s *shareRelay) watchHomes() {
	tick := time.NewTicker(s.presentPlace)
	defer tick.Stop()
	for range tick.C {
		s.pmu.Lock()
		if len(s.channels) == 0 {
			s.homesWatched = false
			s.pmu.Unlock()
			return
		}
		var waiting []string
		for id, ch := range s.channels {
			if ch.source == nil && len(ch.visitors) > 0 {
				waiting = append(waiting, id)
			}
		}
		s.pmu.Unlock()
		var moved []string
		for _, id := range waiting {
			if s.cluster.linkHome(id) != "" {
				moved = append(moved, id)
			}
		}
		if len(moved) == 0 {
			continue
		}
		s.pmu.Lock()
		for _, id := range moved {
			if ch := s.channels[id]; ch != nil && ch.source == nil {
				for v := range ch.visitors {
					v.closeNow(websocket.StatusServiceRestart, presentMovedReason)
				}
			}
		}
		s.pmu.Unlock()
	}
}

func (s *shareRelay) leaveVisitor(v *presentVisitor) {
	v.pool.remove(v)
	v.qmu.Lock()
	v.dropLocked() // what a visitor that left did not take
	if v.closeCode == 0 {
		v.closeCode = websocket.StatusNormalClosure
	}
	v.qmu.Unlock()
	s.pmu.Lock()
	defer s.pmu.Unlock()
	ch := s.channels[v.link]
	if ch == nil {
		return
	}
	delete(ch.visitors, v)
	if ch.source != nil {
		// After this, its presence is dropped (passPresence): nothing of it
		// follows its gone.
		ch.source.pass(presentGoneMessage(ch.link, v.id), true)
		ch.tellCount = true
		s.kickLocked(ch)
	}
}

// visitorIDLocked draws the number of a visitor joining ch, one no other
// visitor of ch has. Under pmu.
func (s *shareRelay) visitorIDLocked(ch *presentChannel) int {
	for {
		id := s.presence.drawID()
		taken := false
		for other := range ch.visitors {
			if other.id == id {
				taken = true
				break
			}
		}
		if !taken {
			return id
		}
	}
}

// readVisitor reads the visitor's presence and passes each to the device
// that presents the link, until the connection ends (true) or the visitor
// breaks the rules (false): then it closes the visitor with 1008 and reads
// no more, and the close handshake reads what is left. It never waits for
// the device: passPresence only queues.
func (s *shareRelay) readVisitor(v *presentVisitor) bool {
	// The visitor's token bucket, kept as the time it is full again: a
	// frame takes a token, presentPresenceRefill of refilling, and one that
	// would leave it more than a full bucket's refill short finds it empty.
	var full time.Time
	for {
		kind, r, err := v.conn.Reader(context.Background())
		if err != nil {
			return true
		}
		if kind != websocket.MessageText {
			v.closeNow(websocket.StatusPolicyViolation, "a visitor sends text frames")
			return false
		}
		frame, err := io.ReadAll(r)
		if err != nil {
			return true // past the read limit, closed with 1009
		}
		now := s.presence.now()
		if full.Before(now) {
			full = now
		}
		if full = full.Add(presentPresenceRefill); full.Sub(now) > presentPresenceBurst*presentPresenceRefill {
			v.closeNow(websocket.StatusPolicyViolation, "a visitor sends at most 60 frames at once, and 20 a second")
			return false
		}
		data, problem := presentPresenceData(frame)
		if problem != "" {
			v.closeNow(websocket.StatusPolicyViolation, problem)
			return false
		}
		s.passPresence(v, data)
	}
}

// passPresence queues a visitor's sealed presence for the connection that
// presents its link, or drops it while nobody does.
func (s *shareRelay) passPresence(v *presentVisitor, data string) {
	s.pmu.Lock()
	defer s.pmu.Unlock()
	ch := s.channels[v.link]
	if ch == nil || ch.source == nil {
		return
	}
	if _, here := ch.visitors[v]; !here {
		return // it left, and the device was told
	}
	ch.source.pass(presentPresenceMessage(ch.link, v.id, data), false)
}

// push queues piece for the visitor without waiting. One whose queue
// would pass limit is cut: its queue is dropped and it is closed with 1013.
func (v *presentVisitor) push(piece *presentPiece, limit int64) {
	if !piece.hold(v.pool, v) {
		v.cut() // the pool is full, and this visitor is the furthest behind
		return
	}
	v.qmu.Lock()
	if v.closeCode != 0 {
		v.qmu.Unlock()
		piece.drop(v.pool)
		return
	}
	if v.held+piece.cost > limit {
		v.dropLocked()
		piece.drop(v.pool)
		v.closeCode, v.closeReason = websocket.StatusTryAgainLater, presentBehindReason
	} else {
		v.queue = append(v.queue, piece)
		v.held += piece.cost
	}
	v.qmu.Unlock()
	v.signal()
}

// dropLocked lets go of everything the visitor's queue holds.
func (v *presentVisitor) dropLocked() {
	for _, piece := range v.queue {
		piece.drop(v.pool)
	}
	v.queue, v.held = nil, 0
}

// closeNow drops what waits for the visitor and closes it with code.
func (v *presentVisitor) closeNow(code websocket.StatusCode, reason string) {
	v.qmu.Lock()
	if v.closeCode == 0 {
		v.dropLocked()
		v.closeCode, v.closeReason = code, reason
	}
	v.qmu.Unlock()
	v.signal()
}

// closeAfter closes the visitor with code once what is queued is written.
func (v *presentVisitor) closeAfter(code websocket.StatusCode, reason string) {
	v.qmu.Lock()
	if v.closeCode == 0 {
		v.closeCode, v.closeReason = code, reason
	}
	v.qmu.Unlock()
	v.signal()
}

// behind is what the visitor holds, and whether its queue is still open.
func (v *presentVisitor) behind() (int64, bool) {
	v.qmu.Lock()
	defer v.qmu.Unlock()
	return v.held, v.closeCode == 0
}

// cut drops the visitor's queue and closes it with 1013, as one that fell
// behind.
func (v *presentVisitor) cut() {
	v.closeNow(websocket.StatusTryAgainLater, presentBehindReason)
}

func (v *presentVisitor) signal() {
	select {
	case v.ready <- struct{}{}:
	default:
	}
}

// take is the next message for the visitor, or, once its queue is empty,
// how it is to be closed.
func (v *presentVisitor) take() (message []byte, code websocket.StatusCode, reason string) {
	v.qmu.Lock()
	defer v.qmu.Unlock()
	if len(v.queue) > 0 {
		piece := v.queue[0]
		v.queue[0] = nil
		v.queue = v.queue[1:]
		v.held -= piece.cost
		piece.drop(v.pool)
		return piece.data, 0, ""
	}
	return nil, v.closeCode, v.closeReason
}

// writeVisitor writes the visitor's queue out at its pace until it leaves
// or is to be closed: then it returns how.
func (s *shareRelay) writeVisitor(ctx context.Context, v *presentVisitor) (websocket.StatusCode, string) {
	for {
		message, code, reason := v.take()
		if code != 0 {
			return code, reason
		}
		if message == nil {
			select {
			case <-ctx.Done():
				return 0, ""
			case <-v.ready:
			}
			continue
		}
		write, cancel := context.WithTimeout(ctx, shareWriteTimeout())
		err := v.conn.Write(write, websocket.MessageText, message)
		cancel()
		if err != nil {
			return 0, ""
		}
	}
}

// pingVisitor closes a visitor who answers no ping, so one who left without
// a word does not keep a place.
func (s *shareRelay) pingVisitor(ctx context.Context, conn *websocket.Conn) {
	tick := time.NewTicker(s.pingEvery)
	defer tick.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
		}
		ping, cancel := context.WithTimeout(ctx, s.pingWait)
		err := conn.Ping(ping)
		cancel()
		if ctx.Err() != nil {
			return
		}
		if err != nil {
			conn.CloseNow()
			return
		}
	}
}

// ── Between instances ──

// presentUpstream carries a device's stream of one link from the instance
// the device reached to the link's home, and the home's snapshot and
// visitors messages back. The device's read loop queues without waiting;
// one goroutine connects and writes.
type presentUpstream struct {
	route *presentRoute
	home  string
	pool  *presentPool

	mu    sync.Mutex
	queue [][]byte
	held  int64
	// The stream, on a new connection or after its queue overflowed, starts
	// over with a present, so the home's visitors follow from the next key
	// batch, which the home asks the device for.
	fresh   bool
	ending  string        // the stop to send before leaving, once set
	ready   chan struct{} // something to send
	stopped chan struct{} // closed once ending is set
}

func newPresentUpstream(route *presentRoute, home string) *presentUpstream {
	up := &presentUpstream{route: route, home: home, fresh: true, pool: route.s.presentPool,
		ready: make(chan struct{}, 1), stopped: make(chan struct{})}
	up.pool.add(up)
	go up.run()
	return up
}

// send queues message for the home. A queue past its bound is dropped and
// the stream starts over.
func (up *presentUpstream) send(message []byte) {
	cost := int64(len(message)) + presentQueueOverhead
	if !up.pool.charge(up, cost) {
		up.cut() // the pool is full, and this stream is the furthest behind
		return
	}
	up.mu.Lock()
	defer up.mu.Unlock()
	if up.ending != "" {
		up.pool.release(cost)
		return
	}
	if up.held+cost > up.route.s.presentUpstream {
		up.pool.release(up.held + cost)
		up.queue, up.held, up.fresh = nil, 0, true
	} else {
		up.queue = append(up.queue, message)
		up.held += cost
	}
	up.signal()
}

// restart starts the stream over: the device presents the link again.
func (up *presentUpstream) restart() {
	up.mu.Lock()
	defer up.mu.Unlock()
	up.dropLocked()
	up.signal()
}

// cut drops what waits for the home; the stream starts over from a key
// batch.
func (up *presentUpstream) cut() { up.restart() }

func (up *presentUpstream) dropLocked() {
	up.pool.release(up.held)
	up.queue, up.held, up.fresh = nil, 0, true
}

// behind is what the stream holds for the home, and whether it still runs.
func (up *presentUpstream) behind() (int64, bool) {
	up.mu.Lock()
	defer up.mu.Unlock()
	return up.held, up.ending == ""
}

// end sends the home a stop with reason, then leaves.
func (up *presentUpstream) end(reason string) {
	up.mu.Lock()
	defer up.mu.Unlock()
	if up.ending == "" {
		up.ending = reason
		close(up.stopped)
		up.pool.release(up.held) // only the stop goes out now
		up.queue, up.held = nil, 0
	}
	up.signal()
}

func (up *presentUpstream) signal() {
	select {
	case up.ready <- struct{}{}:
	default:
	}
}

func (up *presentUpstream) take() (message []byte, ending string) {
	up.mu.Lock()
	defer up.mu.Unlock()
	if up.ending != "" {
		return nil, up.ending
	}
	if up.fresh {
		up.fresh = false
		return presentLinkMessage("present", up.route.link), ""
	}
	if len(up.queue) > 0 {
		message = up.queue[0]
		up.queue[0] = nil
		up.queue = up.queue[1:]
		up.held -= int64(len(message)) + presentQueueOverhead
		up.pool.release(int64(len(message)) + presentQueueOverhead)
		return message, ""
	}
	return nil, ""
}

// run connects to the home and writes the stream, connecting again while
// the route lasts when the connection breaks; the route moves it when the
// link's home changes.
func (up *presentUpstream) run() {
	defer up.pool.remove(up)
	c := up.route.s.cluster
	wait := 250 * time.Millisecond
	for {
		conn, err := up.dial(c)
		if err == nil {
			began := time.Now()
			if up.stream(conn) {
				return
			}
			if time.Since(began) > 5*time.Second {
				wait = 250 * time.Millisecond
			}
		}
		select {
		case <-up.stopped:
			return
		case <-time.After(wait):
		}
		wait = min(wait*2, 5*time.Second)
		up.mu.Lock()
		up.dropLocked() // the next connection's home knows nothing of this stream
		up.mu.Unlock()
	}
}

func (up *presentUpstream) dial(c *relayCluster) (*websocket.Conn, error) {
	ctx, cancel := context.WithTimeout(context.Background(), relayPeerCallTimeout)
	defer cancel()
	header := http.Header{}
	header.Set(relayRouteHeader, relayRouteHome)
	header.Set(relayPathHeader, c.instance)
	header.Set(presentPeerHeader, "1")
	conn, _, err := websocket.Dial(ctx, "wss://"+up.home+presentPeerPath+"?link="+url.QueryEscape(up.route.link),
		&websocket.DialOptions{HTTPClient: &http.Client{Transport: c.transport}, HTTPHeader: header})
	if err != nil {
		var dialFailed *relayDialError
		if errors.As(err, &dialFailed) {
			c.markDown(up.home)
		}
		return nil, err
	}
	conn.SetReadLimit(presentHomeLimit)
	return conn, nil
}

// stream writes the queue to conn and passes what the home sends to the
// device, until the route ends (true) or the connection breaks (false).
func (up *presentUpstream) stream(conn *websocket.Conn) bool {
	broken := make(chan struct{})
	go func() {
		defer close(broken)
		for {
			kind, data, err := conn.Read(context.Background())
			if err != nil {
				return
			}
			if kind != websocket.MessageText {
				continue
			}
			// Visitors' presence is queued for the device, never waited
			// for: a slow device must not stall this stream, whose home
			// would then end the Presentation as its writes time out.
			switch up.fromHome(data) {
			case "presence":
				up.route.pass(data, false)
			case "gone":
				up.route.pass(data, true)
			case "snapshot", "visitors", "ended":
				up.route.tell(data)
			}
		}
	}()
	defer conn.CloseNow()
	for {
		message, ending := up.take()
		if ending != "" {
			stop, _ := json.Marshal(map[string]string{"type": "stop", "link": up.route.link, "reason": ending})
			ctx, cancel := context.WithTimeout(context.Background(), shareWriteTimeout())
			_ = conn.Write(ctx, websocket.MessageText, stop)
			cancel()
			// The home closes the stream once it has sent what it still
			// had: after a move, its visitors' gones, which the reader
			// passes to the device meanwhile.
			wait := time.NewTimer(2 * presentFlushWait())
			defer wait.Stop()
			select {
			case <-broken:
			case <-wait.C:
			}
			return true
		}
		if message == nil {
			select {
			case <-broken:
				return false
			case <-up.ready:
			}
			continue
		}
		ctx, cancel := context.WithTimeout(context.Background(), shareWriteTimeout())
		err := conn.Write(ctx, websocket.MessageText, message)
		cancel()
		if err != nil {
			return false
		}
	}
}

// fromHome is the type of data when it is a snapshot, visitors, ended,
// presence or gone message for this link, which the device gets as the home
// sent it; "" for anything else.
func (up *presentUpstream) fromHome(data []byte) string {
	var m struct {
		Type string `json:"type"`
		Link string `json:"link"`
	}
	if json.Unmarshal(data, &m) != nil || m.Link != up.route.link {
		return ""
	}
	switch m.Type {
	case "snapshot", "visitors", "ended", "presence", "gone":
		return m.Type
	}
	return ""
}

// presentPeer is, at a link's home, the instance that carries a device's
// stream of the link.
type presentPeer struct {
	conn *websocket.Conn
	out  *presentOutbox // visitors' presence, for the device beyond that instance
}

func (pp *presentPeer) tell(message []byte) { _ = pp.write(message) }

func (pp *presentPeer) pass(message []byte, gone bool) { pp.out.put(message, gone) }

func (pp *presentPeer) write(message []byte) error {
	ctx, cancel := context.WithTimeout(context.Background(), shareWriteTimeout())
	defer cancel()
	return pp.conn.Write(ctx, websocket.MessageText, message)
}

// servePresentPeer takes, at the link's home, the stream another instance
// carries for a device connected there.
// presentPeer says whether r is a device's stream that another instance
// sends this one, the link's home, itself. Arriving on the peer port is not
// enough: a client's request on a link's names is forwarded there too. The
// instance marks its own, a forward drops the mark, and the stream is never
// on a share name, which every forwarded request has.
func (s *shareRelay) presentPeer(r *http.Request) bool {
	if r.URL.Path != presentPeerPath || !relayFromPeer(r) || r.Header.Get(presentPeerHeader) != "1" {
		return false
	}
	_, share, _ := s.nameOf(r.Host)
	return !share
}

func (s *shareRelay) servePresentPeer(w http.ResponseWriter, r *http.Request) {
	id := r.URL.Query().Get("link")
	if !shareIDPattern.MatchString(id) {
		http.Error(w, "a presentation names its link", http.StatusBadRequest)
		return
	}
	conn, err := websocket.Accept(w, r, &websocket.AcceptOptions{InsecureSkipVerify: true})
	if err != nil {
		return
	}
	conn.SetReadLimit(presentMessageLimit)
	defer relayUntrack(relayTrack(conn, relayPathOf(r)))
	src := &presentPeer{conn: conn}
	src.out = newPresentOutbox(&s.presence, src.write)
	alive, stop := context.WithCancel(context.Background())
	defer stop()
	go s.pingVisitor(alive, conn) // an instance that went silent presents nothing
	reason := s.readPresentPeer(src, id)
	if reason == presentMoved {
		s.moveChannel(src, id)
		// The device's instance reads until this side closes, so the
		// visitors' gones reach the device.
		src.out.flush(presentFlushWait())
	} else {
		s.endChannel(src, id, reason)
	}
	src.out.close()
	conn.Close(websocket.StatusNormalClosure, "")
}

// presentFlushWait is how long the home of a link that moved away takes to
// write its visitors' gones to the device's instance before it closes the
// stream: one write's time.
func presentFlushWait() time.Duration { return shareWriteTimeout() }

// readPresentPeer reads the stream until it stops or breaks, and returns
// how the Presentation ends.
func (s *shareRelay) readPresentPeer(src *presentPeer, id string) string {
	for {
		_, data, err := src.conn.Read(context.Background())
		if err != nil {
			return presentPresenterGone
		}
		var c shareCommand
		if json.Unmarshal(data, &c) != nil || c.Link != id {
			return presentPresenterGone
		}
		switch c.Type {
		case "present":
			if !s.takenDown(id) {
				s.startChannel(src, id)
			}
		case "frame":
			if presentPieceProblem(c.Data) != "" {
				return presentPresenterGone
			}
			s.fanOut(src, id, c.Key, c.More, c.Data)
		case "stop":
			if c.Reason == presentMoved {
				return presentMoved
			}
			if reason, ok := presentStopReason(c.Reason); ok {
				return reason
			}
			return presentPresenterGone
		default:
			return presentPresenterGone
		}
	}
}

// presentPool bounds what every Presentation queue of an instance holds,
// visitors' and those held for links' homes alike. When a message does not
// fit, the queue furthest behind gives way, as with the bundles' pool
// (charge): a visitor is closed with 1013, a stream to a home starts over.
type presentPool struct {
	limit int64
	held  atomic.Int64

	mu     sync.Mutex
	queues map[presentHolder]struct{}
}

// presentPiece is a message queued for one or more visitors: fanOut queues
// one piece for every visitor of a link. The pool holds its bytes once,
// however many queues wait for it, from the first queue that takes it until
// the last lets it go; each visitor still counts it in full against its own
// queue, by which it falls behind.
type presentPiece struct {
	data []byte
	cost int64
	refs atomic.Int64 // the queues holding it
}

func newPresentPiece(data []byte) *presentPiece {
	return &presentPiece{data: data, cost: int64(len(data)) + presentQueueOverhead}
}

// hold takes the piece into q's queue, charging the pool when no other
// queue holds it; false when the pool has no room and q is the furthest
// behind. A piece is only ever taken from one goroutine at a time (fanOut
// holds shareRelay.pmu), so a first hold races only with drops, which
// cannot reach a piece nobody holds.
func (p *presentPiece) hold(pool *presentPool, q presentHolder) bool {
	if p.refs.Add(1) > 1 {
		return true
	}
	if pool.charge(q, p.cost) {
		return true
	}
	p.refs.Add(-1)
	return false
}

// drop lets the piece go from one queue; the last gives its bytes back.
func (p *presentPiece) drop(pool *presentPool) {
	if p.refs.Add(-1) == 0 {
		pool.release(p.cost)
	}
}

// presentHolder is a queue that draws on the pool.
type presentHolder interface {
	behind() (held int64, open bool)
	cut()
}

func newPresentPool(limit int64) *presentPool {
	return &presentPool{limit: limit, queues: make(map[presentHolder]struct{})}
}

func (p *presentPool) add(q presentHolder) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.queues[q] = struct{}{}
}

func (p *presentPool) remove(q presentHolder) {
	p.mu.Lock()
	defer p.mu.Unlock()
	delete(p.queues, q)
}

func (p *presentPool) release(n int64) {
	if n != 0 {
		p.held.Add(-n)
	}
}

// charge takes n bytes for q, cutting the queues further behind than q
// would be while the pool has no room; false when q itself is the furthest
// behind, which its caller then cuts.
func (p *presentPool) charge(q presentHolder, n int64) bool {
	for {
		if p.held.Add(n) <= p.limit {
			return true
		}
		p.held.Add(-n)
		mine, _ := q.behind()
		victim, held := p.furthest()
		if victim == nil || victim == q || held <= mine+n {
			return false
		}
		victim.cut()
	}
}

// furthest is the open queue holding the most, and what it holds.
func (p *presentPool) furthest() (presentHolder, int64) {
	p.mu.Lock()
	defer p.mu.Unlock()
	var found presentHolder
	var most int64
	for q := range p.queues {
		if held, open := q.behind(); open && (found == nil || held > most) {
			found, most = q, held
		}
	}
	return found, most
}

// ── Visitors' presence ──

// presentPresence is what an instance keeps for visitors' presence (ADR
// 0425): the bytes every presenter's outbox holds together. Its zero value
// is ready; tests lower the bounds, zero meaning the default, choose the
// visitors' numbers and set the clock of their token buckets.
type presentPresence struct {
	held atomic.Int64

	queue, all int64
	draw       func() int
	clock      func() time.Time // the visitors' token buckets'
}

func (p *presentPresence) limits() (queue, all int64) {
	queue, all = presentPresenceQueueDefault, presentPresenceAllDefault
	if p.queue > 0 {
		queue = p.queue
	}
	if p.all > 0 {
		all = p.all
	}
	return queue, all
}

// drawID is a visitor connection's number, from 1 to 2147483647: random, so
// it says nothing of how many came before, and means nothing elsewhere.
func (p *presentPresence) drawID() int {
	if p.draw != nil {
		return p.draw()
	}
	return int(rand.Int32N(math.MaxInt32)) + 1
}

func (p *presentPresence) now() time.Time {
	if p.clock != nil {
		return p.clock()
	}
	return time.Now()
}

// charge takes n bytes from the instance's allowance, if it has them.
func (p *presentPresence) charge(n int64) bool {
	_, all := p.limits()
	if p.held.Add(n) > all {
		p.held.Add(-n)
		return false
	}
	return true
}

func (p *presentPresence) release(n int64) {
	if n != 0 {
		p.held.Add(-n)
	}
}

// presentOutbox holds visitors' presence and gone messages for one
// presenter, a device connected here or the instance that carries a
// device's stream to this home, and one goroutine at a time writes them
// out.
//
// Presence is lossy, so the outbox never waits: a message that does not fit
// is dropped. A pointer is replaced by the next within a tenth of a second,
// a hello comes again within 10 seconds, and the device forgets a visitor
// it has not heard from for 30. Waiting instead would hold up the visitor's
// read loop, and with it its rate limit and close, or the channel's lock,
// which every piece of the link takes; and a queue that grows for a slow
// device costs the instance memory for pointers that are stale once they
// arrive. A gone goes past the outbox's own bound, though not past the
// instance's: there is one per visitor connection, and without it a visitor
// who left would stay on everyone's screen for those 30 seconds.
type presentOutbox struct {
	presence *presentPresence
	write    func(message []byte) error

	mu      sync.Mutex
	queue   [][]byte
	held    int64
	writing bool          // a goroutine writes the queue out
	idle    chan struct{} // closed when that goroutine found the queue empty
	closed  bool
}

func newPresentOutbox(presence *presentPresence, write func([]byte) error) *presentOutbox {
	return &presentOutbox{presence: presence, write: write}
}

// put queues message, or drops it when the outbox is full (a gone only when
// the instance's allowance is spent), and never waits.
func (o *presentOutbox) put(message []byte, gone bool) {
	cost := int64(len(message)) + presentQueueOverhead
	queue, _ := o.presence.limits()
	o.mu.Lock()
	defer o.mu.Unlock()
	if o.closed || !gone && o.held+cost > queue || !o.presence.charge(cost) {
		return
	}
	o.queue = append(o.queue, message)
	o.held += cost
	if !o.writing {
		o.writing = true
		o.idle = make(chan struct{})
		go o.writeOut()
	}
}

// writeOut writes the queue in order until it is empty. A write that fails
// is not retried: the connection is closing, or a write to it timed out.
func (o *presentOutbox) writeOut() {
	for {
		o.mu.Lock()
		if len(o.queue) == 0 {
			o.writing = false
			close(o.idle)
			o.mu.Unlock()
			return
		}
		message := o.queue[0]
		o.queue[0] = nil
		o.queue = o.queue[1:]
		cost := int64(len(message)) + presentQueueOverhead
		o.held -= cost
		o.presence.release(cost)
		o.mu.Unlock()
		_ = o.write(message)
	}
}

// flush waits, at most wait, until what the outbox holds is written out.
func (o *presentOutbox) flush(wait time.Duration) {
	o.mu.Lock()
	idle := o.idle
	writing := o.writing
	o.mu.Unlock()
	if !writing {
		return
	}
	timer := time.NewTimer(wait)
	defer timer.Stop()
	select {
	case <-idle:
	case <-timer.C:
	}
}

// close drops what waits and takes nothing more: the presenter is gone.
func (o *presentOutbox) close() {
	o.mu.Lock()
	defer o.mu.Unlock()
	o.closed = true
	o.presence.release(o.held)
	o.queue, o.held = nil, 0
}
