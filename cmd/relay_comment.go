package cmd

// Visitor Comments through a Public link (ADR 0417; the contract is
// docs/public-link-channels.md). A visitor's viewer seals one Comment under a
// key derived from the link's key and POSTs it, as base64url text without
// padding, to /.imprint/comment on the link's own address. The relay passes
// it to one of the devices that announced the link, over that device's
// /_share connection:
//
//	relay → device  {"type":"comment","req":N,"link":"<id>","data":"<sealed Comment>"}
//	device → relay  {"type":"commented","req":N,"status":"accepted"|"refused","reason":"…"}
//
// N is numbered with the connection's gets. The visitor gets the device's
// word: 200 {"status":"accepted"}, or 422 {"status":"refused","reason":"…"}.
// Otherwise the Comment was not delivered: 503 when no device announced the
// link, 504 when the device did not answer in time, 502 when it left first,
// 410 for a link the operator took down, 429 past an address's allowance or
// a link's Comments waiting at once, 413 past the size cap, 400 for a body
// that is not sealed text, and 403 for a request from another site.
//
// The relay cannot read a Comment, keeps none, and forgets the request once
// it is answered. Among several instances (ADR 0415) the request goes where
// the link is served, as /bundle does.
//
// The viewer's Comment tool (share/comment.js) runs beside the viewer, and
// the pin tool (share/pin.js, a byte-for-byte copy of
// imprint/artifacts/pin.js) on the page's origin, where the bootstrap adds it
// to the Version's entry page.

import (
	_ "embed"
	"encoding/json"
	"errors"
	"io"
	"math"
	"math/rand/v2"
	"net/http"
	"net/netip"
	"strconv"
	"sync"
	"time"
)

const (
	shareCommentPath       = "/.imprint/comment"
	shareCommentScriptPath = "/comment.js"
	sharePinPath           = "/.imprint/pin.js"

	// The sealed text a visitor may post: a Comment's 2,000 characters, its
	// name and spot, sealed and in base64url, fit with room to spare.
	shareCommentLimit = 16 << 10
	// The nonce and the tag, and at least one byte of JSON.
	shareCommentSealedMinimum = 12 + 16 + 1
	// Comments of one link waiting for a device's answer at once.
	shareCommentsPerLink = 16
	// A device's refusal is a sentence for the visitor.
	shareCommentReasonLimit = 500

	// A visitor address may post this many Comments at once, and one more
	// every shareCommentRefill: a person writing several in a row is never
	// stopped, a script is slowed to a trickle the device can refuse.
	shareCommentBurst  = 20
	shareCommentRefill = 3 * time.Second
	// How long a device has to answer: it opens the Comment and stores it.
	shareCommentWait = 20 * time.Second
	// Addresses whose allowance is kept before full ones are let go.
	shareCommentAddresses = 4096
)

var (
	//go:embed share/comment.js
	shareCommentScript []byte
	//go:embed share/pin.js
	sharePinScript []byte
)

// shareComments is a relay's visitor Comments: those waiting for a device,
// and each visitor address's allowance. Its zero value is ready.
type shareComments struct {
	// Under shareRelay.mu: each waiting Comment's answer, by the connection
	// it was sent on and its request number, and how many wait per link.
	waiting map[*shareProvider]map[uint32]chan shareCommentAnswer
	links   map[string]int

	// A token bucket per visitor address, under its own lock.
	mu      sync.Mutex
	buckets map[netip.Addr]*shareCommentBucket
	pruned  time.Time

	// Tests lower these; zero means the default.
	wait   time.Duration
	burst  int
	refill time.Duration
}

type shareCommentBucket struct {
	tokens float64
	at     time.Time
}

// shareCommentAnswer is a device's commented frame.
type shareCommentAnswer struct {
	Type   string  `json:"type"`
	Req    *uint32 `json:"req"`
	Status string  `json:"status"`
	Reason string  `json:"reason"`
}

func (c *shareComments) limits() (wait time.Duration, burst float64, refill time.Duration) {
	wait, burst, refill = shareCommentWait, shareCommentBurst, shareCommentRefill
	if c.wait > 0 {
		wait = c.wait
	}
	if c.burst > 0 {
		burst = float64(c.burst)
	}
	if c.refill > 0 {
		refill = c.refill
	}
	return wait, burst, refill
}

