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
//
// The protocol has no flow control, and a connection carries all of a
// device's requests: the relay reads it without waiting for any visitor.
// What a visitor has not taken yet waits in its request's queue, and a
// visitor who falls a queue behind is cut and its request cancelled, so one
// who stops reading cannot hold up the device's other links. The relay pings
// each connection, so a device that sleeps or loses its network stops
// receiving visitors within a ping.

import (
	"context"
	"crypto/sha256"
	_ "embed"
	"encoding/base32"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"log"
	"math"
	"math/rand/v2"
	"net"
	"net/http"
	"net/netip"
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
	shareDeckPath      = "/.imprint/deck.js"
	shareCanvasPath    = "/.imprint/canvas.js"

	shareLinksPerConnection = 1000
	shareGetsPerProvider    = 16
	shareGetsPerLink        = 8
	shareGetsPerAddress     = 32 // a visitor's address, across links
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
	//go:embed share/canvas.js
	shareCanvasScript []byte
	//go:embed share/canvas-view.js
	shareCanvasView []byte
	//go:embed share/deck.js
	shareDeckScript []byte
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
		return "", fmt.Errorf("%q has one label; links live under a domain such as examplelinks.net", raw)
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
	apiHost     string
	viewerHosts []string
	embedded    bool
	host        string // as links carry it, with its port if it has one
	name        string // without the port: what Host headers are matched against
	// Pages on localhost and under .localhost are secure contexts over plain
	// HTTP: only there do links use http (links.py address).
	local bool

	// Bytes waiting for all visitors together, and for one once half of
	// that is held: a request past its limit is cut, and when the pool is
	// full the request furthest behind gives way. Tests lower them, and the
	// ping timing.
	queueLimit, queueAll int64
	pingEvery, pingWait  time.Duration
	queued               atomic.Int64

	// Who may connect to /_share: the holders of the tokens listed in the
	// operator's file, or every device when nil (--public-links-open; ADR
	// 0413).
	access *shareAccess
	// The links the operator took down, or nil (ADR 0414).
	blocks *shareBlocks
	// The instances this relay acts as one with, or nil (ADR 0415).
	cluster *relayCluster

	// Presentations (ADR 0418, relay_present.go): the channels served here,
	// by link id, and the visitors following them. Tests lower the bounds.
	presentVisitors int           // visitors one link takes (--presentation-visitors)
	presentQueue    int64         // bytes one visitor may fall behind
	presentUpstream int64         // bytes held for a link's home on another instance
	presentPlace    time.Duration // how often a presented link's home is checked
	presentPool     *presentPool  // what every Presentation queue here holds
	pmu             sync.Mutex
	channels        map[string]*presentChannel
	presentAll      int
	presentAddrs    map[netip.Addr]int
	homesWatched    bool // watchHomes runs: its waiting visitors' links' homes are checked
	// What visitors' presence holds for presenters (ADR 0425).
	presence presentPresence

	mu        sync.Mutex
	providers map[*shareProvider]struct{}
	announced map[string]map[*shareProvider]struct{}
	running   map[string]int             // link id → requests running
	visitors  map[netip.Addr]int         // visitor address → requests running
	requests  map[*shareRequest]struct{} // every request running

	// Visitor Comments waiting for a device, and each address's allowance
	// (relay_comment.go).
	comments shareComments
}

type shareProvider struct {
	conn *websocket.Conn
	// The listed token the device connected with, on a relay that asks for
	// one: its connection ends when the token leaves the file.
	token shareToken
	// Under shareRelay.mu.
	links  map[string]struct{}
	gets   map[uint32]*shareRequest
	issued uint32 // the last request number sent on this connection
	gone   bool
	// The links it presents, by id: its read loop's alone.
	presents map[string]*presentRoute
	// When the read loop last took a frame: a device sending data is alive,
	// though its pong waits behind that data on a slow uplink.
	heard atomic.Int64
}

// A shareRequest is one visitor's GET /bundle. The provider's read loop
// queues what the device sends for it and never waits for the visitor's
// handler, which writes the queue out at the visitor's pace.
type shareRequest struct {
	num      uint32
	link     string
	visitor  netip.Addr
	provider *shareProvider
	// Closed when the request cannot finish: the device broke it or left,
	// or its visitor fell too far behind. The handler writes out what was
	// queued before, then cuts the response.
	failed   chan struct{}
	failOnce sync.Once
	// The device ended the request itself: no cancel goes back.
	ended atomic.Bool

	qmu    sync.Mutex
	queue  []shareEvent
	closed bool          // the request is over: nothing more is queued
	ready  chan struct{} // something was queued
	held   atomic.Int64  // bytes queued or being written
	// While the handler streams, under qmu: a cut ends its write at once.
	control *http.ResponseController
	behind  atomic.Bool // the visitor fell behind and was cut

	// The read loop's alone.
	headed, stopped bool
	size, sent      int64
}

