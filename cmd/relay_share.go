package cmd

// Public links (ADR 0412). With --public-links <share host>, the relay also
// serves https://<id>.<share host>/: a viewer page, and the encrypted bundle
// it decrypts in the visitor's browser, which the relay asks for from one of
// the devices that announced the link and streams back as it arrives. The
// page itself runs at https://<id>-p.<share host>/, from a bootstrap page and
// a service worker the relay serves there. The relay keeps nothing but an
// in-memory map from link ids to the connections that announced them.
//
// A device's share provider is one WebSocket to /_share. Every JSON text
// frame is an object whose "type" names it:
//
//	device → relay  {"type":"announce","proofs":["<base64url>",…]}
//	                {"type":"withdraw","proofs":[…]}
//	relay → device  {"type":"get","req":N,"link":"<id>"}
//	                {"type":"cancel","req":N}
//	device → relay  {"type":"head","req":N,"status":200|404|410,"size":S}
//	                binary: N as 4 bytes big-endian, then at most 64 KiB
//	                {"type":"end","req":N}
//
// The relay numbers requests per connection from 1. A frame for a number it
// has not sent on that connection, malformed JSON, an unknown type, a bad
// proof or more than 1,000 links ends the connection; a frame for a request
// that already ended (cancelled, answered 404/410, or ended) is ignored, so
// the device's end after a cancel and after a 404 or 410 needs no reply.

import (
	"context"
	"crypto/sha256"
	_ "embed"
	"encoding/base32"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"math"
	"math/rand/v2"
	"net"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"nhooyr.io/websocket"
)

const (
	shareProviderPath = "/_share"
	// The bootstrap page's script, at a path no file of a Version can take:
	// the service worker leaves it, and the page itself, to the relay.
	shareBootstrapPath = "/.imprint/bootstrap.js"

	shareLinksPerConnection = 1000
	shareGetsPerProvider    = 16
	shareGetsPerLink        = 8
	shareBundleLimit        = 64 << 20
	shareChunkLimit         = 64 << 10
	shareProofSize          = 32
	shareProofText          = 43 // base64url without padding of 32 bytes
)