// allow takes one Comment from addr's allowance, if it has one left.
func (c *shareComments) allow(addr netip.Addr, now time.Time) bool {
	_, burst, refill := c.limits()
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.buckets == nil {
		c.buckets = make(map[netip.Addr]*shareCommentBucket)
	}
	b := c.buckets[addr]
	if b == nil {
		if len(c.buckets) >= shareCommentAddresses && now.Sub(c.pruned) >= refill {
			c.pruneLocked(now, burst, refill)
		}
		b = &shareCommentBucket{tokens: burst, at: now}
		c.buckets[addr] = b
	} else {
		b.tokens = min(burst, b.tokens+float64(now.Sub(b.at))/float64(refill))
		b.at = now
	}
	if b.tokens < 1 {
		return false
	}
	b.tokens--
	return true
}

// pruneLocked lets go of the allowances that have refilled: such an address
// starts afresh as it would with its bucket kept.
func (c *shareComments) pruneLocked(now time.Time, burst float64, refill time.Duration) {
	c.pruned = now
	for addr, b := range c.buckets {
		if b.tokens+float64(now.Sub(b.at))/float64(refill) >= burst {
			delete(c.buckets, addr)
		}
	}
}

// serveComment passes one visitor's sealed Comment to a device that announced
// the link, and the device's answer back.
func (s *shareRelay) serveComment(w http.ResponseWriter, r *http.Request, id string, external bool) {
	// Only the link's own viewer posts its Comments: another site cannot have
	// a visitor's browser post for it. Clients that are not browsers send no
	// such header, and cannot seal a Comment without the link's key.
	if site := r.Header.Get("Sec-Fetch-Site"); !external && site != "" && site != "same-origin" {
		refuseComment(w, http.StatusForbidden)
		return
	}
	if !external {
		w.Header().Set("Cross-Origin-Resource-Policy", "same-origin")
	}
	if s.takenDown(id) {
		refuseTakenDown(w)
		return
	}
	if !s.comments.allow(relayClientAddress(r), time.Now()) {
		refuseComment(w, http.StatusTooManyRequests)
		return
	}
	sealed, status := readShareComment(w, r)
	if status != 0 {
		refuseComment(w, status)
		return
	}
	p, num, answer, status := s.openComment(id)
	if p == nil {
		refuseComment(w, status)
		return
	}
	defer s.closeComment(p, num, id)
	if err := s.send(p, map[string]any{"type": "comment", "req": num, "link": id, "data": sealed}); err != nil {
		refuseComment(w, http.StatusBadGateway)
		return
	}
	wait, _, _ := s.comments.limits()
	timer := time.NewTimer(wait)
	defer timer.Stop()
	select {
	case <-r.Context().Done():
	case <-timer.C:
		refuseComment(w, http.StatusGatewayTimeout)
	case got, ok := <-answer:
		if !ok {
			refuseComment(w, http.StatusBadGateway) // the device left before it answered
			return
		}
		writeCommentAnswer(w, got)
	}
}

// readShareComment reads the body: base64url text without padding of at
// least a nonce, a tag and a byte, and at most shareCommentLimit long.
func readShareComment(w http.ResponseWriter, r *http.Request) (string, int) {
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, shareCommentLimit))
	var tooLarge *http.MaxBytesError
	if errors.As(err, &tooLarge) {
		return "", http.StatusRequestEntityTooLarge
	}
	if err != nil {
		return "", http.StatusBadRequest
	}
	// The decoder skips line breaks: the text must be the alphabet alone.
	for _, b := range body {
		if !('A' <= b && b <= 'Z' || 'a' <= b && b <= 'z' || '0' <= b && b <= '9' || b == '-' || b == '_') {
			return "", http.StatusBadRequest
		}
	}
	sealed, err := shareProofEncoding.DecodeString(string(body))
	if err != nil || len(sealed) < shareCommentSealedMinimum {
		return "", http.StatusBadRequest
	}
	return string(body), 0
}