type shareEvent struct {
	status int // a head
	size   int64
	data   []byte
	held   int64 // the bytes data holds, as charged to the queues
	end    bool
}

type shareName struct {
	action, viewer string // set only after v2 path and Origin validation
	id             string
	page           bool // <id>-p, the page's own origin
}

func newShareRelay(host string) *shareRelay {
	name, _, _ := strings.Cut(host, ":")
	return &shareRelay{
		embedded: true,
		host:     host,
		name:     name,
		local:    name == "localhost" || strings.HasSuffix(name, ".localhost"),
		// While half the pool is free, a request may run as far ahead of its
		// visitor as the pool allows; past that, 4 MiB.
		queueLimit: 4 << 20,
		queueAll:   128 << 20,
		pingEvery:  30 * time.Second,
		pingWait:   10 * time.Second,
		providers:  make(map[*shareProvider]struct{}),
		announced:  make(map[string]map[*shareProvider]struct{}),
		running:    make(map[string]int),
		visitors:   make(map[netip.Addr]int),
		requests:   make(map[*shareRequest]struct{}),

		presentVisitors: presentVisitorsDefault,
		presentQueue:    presentQueueDefault,
		presentUpstream: presentUpstreamDefault,
		presentPlace:    2 * time.Second,
		presentPool:     newPresentPool(presentPoolDefault),
		channels:        make(map[string]*presentChannel),
		presentAddrs:    make(map[netip.Addr]int),
	}
}

// handler serves the share provider path and the share host's names, and
// passes every other request to next, the relay as it is without
// --public-links.
func (s *shareRelay) handler(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if strings.HasPrefix(r.URL.Path, "/api/public-links/") {
			s.visitorAPI(w, r)
			return
		}
		label, _, _ := strings.Cut(strings.ToLower(r.Host), ".")
		if visitorLabel.MatchString(strings.TrimSuffix(label, "-p")) {
			shareRefuse(w, http.StatusNotFound)
			return
		}
		if s.presentPeer(r) {
			s.servePresentPeer(w, r) // a link's home takes a device's stream from another instance
			return
		}
		if strings.EqualFold(r.Header.Get("Upgrade"), "websocket") &&
			(r.URL.Path == shareProviderPath || strings.HasPrefix(r.URL.Path, shareProviderPath+"/")) {
			if r.URL.Path != shareProviderPath || relayFromPeer(r) {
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
		if !s.embedded {
			shareRefuse(w, http.StatusNotFound)
			return
		}
		if c := s.cluster; c != nil && valid && s.routeElsewhere(w, r, c, name) {
			return
		}
		s.serveName(w, r, name, valid)
	})
}

// routeElsewhere sends a request on a link's names to where it is served,
// among several instances (ADR 0415), and says whether it did: every route
// on those names, whatever it is, goes to the link's home, which serves it
// when a device announced the link here or none did anywhere, and otherwise
// forwards it to an instance where one did. A link the block list names is
// served where its visitor arrived, as without instances (ADR 0414).
func (s *shareRelay) routeElsewhere(w http.ResponseWriter, r *http.Request, c *relayCluster, name shareName) bool {
	route := relayRouteOf(r)
	if route == relayRouteHolder || s.takenDown(name.id) {
		return false
	}
	if !name.page && (name.action == "present" || r.URL.Path == presentPath) {
		// A Presentation's visitors meet at the link's home, wherever the
		// device presenting it is connected.
		if home := c.linkHome(name.id); route == "" && home != "" {
			c.forward(w, r, &relayForwarding{addr: home, route: relayRouteHome, client: relayClientAddress(r),
				fallback: func(w http.ResponseWriter, r *http.Request, unreachable bool) {
					// A home that cannot be reached is left out: the next
					// in line, maybe this one, takes the visitor. A visitor
					// is never served where its link is not at home, where
					// no Presentation would reach it.
					if unreachable && s.routeElsewhere(w, r, c, name) {
						return
					}
					if c.linkHome(name.id) != "" {
						if name.viewer != "" {
							visitorHeaders(w, name.viewer)
						}
						http.Error(w, "this link's relay instance cannot be reached now", http.StatusServiceUnavailable)
						return
					}
					s.serveVisitor(w, r, name)
				}})
			return true
		}
		return false
	}
	// When an instance cannot be reached, it is left out and the next in
	// line is tried; anything else is served here.
	again := func(w http.ResponseWriter, r *http.Request, unreachable bool) {
		if unreachable && s.routeElsewhere(w, r, c, name) {
			return
		}
		s.serveVisitor(w, r, name)
	}
	client := relayClientAddress(r)
	if route == "" {
		if home := c.linkHome(name.id); home != "" {
			c.forward(w, r, &relayForwarding{addr: home, route: relayRouteHome, client: client, fallback: again})
			return true
		}
	}
	if s.announces(name.id) {
		return false
	}
	holder := c.linkHolder(name.id)
	if holder == "" {
		return false
	}
	c.forward(w, r, &relayForwarding{addr: holder, route: relayRouteHolder, client: client, fallback: again})
	return true
}