var (
	shareIDLabel       = []byte("imprint-share-v1\x00")
	shareIDEncoding    = base32.StdEncoding.WithPadding(base32.NoPadding)
	shareProofEncoding = base64.RawURLEncoding.Strict()
	shareIDPattern     = regexp.MustCompile(`^[a-z2-7]{24}$`)
	shareHostLabel     = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`)
	sharePortPattern   = regexp.MustCompile(`^[1-9][0-9]{0,4}$`)
	shareRequestPort   = regexp.MustCompile(`^[0-9]{0,5}$`)
)

// The viewer and the page's origin (ADR 0412): static files, the same for
// every link; each reads its link from its own address.
var (
	//go:embed share/viewer.html
	shareViewerPage []byte
	//go:embed share/viewer.js
	shareViewerScript []byte
	//go:embed share/bootstrap.html
	shareBootstrapPage []byte
	//go:embed share/bootstrap.js
	shareBootstrapScript []byte
	//go:embed share/sw.js
	shareServiceWorker []byte
)

// shareWriteTimeout bounds a write to a device or to a visitor. A provider's
// requests share its connection, so a visitor who takes nothing for this
// long is cut rather than holding up the others for the full stall.
func shareWriteTimeout() time.Duration { return relayFrameTimeout() / 4 }

// shareLinkID is a link's id: the first 15 bytes of SHA-256 of the label, a
// zero byte and the proof, in base32 lower case without padding.
func shareLinkID(proof []byte) string {
	sum := sha256.Sum256(append(append([]byte{}, shareIDLabel...), proof...))
	return strings.ToLower(shareIDEncoding.EncodeToString(sum[:15]))
}

// parseShareHost reads --public-links by the rule devices take a share host
// by (imprint/artifacts/links.py SHARE_HOST), so /health never reports one
// they ignore: a DNS name of at least two labels, or localhost, lower-cased,
// with an optional port. The name must leave room for "<id>-p." before it,
// and may not be an IPv4 address.
func parseShareHost(raw string) (string, error) {
	host := strings.ToLower(raw)
	name, port, hasPort := strings.Cut(host, ":")
	if hasPort && !sharePortPattern.MatchString(port) {
		return "", fmt.Errorf("%q has a port that is not a number from 1 to 65535", raw)
	}
	if hasPort {
		if n, err := strconv.Atoi(port); err != nil || n > 65535 {
			return "", fmt.Errorf("%q has a port that is not a number from 1 to 65535", raw)
		}
	}
	if name == "localhost" {
		return host, nil
	}
	if name == "" || len(name) > 253-len("abcdefghijklmnopqrstuvwx-p.") {
		return "", fmt.Errorf("%q is not a host name of at most 226 characters", raw)
	}
	labels := strings.Split(name, ".")
	if len(labels) < 2 {
		return "", fmt.Errorf("%q has one label; links live under a domain such as share.example.com", raw)
	}
	for _, label := range labels {
		if !shareHostLabel.MatchString(label) {
			return "", fmt.Errorf("%q is not a host name", raw)
		}
	}
	if _, err := strconv.Atoi(labels[len(labels)-1]); err == nil {
		return "", fmt.Errorf("%q is an address, not a host name", raw)
	}
	return host, nil
}

type shareRelay struct {
	host string // as links carry it, with its port if it has one
	name string // without the port: what Host headers are matched against
	// Pages on localhost and under .localhost are secure contexts over plain
	// HTTP: only there do links use http (links.py address).
	local bool

	mu        sync.Mutex
	announced map[string]map[*shareProvider]struct{}
	running   map[string]int // link id → requests running
}

type shareProvider struct {
	conn *websocket.Conn
	// Under shareRelay.mu.
	links  map[string]struct{}
	gets   map[uint32]*shareRequest
	issued uint32 // the last request number sent on this connection
	gone   bool
}

// A shareRequest is one visitor's GET /bundle. The provider's read loop hands
// each frame to the visitor's handler and waits until it is written, so a
// connection holds one frame at a time.
type shareRequest struct {
	num      uint32
	link     string
	provider *shareProvider
	in       chan shareEvent
	handled  chan struct{} // the handler finished with the last event
	done     chan struct{} // closed when the handler returns
	failed   chan struct{} // closed when the device broke the request or left
	failOnce sync.Once
	// The device ended the request itself: no cancel goes back.
	ended atomic.Bool

	// The read loop's alone.
	headed, stopped bool
	size, sent      int64
}

type shareEvent struct {
	status int // a head
	size   int64
	data   []byte
	end    bool
}

type shareName struct {
	id   string
	page bool // <id>-p, the page's own origin
}

func newShareRelay(host string) *shareRelay {
	name, _, _ := strings.Cut(host, ":")
	return &shareRelay{
		host:      host,
		name:      name,
		local:     name == "localhost" || strings.HasSuffix(name, ".localhost"),
		announced: make(map[string]map[*shareProvider]struct{}),
		running:   make(map[string]int),
	}
}

// handler serves the share provider path and the share host's names, and
// passes every other request to next, the relay as it is without
// --public-links.
func (s *shareRelay) handler(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if strings.EqualFold(r.Header.Get("Upgrade"), "websocket") &&
			(r.URL.Path == shareProviderPath || strings.HasPrefix(r.URL.Path, shareProviderPath+"/")) {
			if r.URL.Path != shareProviderPath {
				http.NotFound(w, r)
				return
			}
			s.serveProvider(w, r)
			return
		}
		name, share, valid := s.nameOf(r.Host)
		if !share {
			next.ServeHTTP(w, r)
			return
		}
		s.serveName(w, r, name, valid)
	})
}

// nameOf reads the Host header: share is whether it is under the share host,
// valid whether it is a link's viewer or page name. The share host itself is
// not under it and keeps the relay's own page. The port is not compared: a
// proxy in front of the relay may pass it on or not.
func (s *shareRelay) nameOf(host string) (name shareName, share, valid bool) {
	if h, port, err := net.SplitHostPort(host); err == nil {
		if !shareRequestPort.MatchString(port) {
			return shareName{}, false, false
		}
		host = h
	}
	host = strings.ToLower(host)
	fqdn := strings.HasSuffix(host, ".")
	label, under := strings.CutSuffix(strings.TrimSuffix(host, "."), "."+s.name)
	if !under {
		return shareName{}, false, false
	}
	// A trailing dot names another origin than the one the link's pages
	// expect each other at.
	if fqdn {
		return shareName{}, true, false
	}
	id, page := strings.CutSuffix(label, "-p")
	if !shareIDPattern.MatchString(id) {
		return shareName{}, true, false
	}
	return shareName{id: id, page: page}, true, true
}

// origin is the address a link's viewer (page false) or page is reached at,
// as links.py address builds the link.
func (s *shareRelay) origin(id string, page bool) string {
	label := id
	if page {
		label += "-p"
	}
	if s.local {
		return "http://" + label + "." + s.host
	}
	return "https://" + label + "." + s.host
}

func (s *shareRelay) viewerPolicy(id string) string {
	return "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; " +
		"frame-src " + s.origin(id, true) + "; img-src 'self' data:; base-uri 'none'; form-action 'none'; " +
		"frame-ancestors 'none'"
}

func (s *shareRelay) bootstrapPolicy(id string) string {
	return "default-src 'none'; script-src 'self'; frame-ancestors " + s.origin(id, false) +
		"; base-uri 'none'; form-action 'none'"
}

func (s *shareRelay) serveName(w http.ResponseWriter, r *http.Request, name shareName, valid bool) {
	h := w.Header()
	h.Set("Referrer-Policy", "no-referrer")
	h.Set("X-Robots-Tag", "noindex, nofollow")
	h.Set("Cache-Control", "no-store")
	h.Set("X-Content-Type-Options", "nosniff")
	if !valid {
		h.Set("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
		shareRefuse(w, http.StatusNotFound)
		return
	}
	read := r.Method == http.MethodGet || r.Method == http.MethodHead
	if name.page {
		h.Set("Content-Security-Policy", s.bootstrapPolicy(name.id))
		switch {
		case read && r.URL.Path == "/":
			serveShareFile(w, "text/html; charset=utf-8", shareBootstrapPage)
		case read && r.URL.Path == "/sw.js":
			serveShareFile(w, "text/javascript; charset=utf-8", shareServiceWorker)
		case read && r.URL.Path == shareBootstrapPath:
			serveShareFile(w, "text/javascript; charset=utf-8", shareBootstrapScript)
		default:
			// The service worker answers the page's own files.
			shareRefuse(w, http.StatusNotFound)
		}
		return
	}
	h.Set("Content-Security-Policy", s.viewerPolicy(name.id))
	h.Set("X-Frame-Options", "DENY")
	h.Set("Cross-Origin-Opener-Policy", "same-origin")
	switch {
	case read && r.URL.Path == "/":
		serveShareFile(w, "text/html; charset=utf-8", shareViewerPage)
	case read && r.URL.Path == "/viewer.js":
		serveShareFile(w, "text/javascript; charset=utf-8", shareViewerScript)
	case r.Method == http.MethodGet && r.URL.Path == "/bundle":
		s.serveBundle(w, r, name.id)
	default:
		shareRefuse(w, http.StatusNotFound)
	}
}

func serveShareFile(w http.ResponseWriter, media string, body []byte) {
	w.Header().Set("Content-Type", media)
	w.Header().Set("Content-Length", strconv.Itoa(len(body)))
	if strings.HasPrefix(media, "text/javascript") {
		w.Header().Set("Cross-Origin-Resource-Policy", "same-origin")
	}
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(body)
}

var shareStatusText = map[int]string{
	http.StatusNotFound:            "Not found",
	http.StatusGone:                "This link has expired or was revoked",
	http.StatusForbidden:           "Only this link's own page reads its bundle",
	http.StatusTooManyRequests:     "This link has too many visitors right now",
	http.StatusBadGateway:          "The device sharing this link did not answer properly",
	http.StatusServiceUnavailable:  "None of the devices sharing this link is online",
	http.StatusGatewayTimeout:      "The device sharing this link stopped answering",
	http.StatusInternalServerError: "Something went wrong",
}

func shareRefuse(w http.ResponseWriter, status int) {
	text, ok := shareStatusText[status]
	if !ok {
		text = http.StatusText(status)
	}
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	w.Header().Del("Content-Length")
	w.WriteHeader(status)
	_, _ = fmt.Fprintln(w, text)
}

// ── The visitor's side ──

func (s *shareRelay) serveBundle(w http.ResponseWriter, r *http.Request, id string) {
	// Only the viewer reads the bundle: another site cannot make visitors'
	// browsers fetch it. Clients that are not browsers send no such header.
	if site := r.Header.Get("Sec-Fetch-Site"); site != "" && site != "same-origin" {
		shareRefuse(w, http.StatusForbidden)
		return
	}
	w.Header().Set("Cross-Origin-Resource-Policy", "same-origin")
	req, status := s.open(id)
	if req == nil {
		shareRefuse(w, status)
		return
	}
	defer s.finish(req)
	if err := s.send(req.provider, map[string]any{"type": "get", "req": req.num, "link": id}); err != nil {
		shareRefuse(w, http.StatusBadGateway)
		return
	}
	s.stream(w, r, req)
}

// open picks one of the connections that announced the link, at random among
// those with a request to spare, and registers the request on it.
func (s *shareRelay) open(id string) (*shareRequest, int) {
	s.mu.Lock()
	defer s.mu.Unlock()
	announced := s.announced[id]
	if len(announced) == 0 {
		return nil, http.StatusServiceUnavailable
	}
	if s.running[id] >= shareGetsPerLink {
		return nil, http.StatusTooManyRequests
	}
	free := make([]*shareProvider, 0, len(announced))
	for p := range announced {
		if !p.gone && len(p.gets) < shareGetsPerProvider && p.issued < math.MaxUint32 {
			free = append(free, p)
		}
	}
	if len(free) == 0 {
		return nil, http.StatusTooManyRequests
	}
	p := free[rand.IntN(len(free))]
	p.issued++
	req := &shareRequest{
		num: p.issued, link: id, provider: p,
		in: make(chan shareEvent), handled: make(chan struct{}, 1),
		done: make(chan struct{}), failed: make(chan struct{}),
	}
	p.gets[req.num] = req
	s.running[id]++
	return req, 0
}

// finish unregisters a request once its handler returns, and tells the
// device to stop unless it ended the request itself.
func (s *shareRelay) finish(req *shareRequest) {
	s.mu.Lock()
	p := req.provider
	delete(p.gets, req.num)
	if s.running[req.link]--; s.running[req.link] <= 0 {
		delete(s.running, req.link)
	}
	gone := p.gone
	s.mu.Unlock()
	close(req.done)
	if !gone && !req.ended.Load() {
		_ = s.send(p, map[string]any{"type": "cancel", "req": req.num})
	}
}

// stream writes what the device sends for req as the response. Once the
// status is written, a request that cannot finish aborts the response, so
// the visitor's browser sees a cut body, never a short complete one.
func (s *shareRelay) stream(w http.ResponseWriter, r *http.Request, req *shareRequest) {
	stall := time.NewTimer(relayFrameTimeout())
	defer stall.Stop()
	control := http.NewResponseController(w)
	started := false
	stop := func(status int) {
		if started {
			panic(http.ErrAbortHandler)
		}
		shareRefuse(w, status)
	}
	for {
		select {
		case <-r.Context().Done():
			return
		case <-req.failed:
			stop(http.StatusBadGateway)
			return
		case <-stall.C:
			stop(http.StatusGatewayTimeout)
			return
		case event := <-req.in:
			stall.Reset(relayFrameTimeout())
			_ = control.SetWriteDeadline(time.Now().Add(shareWriteTimeout()))
			var err error
			switch {
			case event.status == http.StatusOK:
				w.Header().Set("Content-Type", "application/octet-stream")
				w.Header().Set("Content-Length", strconv.FormatInt(event.size, 10))
				w.WriteHeader(http.StatusOK)
				started = true
				err = control.Flush()
			case event.status != 0:
				shareRefuse(w, event.status)
				req.handled <- struct{}{}
				return
			case event.end:
				req.handled <- struct{}{}
				return
			default:
				if _, err = w.Write(event.data); err == nil {
					err = control.Flush()
				}
			}
			req.handled <- struct{}{}
			if err != nil {
				return
			}
		}
	}
}

// ── The device's side ──

func (s *shareRelay) serveProvider(w http.ResponseWriter, r *http.Request) {
	// Browsers send Origin with every WebSocket and devices send none: no web
	// page, a shared one included, may answer for links.
	if r.Header.Get("Origin") != "" {
		http.Error(w, "a share provider is a device, not a web page", http.StatusForbidden)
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
	conn.SetReadLimit(4 + shareChunkLimit)
	p := &shareProvider{conn: conn, links: make(map[string]struct{}), gets: make(map[uint32]*shareRequest)}
	reason := s.readProvider(p)
	s.dropProvider(p)
	if reason != "" {
		conn.Close(websocket.StatusPolicyViolation, reason)
		return
	}
	conn.Close(websocket.StatusNormalClosure, "")
}

// readProvider reads the device's frames until it leaves, or until a frame
// breaks the protocol: then it returns why.
func (s *shareRelay) readProvider(p *shareProvider) string {
	for {
		kind, data, err := p.conn.Read(context.Background())
		if err != nil {
			return ""
		}
		var problem string
		if kind == websocket.MessageBinary {
			problem = s.data(p, data)
		} else {
			problem = s.command(p, data)
		}
		if problem != "" {
			return problem
		}
	}
}

type shareCommand struct {
	Type   string   `json:"type"`
	Proofs []string `json:"proofs"`
	Req    *uint32  `json:"req"`
	Status int      `json:"status"`
	Size   *int64   `json:"size"`
}

func (s *shareRelay) command(p *shareProvider, data []byte) string {
	var c shareCommand
	if err := json.Unmarshal(data, &c); err != nil {
		return "a text frame is one JSON message"
	}
	switch c.Type {
	case "announce", "withdraw":
		ids, problem := shareLinkIDs(c.Proofs)
		if problem != "" {
			return problem
		}
		if c.Type == "withdraw" {
			s.withdraw(p, ids)
			return ""
		}
		if !s.announce(p, ids) {
			return fmt.Sprintf("a connection announces at most %d links", shareLinksPerConnection)
		}
		return ""
	case "head", "end":
		if c.Req == nil {
			return c.Type + " names its request in req"
		}
		req, sent := s.request(p, *c.Req)
		if !sent {
			return c.Type + " for a request the relay did not send"
		}
		if req == nil || req.stopped {
			return ""
		}
		if c.Type == "head" {
			s.head(req, c)
		} else {
			s.end(req)
		}
		return ""
	}
	return "unknown message type"
}

// shareLinkIDs computes the ids of announced proofs: each exactly 32 bytes in
// base64url without padding, so each proof has one spelling.
func shareLinkIDs(proofs []string) ([]string, string) {
	if len(proofs) > shareLinksPerConnection {
		return nil, fmt.Sprintf("a connection announces at most %d links", shareLinksPerConnection)
	}
	ids := make([]string, 0, len(proofs))
	for _, text := range proofs {
		proof, err := shareProofEncoding.DecodeString(text)
		if len(text) != shareProofText || err != nil || len(proof) != shareProofSize {
			return nil, "a proof is 32 bytes in base64url without padding"
		}
		ids = append(ids, shareLinkID(proof))
	}
	return ids, ""
}

func (s *shareRelay) announce(p *shareProvider, ids []string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	fresh := make(map[string]struct{})
	for _, id := range ids {
		if _, held := p.links[id]; !held {
			fresh[id] = struct{}{}
		}
	}
	if len(p.links)+len(fresh) > shareLinksPerConnection {
		return false
	}
	for id := range fresh {
		p.links[id] = struct{}{}
		if s.announced[id] == nil {
			s.announced[id] = make(map[*shareProvider]struct{})
		}
		s.announced[id][p] = struct{}{}
	}
	return true
}

// withdraw stops new visitors reaching p for ids; requests already running
// go on.
func (s *shareRelay) withdraw(p *shareProvider, ids []string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, id := range ids {
		s.unannounce(p, id)
	}
}

// unannounce runs under s.mu.
func (s *shareRelay) unannounce(p *shareProvider, id string) {
	delete(p.links, id)
	if set := s.announced[id]; set != nil {
		delete(set, p)
		if len(set) == 0 {
			delete(s.announced, id)
		}
	}
}

// dropProvider forgets a connection that left, and ends its requests.
func (s *shareRelay) dropProvider(p *shareProvider) {
	s.mu.Lock()
	p.gone = true
	for id := range p.links {
		s.unannounce(p, id)
	}
	gets := make([]*shareRequest, 0, len(p.gets))
	for _, req := range p.gets {
		gets = append(gets, req)
	}
	s.mu.Unlock()
	for _, req := range gets {
		req.fail()
	}
}

// request finds request num on p: sent is false for a number the relay never
// sent on this connection, and req nil for one that already ended.
func (s *shareRelay) request(p *shareProvider, num uint32) (req *shareRequest, sent bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if num == 0 || num > p.issued {
		return nil, false
	}
	return p.gets[num], true
}

func (s *shareRelay) data(p *shareProvider, data []byte) string {
	if len(data) < 4 {
		return "a binary frame starts with its 4-byte request number"
	}
	req, sent := s.request(p, binary.BigEndian.Uint32(data))
	if !sent {
		return "data for a request the relay did not send"
	}
	if req == nil || req.stopped {
		return ""
	}
	chunk := data[4:]
	if req.size == 0 || req.sent+int64(len(chunk)) > req.size {
		// Data before a 200 head, or past the size the head gave.
		req.abort()
		return ""
	}
	req.sent += int64(len(chunk))
	if len(chunk) > 0 {
		req.deliver(shareEvent{data: chunk})
	}
	return ""
}

func (s *shareRelay) head(req *shareRequest, c shareCommand) {
	if req.headed {
		req.abort()
		return
	}
	req.headed = true
	switch c.Status {
	case http.StatusOK:
		if c.Size == nil || *c.Size < 1 || *c.Size > shareBundleLimit {
			req.abort()
			return
		}
		req.size = *c.Size
		req.deliver(shareEvent{status: http.StatusOK, size: req.size})
	case http.StatusNotFound, http.StatusGone:
		req.stopped = true
		req.ended.Store(true)
		req.deliver(shareEvent{status: c.Status})
	default:
		req.abort()
	}
}

func (s *shareRelay) end(req *shareRequest) {
	req.stopped = true
	req.ended.Store(true)
	if req.size == 0 || req.sent != req.size {
		// Ended before a head, or short of its size: the visitor must not
		// take what came as the whole bundle.
		req.fail()
		return
	}
	req.deliver(shareEvent{end: true})
}

// deliver hands an event to the visitor's handler and waits until it is
// written, or until the handler has returned.
func (req *shareRequest) deliver(event shareEvent) {
	select {
	case req.in <- event:
	case <-req.done:
		return
	}
	select {
	case <-req.handled:
	case <-req.done:
	}
}

// abort ends a request the device broke; the relay cancels it on the device.
// The read loop's alone.
func (req *shareRequest) abort() {
	req.stopped = true
	req.fail()
}

func (req *shareRequest) fail() {
	req.failOnce.Do(func() { close(req.failed) })
}

func (s *shareRelay) send(p *shareProvider, message map[string]any) error {
	data, err := json.Marshal(message)
	if err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(context.Background(), shareWriteTimeout())
	defer cancel()
	return p.conn.Write(ctx, websocket.MessageText, data)
}