// openComment picks one of the connections that announced the link, at
// random, and registers a Comment waiting for its answer.
func (s *shareRelay) openComment(id string) (*shareProvider, uint32, chan shareCommentAnswer, int) {
	s.mu.Lock()
	defer s.mu.Unlock()
	announced := s.announced[id]
	if len(announced) == 0 {
		return nil, 0, nil, http.StatusServiceUnavailable
	}
	c := &s.comments
	if c.links[id] >= shareCommentsPerLink {
		return nil, 0, nil, http.StatusTooManyRequests
	}
	free := make([]*shareProvider, 0, len(announced))
	for p := range announced {
		if !p.gone && p.issued < math.MaxUint32 {
			free = append(free, p)
		}
	}
	if len(free) == 0 {
		return nil, 0, nil, http.StatusServiceUnavailable
	}
	p := free[rand.IntN(len(free))]
	p.issued++
	answer := make(chan shareCommentAnswer, 1)
	if c.waiting == nil {
		c.waiting = make(map[*shareProvider]map[uint32]chan shareCommentAnswer)
		c.links = make(map[string]int)
	}
	if c.waiting[p] == nil {
		c.waiting[p] = make(map[uint32]chan shareCommentAnswer)
	}
	c.waiting[p][p.issued] = answer
	c.links[id]++
	return p, p.issued, answer, 0
}

// closeComment forgets a Comment once its visitor's request ends: an answer
// that comes later is ignored.
func (s *shareRelay) closeComment(p *shareProvider, num uint32, id string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	c := &s.comments
	if waiting := c.waiting[p]; waiting != nil {
		delete(waiting, num)
		if len(waiting) == 0 {
			delete(c.waiting, p)
		}
	}
	if c.links[id]--; c.links[id] <= 0 {
		delete(c.links, id)
	}
}

// dropComments ends the Comments waiting on a connection that left: their
// visitors hear they were not delivered. Under s.mu.
func (s *shareRelay) dropComments(p *shareProvider) {
	for _, answer := range s.comments.waiting[p] {
		close(answer)
	}
	delete(s.comments.waiting, p)
}

// commented takes a device's answer to a Comment. Its status is a word,
// which shareCommand's number does not hold, so it is read here whole. A
// frame that breaks the protocol ends the connection, as in command.
func (s *shareRelay) commented(p *shareProvider, data []byte) string {
	var a shareCommentAnswer
	if err := json.Unmarshal(data, &a); err != nil {
		return "a text frame is one JSON message"
	}
	if a.Req == nil {
		return "commented names its request in req"
	}
	if a.Status != "accepted" && a.Status != "refused" {
		return `commented's status is "accepted" or "refused"`
	}
	if len(a.Reason) > shareCommentReasonLimit {
		return "a refusal's reason is at most " + strconv.Itoa(shareCommentReasonLimit) + " bytes"
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if *a.Req == 0 || *a.Req > p.issued {
		return "commented for a request the relay did not send"
	}
	answer := s.comments.waiting[p][*a.Req]
	if answer == nil {
		return "" // its visitor left or gave up, or it is no Comment
	}
	delete(s.comments.waiting[p], *a.Req)
	answer <- a
	return ""
}

func writeCommentAnswer(w http.ResponseWriter, a shareCommentAnswer) {
	out := map[string]string{"status": a.Status}
	status := http.StatusOK
	if a.Status == "refused" {
		out["reason"] = a.Reason
		status = http.StatusUnprocessableEntity
	}
	body, _ := json.Marshal(out)
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Content-Length", strconv.Itoa(len(body)))
	w.WriteHeader(status)
	_, _ = w.Write(body)
}

var shareCommentStatusText = map[int]string{
	http.StatusForbidden:             "Only this link's own page sends its Comments",
	http.StatusTooManyRequests:       "Too many Comments from here right now; try again in a minute",
	http.StatusRequestEntityTooLarge: "This Comment is too long to send",
	http.StatusBadRequest:            "This is not a sealed Comment",
}

// refuseComment answers a Comment the relay did not deliver.
func refuseComment(w http.ResponseWriter, status int) {
	text, ok := shareCommentStatusText[status]
	if !ok {
		shareRefuse(w, status)
		return
	}
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	w.Header().Del("Content-Length")
	w.WriteHeader(status)
	_, _ = io.WriteString(w, text+"\n")
}