// clusterChanged tells the instances this relay acts as one with that the
// links announced here changed.
func (s *shareRelay) clusterChanged() {
	if s.cluster != nil {
		s.cluster.changed()
	}
}

// announces says whether a device connected here announced link id.
func (s *shareRelay) announces(id string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.announced[id]) > 0
}

// announcedLinks is every link a device connected here announced.
func (s *shareRelay) announcedLinks() []string {
	s.mu.Lock()
	defer s.mu.Unlock()
	ids := make([]string, 0, len(s.announced))
	for id := range s.announced {
		ids = append(ids, id)
	}
	return ids
}

// nameOf reads the Host header: share is whether it is a link's name, one
// label under the share host that is a link id, alone (the viewer) or with
// -p (the page); valid whether the link's pages can use it. Every other name
// is the relay's own and keeps its page, /health and the sync rooms: the
// share host itself and any other name under it, such as sync.<share host>,
// so one domain can carry the relay and its links. The port is not
// compared: a proxy in front of the relay may pass it on or not.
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
	id, page := strings.CutSuffix(label, "-p")
	if !shareIDPattern.MatchString(id) {
		return shareName{}, false, false
	}
	// A trailing dot names another origin than the one the link's pages
	// expect each other at.
	if fqdn {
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
	// no-transform: a CDN in front of the share host, such as Cloudflare's
	// proxy, then leaves the scripts the policies pin as they are.
	h.Set("Cache-Control", "no-store, no-transform")
	h.Set("X-Content-Type-Options", "nosniff")
	if !valid {
		h.Set("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
		shareRefuse(w, http.StatusNotFound)
		return
	}
	read := r.Method == http.MethodGet || r.Method == http.MethodHead
	if name.page {
		h.Set("Content-Security-Policy", s.bootstrapPolicy(name.id))
		if read && s.serveReplica(w, r.URL.Path, name.id) {
			return
		}
		switch {
		case read && r.URL.Path == "/":
			serveShareFile(w, "text/html; charset=utf-8", shareBootstrapPage)
		case read && r.URL.Path == "/sw.js":
			serveShareFile(w, "text/javascript; charset=utf-8", shareServiceWorker)
		case read && r.URL.Path == shareCanvasPath:
			serveShareFile(w, "text/javascript; charset=utf-8", shareCanvasScript)
		case read && r.URL.Path == shareDeckPath:
			serveShareFile(w, "text/javascript; charset=utf-8", shareDeckScript)
		case read && r.URL.Path == shareBootstrapPath:
			serveShareFile(w, "text/javascript; charset=utf-8", shareBootstrapScript)
		case read && r.URL.Path == sharePinPath: // the pin tool the bootstrap adds (relay_comment.go)
			serveShareFile(w, "text/javascript; charset=utf-8", sharePinScript)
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
		serveShareFile(w, "text/html; charset=utf-8", embeddedPreview(r))
	case read && r.URL.Path == "/canvas-view.js":
		serveShareFile(w, "text/javascript; charset=utf-8", shareCanvasView)
	case read && r.URL.Path == "/viewer.js":
		serveShareFile(w, "text/javascript; charset=utf-8", shareViewerScript)
	case read && r.URL.Path == shareViewerPresentScript:
		serveShareFile(w, "text/javascript; charset=utf-8", sharePresentScript)
	// Visitor Comments (relay_comment.go): the viewer's Comment tool, and where it posts.
	case read && r.URL.Path == shareCommentScriptPath:
		serveShareFile(w, "text/javascript; charset=utf-8", shareCommentScript)
	case r.Method == http.MethodPost && r.URL.Path == shareCommentPath:
		s.serveComment(w, r, name.id, false)
	case r.Method == http.MethodGet && r.URL.Path == "/bundle":
		s.serveBundle(w, r, name.id, false)
	case r.URL.Path == presentPath:
		s.servePresent(w, r, name.id, "")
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

func (s *shareRelay) serveBundle(w http.ResponseWriter, r *http.Request, id string, external bool) {
	// Only the viewer reads the bundle: another site cannot make visitors'
	// browsers fetch it. Clients that are not browsers send no such header.
	if site := r.Header.Get("Sec-Fetch-Site"); !external && site != "" && site != "same-origin" {
		shareRefuse(w, http.StatusForbidden)
		return
	}
	if !external {
		w.Header().Set("Cross-Origin-Resource-Policy", "same-origin")
	}
	if s.takenDown(id) {
		refuseTakenDown(w)
		return
	}
	req, status := s.open(id, relayClientAddress(r))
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
func (s *shareRelay) open(id string, visitor netip.Addr) (*shareRequest, int) {
	s.mu.Lock()
	defer s.mu.Unlock()
	announced := s.announced[id]
	if len(announced) == 0 {
		return nil, http.StatusServiceUnavailable
	}
	if s.running[id] >= shareGetsPerLink || s.visitors[visitor] >= shareGetsPerAddress {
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
		num: p.issued, link: id, visitor: visitor, provider: p,
		failed: make(chan struct{}), ready: make(chan struct{}, 1),
	}
	p.gets[req.num] = req
	s.running[id]++
	s.visitors[visitor]++
	s.requests[req] = struct{}{}
	return req, 0
}

// finish unregisters a request once its handler returns, drops what it had
// queued, and tells the device to stop unless it ended the request itself.
func (s *shareRelay) finish(req *shareRequest) {
	s.mu.Lock()
	p := req.provider
	delete(p.gets, req.num)
	if s.running[req.link]--; s.running[req.link] <= 0 {
		delete(s.running, req.link)
	}
	if s.visitors[req.visitor]--; s.visitors[req.visitor] <= 0 {
		delete(s.visitors, req.visitor)
	}
	delete(s.requests, req)
	gone := p.gone
	s.mu.Unlock()
	s.drop(req, false)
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
	req.qmu.Lock()
	req.control = control
	req.qmu.Unlock()
	defer func() {
		req.qmu.Lock()
		req.control = nil
		req.qmu.Unlock()
	}()
	started := false
	for {
		event, ok := s.take(req)
		if !ok {
			select {
			case <-r.Context().Done():
				return
			case <-req.failed:
				if started {
					panic(http.ErrAbortHandler)
				}
				shareRefuse(w, http.StatusBadGateway)
				return
			case <-stall.C:
				if started {
					panic(http.ErrAbortHandler)
				}
				shareRefuse(w, http.StatusGatewayTimeout)
				return
			case <-req.ready:
			}
			continue
		}
		stall.Reset(relayFrameTimeout())
		more, err := s.write(w, control, req, event)
		started = started || event.status == http.StatusOK
		if !more || err != nil {
			return
		}
	}
}

// write writes one event for the visitor, within the time a visitor has to
// take it, and gives back the bytes it held. more is false once the response
// is complete.
func (s *shareRelay) write(w http.ResponseWriter, control *http.ResponseController, req *shareRequest, event shareEvent) (more bool, err error) {
	defer s.release(req, event.held)
	_ = control.SetWriteDeadline(time.Now().Add(shareWriteTimeout()))
	if req.behind.Load() {
		// Cut meanwhile (drop): this write must not wait out the deadline.
		_ = control.SetWriteDeadline(time.Now())
	}
	switch {
	case event.status == http.StatusOK:
		w.Header().Set("Content-Type", "application/octet-stream")
		w.Header().Set("Content-Length", strconv.FormatInt(event.size, 10))
		w.WriteHeader(http.StatusOK)
		return true, control.Flush()
	case event.status != 0:
		shareRefuse(w, event.status)
		return false, nil
	case event.end:
		return false, nil
	}
	if _, err = w.Write(event.data); err != nil {
		return false, err
	}
	return true, control.Flush()
}

// ── A request's queue ──

// enqueue hands an event to the visitor's handler without waiting for it.
// A request whose visitor is a queue behind is cut, rather than holding up
// the device's other requests: the protocol has no way to slow one down.
// The read loop's alone.
func (s *shareRelay) enqueue(req *shareRequest, event shareEvent) {
	if req.behind.Load() {
		// Cut already, by another request's charge: what still comes for it
		// must not make room by cutting anyone else.
		req.stopped = true
		return
	}
	if event.data != nil {
		// What the frame's buffer holds, not only its length.
		event.held = int64(cap(event.data))
	}
	// A visitor slower than the device may fall as far behind as its bundle
	// needs while the shared pool has room; once half of it is held, only
	// queueLimit, and the pool's own bound cuts the request furthest behind.
	limit := s.queueAll
	if s.queued.Load() >= s.queueAll/2 {
		limit = s.queueLimit
	}
	if req.held.Load()+event.held > limit || !s.charge(req, event.held) {
		req.stopped = true
		s.cut(req)
		return
	}
	req.qmu.Lock()
	if req.closed {
		req.qmu.Unlock()
		s.queued.Add(-event.held)
		return
	}
	req.held.Add(event.held)
	req.queue = append(req.queue, event)
	req.qmu.Unlock()
	select {
	case req.ready <- struct{}{}:
	default:
	}
}

// charge counts n more waiting bytes against the shared limit. When it is
// full, the request furthest behind, if it is further behind than req would
// be, is cut to make room: a visitor who keeps up never waits on one who
// does not.
func (s *shareRelay) charge(req *shareRequest, n int64) bool {
	if n == 0 {
		return true
	}
	if s.queued.Add(n) <= s.queueAll {
		return true
	}
	s.queued.Add(-n)
	victim := s.furthestBehind()
	if victim == nil || victim == req || victim.held.Load() <= req.held.Load()+n {
		return false
	}
	s.cut(victim)
	if s.queued.Add(n) <= s.queueAll {
		return true
	}
	s.queued.Add(-n)
	return false
}

// furthestBehind is the running request with the most bytes waiting, among
// those whose queue is still open: a cut request holds only what it is
// writing, which no cut lets go of sooner.
func (s *shareRelay) furthestBehind() *shareRequest {
	s.mu.Lock()
	defer s.mu.Unlock()
	var found *shareRequest
	for req := range s.requests {
		req.qmu.Lock()
		open := !req.closed
		req.qmu.Unlock()
		if open && (found == nil || req.held.Load() > found.held.Load()) {
			found = req
		}
	}
	return found
}

// take is the handler's next event, if one is queued.
func (s *shareRelay) take(req *shareRequest) (shareEvent, bool) {
	req.qmu.Lock()
	defer req.qmu.Unlock()
	if len(req.queue) == 0 {
		return shareEvent{}, false
	}
	event := req.queue[0]
	req.queue[0] = shareEvent{}
	req.queue = req.queue[1:]
	return event, true
}

func (s *shareRelay) release(req *shareRequest, n int64) {
	if n > 0 {
		req.held.Add(-n)
		s.queued.Add(-n)
	}
}

// drop ends req's queue: what waits in it is let go, and nothing more joins.
// A visitor who fell behind also has its write ended, so its handler returns
// and frees its place, and the device hears the cancel, at once rather than
// when the write times out.
func (s *shareRelay) drop(req *shareRequest, behind bool) {
	req.qmu.Lock()
	var n int64
	for _, event := range req.queue {
		n += event.held
	}
	req.queue, req.closed = nil, true
	if behind {
		req.behind.Store(true)
		if req.control != nil {
			_ = req.control.SetWriteDeadline(time.Now())
		}
	}
	req.qmu.Unlock()
	s.release(req, n)
}

// fail ends a request that cannot finish: its visitor gets what was queued,
// then a cut response, or 502 before the status.
func (s *shareRelay) fail(req *shareRequest) {
	req.failOnce.Do(func() { close(req.failed) })
}

// cut ends a request whose visitor fell behind, and lets go of what it had
// queued; the relay cancels it on the device.
func (s *shareRelay) cut(req *shareRequest) {
	s.fail(req)
	s.drop(req, true)
}

// ── The device's side ──

func (s *shareRelay) serveProvider(w http.ResponseWriter, r *http.Request) {
	// Browsers send Origin with every WebSocket and devices send none: no web
	// page, a shared one included, may answer for links.
	if r.Header.Get("Origin") != "" {
		http.Error(w, "a share provider is a device, not a web page", http.StatusForbidden)
		return
	}
	token, admitted := s.admit(w, r)
	if !admitted {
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
	// A binary frame carries 64 KiB of a bundle; a Presentation's frame up to
	// 1 MiB of sealed text.
	conn.SetReadLimit(max(4+shareChunkLimit, presentMessageLimit))
	// A drain closes it with 1012, and the device connects again at once.
	defer relayUntrack(relayTrack(conn, nil))
	p := &shareProvider{conn: conn, token: token, links: make(map[string]struct{}), gets: make(map[uint32]*shareRequest),
		presents: make(map[string]*presentRoute)}
	if !s.join(p) {
		s.dropProvider(p)
		conn.Close(websocket.StatusPolicyViolation, shareTokenWithdrawn)
		return
	}
	alive, stop := context.WithCancel(context.Background())
	go s.keepAlive(alive, p)
	reason := s.readProvider(p)
	stop()
	s.dropProvider(p)
	if reason != "" {
		conn.Close(websocket.StatusPolicyViolation, reason)
		return
	}
	conn.Close(websocket.StatusNormalClosure, "")
}

// shareTokenWithdrawn is why a connection whose token left the file ends.
const shareTokenWithdrawn = "the relay's operator withdrew this share token"

// admit lets a device connect when the relay is open or the upgrade carries
// a listed token; otherwise it answers 401 (ADR 0413). The file is read
// again first if it changed, so a token just listed works at once.
func (s *shareRelay) admit(w http.ResponseWriter, r *http.Request) (shareToken, bool) {
	if s.access == nil {
		return shareToken{}, true
	}
	s.refreshTokens()
	token, err := s.access.admit(r.Header.Get("Authorization"))
	if err == nil {
		return token, true
	}
	if err == errShareTokenRefused {
		w.Header().Set("WWW-Authenticate", `Bearer error="invalid_token"`)
		http.Error(w, "this relay does not list that share token", http.StatusUnauthorized)
		return shareToken{}, false
	}
	w.Header().Set("WWW-Authenticate", "Bearer")
	http.Error(w, "this relay shares Public links only for holders of its operator's share tokens", http.StatusUnauthorized)
	return shareToken{}, false
}

// join records a connection, so a reread that drops its token can close it.
// A token dropped between admit and join is seen here, after the provider
// is recorded, or by that reread, which looks at the providers after it.
func (s *shareRelay) join(p *shareProvider) bool {
	s.mu.Lock()
	s.providers[p] = struct{}{}
	s.mu.Unlock()
	return s.access == nil || s.access.holds(p.token.digest)
}

// refreshTokens reads the tokens file again if it changed, and closes the
// connections whose token it no longer lists.
func (s *shareRelay) refreshTokens() {
	if s.access == nil || !s.access.refresh() {
		return
	}
	s.mu.Lock()
	var withdrawn []*shareProvider
	for p := range s.providers {
		if !s.access.holds(p.token.digest) {
			withdrawn = append(withdrawn, p)
		}
	}
	s.mu.Unlock()
	for _, p := range withdrawn {
		log.Printf("share tokens: closing a connection of %s, whose token left the file", p.token.label)
		go p.conn.Close(websocket.StatusPolicyViolation, shareTokenWithdrawn)
	}
}

// accessMode is what /health reports as public_links_access.
func (s *shareRelay) accessMode() string {
	if s.access == nil {
		return "open"
	}
	return "token"
}

// keepAlive pings the device's connection. A device that sleeps or lost its
// network answers no ping and sends nothing else, and its connection is
// closed, so its links go to devices that answer, or answer 503, instead of
// stalling visitors. A frame of any kind counts as an answer: a busy device's
// pong may wait behind the data it sends. The read loop, which never waits
// for a visitor, takes the pongs.
func (s *shareRelay) keepAlive(alive context.Context, p *shareProvider) {
	tick := time.NewTicker(s.pingEvery)
	defer tick.Stop()
	for {
		select {
		case <-alive.Done():
			return
		case <-tick.C:
		}
		sent := time.Now().UnixNano()
		ctx, cancel := context.WithTimeout(alive, s.pingWait)
		err := p.conn.Ping(ctx)
		cancel()
		if alive.Err() != nil {
			return
		}
		if err != nil && p.heard.Load() < sent {
			p.conn.CloseNow()
			return
		}
	}
}

// readProvider reads the device's frames until it leaves, or until a frame
// breaks the protocol: then it returns why.
func (s *shareRelay) readProvider(p *shareProvider) string {
	for {
		kind, data, err := p.conn.Read(context.Background())
		if err != nil {
			return ""
		}
		p.heard.Store(time.Now().UnixNano())
		var problem string
		if kind == websocket.MessageBinary && len(data) > 4+shareChunkLimit {
			// The read limit is a Presentation's text frame (relay_present.go).
			p.conn.Close(websocket.StatusMessageTooBig, "a binary frame carries at most 64 KiB")
			return ""
		}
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
	// A Presentation's (relay_present.go).
	Link   string `json:"link"`
	Key    bool   `json:"key"`
	More   bool   `json:"more"`
	Data   string `json:"data"`
	Reason string `json:"reason"`
}

func (s *shareRelay) command(p *shareProvider, data []byte) string {
	var c shareCommand
	// A Comment's answer names its status in words, which shareCommand
	// cannot hold: the type is still read, and commented reads the rest.
	if err := json.Unmarshal(data, &c); err != nil && c.Type != "commented" {
		return "a text frame is one JSON message"
	}
	switch c.Type {
	case "commented":
		return s.commented(p, data) // relay_comment.go
	case "announce", "withdraw":
		ids, problem := shareLinkIDs(c.Proofs)
		if problem != "" {
			return problem
		}
		// Among several instances, the links' homes learn where they are.
		defer s.clusterChanged()
		if c.Type == "withdraw" {
			s.withdraw(p, ids)
			for _, id := range ids {
				s.stopRoute(p, id, presentLinkEnded)
			}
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
	case "present", "frame", "stop":
		return s.presentCommand(p, c)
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
	delete(s.providers, p)
	s.dropComments(p) // its visitors' Comments were not delivered (relay_comment.go)
	links := len(p.links)
	for id := range p.links {
		s.unannounce(p, id)
	}
	gets := make([]*shareRequest, 0, len(p.gets))
	for _, req := range p.gets {
		gets = append(gets, req)
	}
	s.mu.Unlock()
	s.stopRoutes(p, presentPresenterGone)
	if links > 0 {
		s.clusterChanged()
	}
	for _, req := range gets {
		// A request the device ended is written out whole.
		if !req.ended.Load() {
			s.fail(req)
		}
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
		s.abort(req)
		return ""
	}
	req.sent += int64(len(chunk))
	if len(chunk) > 0 {
		s.enqueue(req, shareEvent{data: chunk})
	}
	return ""
}

func (s *shareRelay) head(req *shareRequest, c shareCommand) {
	if req.headed {
		s.abort(req)
		return
	}
	req.headed = true
	switch c.Status {
	case http.StatusOK:
		if c.Size == nil || *c.Size < 1 || *c.Size > shareBundleLimit {
			s.abort(req)
			return
		}
		req.size = *c.Size
		s.enqueue(req, shareEvent{status: http.StatusOK, size: req.size})
	case http.StatusNotFound, http.StatusGone:
		req.stopped = true
		req.ended.Store(true)
		s.enqueue(req, shareEvent{status: c.Status})
	default:
		s.abort(req)
	}
}

func (s *shareRelay) end(req *shareRequest) {
	req.stopped = true
	req.ended.Store(true)
	if req.size == 0 || req.sent != req.size {
		// Ended before a head, or short of its size: the visitor must not
		// take what came as the whole bundle.
		s.fail(req)
		return
	}
	s.enqueue(req, shareEvent{end: true})
}

// abort ends a request the device broke; the relay cancels it on the device.
// The read loop's alone.
func (s *shareRelay) abort(req *shareRequest) {
	req.stopped = true
	s.fail(req)
}

func (s *shareRelay) send(p *shareProvider, message map[string]any) error {
	data, err := json.Marshal(message)
	if err != nil {
		return err
	}
	return s.sendRaw(p, data)
}

func (s *shareRelay) sendRaw(p *shareProvider, data []byte) error {
	ctx, cancel := context.WithTimeout(context.Background(), shareWriteTimeout())
	defer cancel()
	return p.conn.Write(ctx, websocket.MessageText, data)
}
