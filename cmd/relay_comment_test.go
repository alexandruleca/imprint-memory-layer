package cmd

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"net/netip"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/hunter/imprint/internal/testtime"
	"nhooyr.io/websocket"
)

// sealedComment is what a viewer posts: base64url text of n random bytes,
// which the relay cannot tell from a sealed Comment.
func sealedComment(n int) string {
	data := make([]byte, n)
	_, _ = rand.Read(data)
	return base64.RawURLEncoding.EncodeToString(data)
}

type commentFrame struct {
	Type string `json:"type"`
	Req  uint32 `json:"req"`
	Link string `json:"link"`
	Data string `json:"data"`
}

// comment reads the relay's next frame, which must be a visitor's Comment.
func (p *testProvider) comment() commentFrame {
	p.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	kind, data, err := p.conn.Read(ctx)
	if err != nil {
		p.t.Fatalf("provider read: %v", err)
	}
	var m commentFrame
	if kind != websocket.MessageText || json.Unmarshal(data, &m) != nil || m.Type != "comment" {
		p.t.Fatalf("the relay sent %v %q, want a comment", kind, data)
	}
	var keys map[string]any
	_ = json.Unmarshal(data, &keys)
	if len(keys) != 4 {
		p.t.Fatalf("a comment frame is type, req, link and data: %s", data)
	}
	return m
}

func (p *testProvider) answerComment(req uint32, status, reason string) {
	p.t.Helper()
	answer := map[string]any{"type": "commented", "req": req, "status": status}
	if reason != "" {
		answer["reason"] = reason
	}
	p.send(answer)
}

// postComment is a visitor's POST of body to the link's address; the result
// arrives once the relay answers.
func (st *shareTest) postComment(ctx context.Context, id, body string, header http.Header) <-chan visitResult {
	out := make(chan visitResult, 1)
	go func() {
		req, _ := http.NewRequestWithContext(ctx, http.MethodPost, st.srv.URL+shareCommentPath, strings.NewReader(body))
		req.Host = id + "." + st.share.host
		req.Header.Set("Content-Type", "text/plain;charset=UTF-8")
		req.Header.Set("Sec-Fetch-Site", "same-origin")
		for k, v := range header {
			req.Header[k] = v
		}
		resp, err := st.srv.Client().Do(req)
		if err != nil {
			out <- visitResult{err: err}
			return
		}
		defer resp.Body.Close()
		got, err := io.ReadAll(resp.Body)
		out <- visitResult{status: resp.StatusCode, header: resp.Header, body: got, err: err}
	}()
	return out
}

// waitComments waits until no Comment of the relay waits for a device.
func (st *shareTest) waitComments() {
	st.t.Helper()
	for deadline := time.Now().Add(testtime.Slack(10 * time.Second)); ; time.Sleep(2 * time.Millisecond) {
		st.share.mu.Lock()
		left := len(st.share.comments.waiting) + len(st.share.comments.links)
		st.share.mu.Unlock()
		if left == 0 {
			return
		}
		if time.Now().After(deadline) {
			st.t.Fatalf("%d Comments still wait", left)
		}
	}
}

func TestShareCommentReachesADeviceAndItsAnswerTheVisitor(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("commented")
	p := st.provider()
	p.announce(proof)
	st.waitAnnounced(id, 1)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(20*time.Second))
	defer cancel()

	// Accepted: the device gets the sealed text as it was posted.
	sealed := sealedComment(300)
	post := st.postComment(ctx, id, sealed, nil)
	got := p.comment()
	if got.Link != id || got.Data != sealed || got.Req == 0 {
		t.Fatalf("the device got %+v", got)
	}
	p.answerComment(got.Req, "accepted", "")
	r := waitVisit(t, post)
	if r.status != http.StatusOK || string(r.body) != `{"status":"accepted"}` ||
		r.header.Get("Content-Type") != "application/json" || r.header.Get("Cache-Control") != "no-store, no-transform" {
		t.Fatalf("accepted: %d %q %v", r.status, r.body, r.header)
	}
	if !strings.Contains(r.header.Get("Content-Security-Policy"), "connect-src 'self'") {
		t.Fatalf("the viewer's policy changed: %q", r.header.Get("Content-Security-Policy"))
	}

	// Refused: the visitor reads the device's reason. Request numbers go on
	// from the connection's gets.
	visit := st.visit(ctx, id)
	get := p.expect("get")
	p.send(map[string]any{"type": "head", "req": get.Req, "status": 404, "size": 0})
	waitVisit(t, visit)
	post = st.postComment(ctx, id, sealedComment(40), nil)
	got = p.comment()
	if got.Req != get.Req+1 {
		t.Fatalf("the Comment is request %d after get %d", got.Req, get.Req)
	}
	p.answerComment(got.Req, "refused", "A visitor leaves at most 50 Comments through one link")
	r = waitVisit(t, post)
	var refused map[string]string
	if r.status != http.StatusUnprocessableEntity || json.Unmarshal(r.body, &refused) != nil ||
		refused["status"] != "refused" || refused["reason"] != "A visitor leaves at most 50 Comments through one link" {
		t.Fatalf("refused: %d %q", r.status, r.body)
	}
	st.waitComments()

	// The largest Comment the relay takes reaches the device whole.
	largest := strings.Repeat("A", shareCommentLimit)
	post = st.postComment(ctx, id, largest, nil)
	got = p.comment()
	if got.Data != largest {
		t.Fatalf("the largest Comment arrived as %d characters", len(got.Data))
	}
	p.answerComment(got.Req, "accepted", "ignored for an accepted Comment")
	if r := waitVisit(t, post); r.status != http.StatusOK || string(r.body) != `{"status":"accepted"}` {
		t.Fatalf("the largest Comment: %d %q", r.status, r.body)
	}

	// An answer for a Comment no visitor waits for any more, or for a get, is
	// ignored: the connection goes on.
	p.answerComment(got.Req, "accepted", "")
	p.answerComment(get.Req, "refused", "")
	post = st.postComment(ctx, id, sealedComment(40), nil)
	got = p.comment()
	p.answerComment(got.Req, "accepted", "")
	if r := waitVisit(t, post); r.status != http.StatusOK {
		t.Fatalf("after stray answers: %d %q", r.status, r.body)
	}
	st.waitComments()
}

func TestShareCommentRefusesWhatItCannotDeliver(t *testing.T) {
	st, blockList := newBlockShareTest(t, "# taken down\n")
	proof, id := testProof("refusals")
	downProof, down := testProof("taken down")
	_, nobody := testProof("never announced")
	p := st.provider()
	p.announce(proof, downProof)
	st.waitAnnounced(down, 1)
	writeTokens(t, blockList, "# taken down\n"+down+"\n")
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(20*time.Second))
	defer cancel()

	for _, c := range []struct {
		name, link, body string
		header           http.Header
		status           int
		text             string
	}{
		{"from another site", id, sealedComment(40), http.Header{"Sec-Fetch-Site": {"cross-site"}}, 403, "Only this link's own page sends its Comments"},
		{"from a sibling site", id, sealedComment(40), http.Header{"Sec-Fetch-Site": {"same-site"}}, 403, ""},
		{"too long", id, strings.Repeat("A", shareCommentLimit+4), nil, 413, "too long"},
		{"empty", id, "", nil, 400, "not a sealed Comment"},
		{"shorter than a nonce and a tag", id, sealedComment(shareCommentSealedMinimum - 1), nil, 400, ""},
		{"padded", id, base64.URLEncoding.EncodeToString(bytes.Repeat([]byte{1}, 40)), nil, 400, ""},
		{"standard base64", id, strings.Repeat("+/", 40), nil, 400, ""},
		{"with a newline", id, sealedComment(40) + "\n", nil, 400, ""},
		{"a link nobody announced", nobody, sealedComment(40), nil, 503, "None of the devices sharing this link is online"},
		{"a link taken down", down, sealedComment(40), nil, 410, "taken down by the relay's operator"},
	} {
		r := waitVisit(t, st.postComment(ctx, c.link, c.body, c.header))
		if r.status != c.status || !strings.Contains(string(r.body), c.text) {
			t.Errorf("%s: %d %q, want %d %q", c.name, r.status, r.body, c.status, c.text)
		}
		if c.status == 410 && r.header.Get("Imprint-Share-Ended") != "taken-down" {
			t.Errorf("%s: not marked as taken down", c.name)
		}
	}
	// A Comment is posted, never read.
	for _, method := range []string{http.MethodGet, http.MethodPut} {
		resp := st.request(method, id+"."+shareTestHost, shareCommentPath, nil)
		resp.Body.Close()
		if resp.StatusCode != http.StatusNotFound {
			t.Errorf("%s %s: %d", method, shareCommentPath, resp.StatusCode)
		}
	}
	// On the page's own origin there is no Comment route.
	resp := st.request(http.MethodPost, id+"-p."+shareTestHost, shareCommentPath, nil)
	resp.Body.Close()
	if resp.StatusCode != http.StatusNotFound {
		t.Errorf("POST on the page's origin: %d", resp.StatusCode)
	}
	// None of them reached the device: its next frame is the next Comment.
	post := st.postComment(ctx, id, sealedComment(40), nil)
	got := p.comment()
	p.answerComment(got.Req, "accepted", "")
	waitVisit(t, post)
	st.waitComments()
}

func TestShareCommentTimesOutAndEndsWhenTheDeviceLeaves(t *testing.T) {
	st := newShareTestWith(t, shareTestHost, func(s *shareRelay) { s.comments.wait = 300 * time.Millisecond })
	proof, id := testProof("silent")
	p := st.provider()
	p.announce(proof)
	st.waitAnnounced(id, 1)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(20*time.Second))
	defer cancel()

	// No answer in time: 504, and the late answer is ignored.
	post := st.postComment(ctx, id, sealedComment(40), nil)
	late := p.comment()
	if r := waitVisit(t, post); r.status != http.StatusGatewayTimeout {
		t.Fatalf("an unanswered Comment: %d %q", r.status, r.body)
	}
	st.waitComments()
	p.answerComment(late.Req, "accepted", "")

	// The device leaves while a visitor waits: 502 at once, not at the timeout.
	st.share.comments.wait = testtime.Slack(10 * time.Second)
	post = st.postComment(ctx, id, sealedComment(40), nil)
	p.comment()
	left := time.Now()
	p.conn.Close(websocket.StatusNormalClosure, "")
	if r := waitVisit(t, post); r.status != http.StatusBadGateway || time.Since(left) > testtime.Slack(3*time.Second) {
		t.Fatalf("the device left: %d %q after %v", r.status, r.body, time.Since(left))
	}
	st.waitComments()
	// Its link is withdrawn with it: the next visitor hears nobody is online.
	if r := waitVisit(t, st.postComment(ctx, id, sealedComment(40), nil)); r.status != http.StatusServiceUnavailable {
		t.Fatalf("after the device left: %d", r.status)
	}
}

func TestShareCommentsAreBoundedPerAddressAndPerLink(t *testing.T) {
	saved := relayTrustedProxies
	t.Cleanup(func() { relayTrustedProxies = saved })
	var err error
	if relayTrustedProxies, err = parseTrustedProxies("127.0.0.1,::1"); err != nil {
		t.Fatal(err)
	}
	st := newShareTestWith(t, shareTestHost, func(s *shareRelay) { s.comments.burst, s.comments.refill = 3, time.Hour })
	_, nobody := testProof("nobody")
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(30*time.Second))
	defer cancel()
	from := func(address string) http.Header { return http.Header{"X-Forwarded-For": {address}} }
	// An address's allowance goes, delivered or not; another's is its own.
	for i := 0; i < 3; i++ {
		if r := waitVisit(t, st.postComment(ctx, nobody, sealedComment(40), from("198.51.100.7"))); r.status != http.StatusServiceUnavailable {
			t.Fatalf("Comment %d: %d", i+1, r.status)
		}
	}
	if r := waitVisit(t, st.postComment(ctx, nobody, sealedComment(40), from("198.51.100.7"))); r.status != http.StatusTooManyRequests ||
		!strings.Contains(string(r.body), "Too many Comments") {
		t.Fatalf("past the allowance: %d %q", r.status, r.body)
	}
	if r := waitVisit(t, st.postComment(ctx, nobody, sealedComment(40), from("198.51.100.8"))); r.status != http.StatusServiceUnavailable {
		t.Fatalf("another address: %d", r.status)
	}
	// It refills with time.
	start := time.Now()
	var c shareComments
	c.burst, c.refill = 2, time.Second
	addr := netip.MustParseAddr("203.0.113.1")
	if !c.allow(addr, start) || !c.allow(addr, start) || c.allow(addr, start.Add(500*time.Millisecond)) ||
		!c.allow(addr, start.Add(1600*time.Millisecond)) || c.allow(addr, start.Add(1700*time.Millisecond)) {
		t.Fatal("the allowance does not refill one Comment a second")
	}
	// Full allowances are let go once many addresses are kept.
	for i := 0; i < shareCommentAddresses; i++ {
		c.allow(netip.AddrFrom4([4]byte{10, 0, byte(i >> 8), byte(i)}), start)
	}
	c.allow(netip.MustParseAddr("203.0.113.2"), start.Add(time.Hour))
	if len(c.buckets) != 1 {
		t.Fatalf("%d allowances kept after a prune", len(c.buckets))
	}

	// A link takes shareCommentsPerLink waiting Comments at once.
	st.share.comments.burst = 1000
	proof, id := testProof("busy")
	p := st.provider()
	p.announce(proof)
	st.waitAnnounced(id, 1)
	posts := make([]<-chan visitResult, shareCommentsPerLink)
	reqs := make([]uint32, shareCommentsPerLink)
	for i := range posts {
		posts[i] = st.postComment(ctx, id, sealedComment(40), nil)
		reqs[i] = p.comment().Req
	}
	if r := waitVisit(t, st.postComment(ctx, id, sealedComment(40), nil)); r.status != http.StatusTooManyRequests {
		t.Fatalf("one more waiting Comment: %d", r.status)
	}
	for i, req := range reqs {
		p.answerComment(req, "accepted", "")
		if r := waitVisit(t, posts[i]); r.status != http.StatusOK {
			t.Fatalf("waiting Comment %d: %d", i, r.status)
		}
	}
	st.waitComments()
}

func TestShareClosesDevicesThatAnswerCommentsWrongly(t *testing.T) {
	for _, c := range []struct {
		name   string
		answer func(req uint32) any
	}{
		{"a status in another word", func(req uint32) any {
			return map[string]any{"type": "commented", "req": req, "status": "ok"}
		}},
		{"a numeric status", func(req uint32) any { return map[string]any{"type": "commented", "req": req, "status": 200} }},
		{"no request", func(uint32) any { return map[string]any{"type": "commented", "status": "accepted"} }},
		{"a request never sent", func(req uint32) any {
			return map[string]any{"type": "commented", "req": req + 7, "status": "accepted"}
		}},
		{"a long reason", func(req uint32) any {
			return map[string]any{"type": "commented", "req": req, "status": "refused", "reason": strings.Repeat("x", shareCommentReasonLimit+1)}
		}},
	} {
		t.Run(c.name, func(t *testing.T) {
			st := newShareTest(t, shareTestHost)
			proof, id := testProof("wrong answers")
			p := st.provider()
			p.announce(proof)
			st.waitAnnounced(id, 1)
			ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(20*time.Second))
			defer cancel()
			post := st.postComment(ctx, id, sealedComment(40), nil)
			got := p.comment()
			p.send(c.answer(got.Req))
			if status := p.closed(); status != websocket.StatusPolicyViolation {
				t.Fatalf("closed with %v", status)
			}
			if r := waitVisit(t, post); r.status != http.StatusBadGateway {
				t.Fatalf("its visitor: %d %q", r.status, r.body)
			}
			st.waitComments()
		})
	}
	// A reason of exactly the limit is taken.
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("long reason")
	p := st.provider()
	p.announce(proof)
	st.waitAnnounced(id, 1)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(20*time.Second))
	defer cancel()
	post := st.postComment(ctx, id, sealedComment(40), nil)
	p.answerComment(p.comment().Req, "refused", strings.Repeat("y", shareCommentReasonLimit))
	if r := waitVisit(t, post); r.status != http.StatusUnprocessableEntity {
		t.Fatalf("a reason at the limit: %d %q", r.status, r.body)
	}
}

func TestShareCommentsWorkAcrossInstances(t *testing.T) {
	a, b := newShareInstance(t), newShareInstance(t)
	listAll(a.testInstance, b.testInstance)
	members := membersOf(a.testInstance)
	if len(members) != 2 {
		t.Fatalf("members %v", members)
	}
	// One link whose home is the visitors' instance, which forwards to the
	// device's; one whose home is the device's own.
	far, farID := linkHomedAt(t, "far comment", b.addr, members)
	near, nearID := linkHomedAt(t, "near comment", a.addr, members)
	_, nobody := linkHomedAt(t, "nobody comment", a.addr, members)
	p := a.st.provider()
	p.announce(far, near)
	a.st.waitAnnounced(farID, 1)
	a.st.waitAnnounced(nearID, 1)
	if !a.registerAll() {
		t.Fatal("registering the links failed")
	}
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(20*time.Second))
	defer cancel()
	for _, id := range []string{farID, nearID} {
		sealed := sealedComment(500)
		post := b.st.postComment(ctx, id, sealed, nil) // a visitor on the instance without the device
		got := p.comment()
		if got.Link != id || got.Data != sealed {
			t.Fatalf("%s from another instance: the device got %+v", id, got)
		}
		p.answerComment(got.Req, "refused", "That Public link has ended")
		r := waitVisit(t, post)
		if r.status != http.StatusUnprocessableEntity || !strings.Contains(string(r.body), "That Public link has ended") {
			t.Fatalf("%s from another instance: %d %q", id, r.status, r.body)
		}
	}
	// The instance that delivered it counted the visitor, not the instance
	// that forwarded it.
	a.st.share.comments.mu.Lock()
	_, forwarder := a.st.share.comments.buckets[netip.MustParseAddr("127.0.0.1")]
	kept := len(a.st.share.comments.buckets)
	a.st.share.comments.mu.Unlock()
	if !forwarder || kept != 1 {
		t.Fatalf("the device's instance counted %d addresses", kept)
	}
	if r := waitVisit(t, b.st.postComment(ctx, nobody, sealedComment(40), nil)); r.status != http.StatusServiceUnavailable {
		t.Fatalf("a link nobody announced, from another instance: %d", r.status)
	}
	a.st.waitComments()
}

func TestShareCanvasScriptIsImprintsOwn(t *testing.T) {
	own, err := os.ReadFile(filepath.Join("..", "imprint", "artifacts", "canvas.js"))
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(shareCanvasScript, own) {
		t.Fatal("Copy imprint/artifacts/canvas.js to cmd/share/canvas.js")
	}
}

func TestShareDeckScriptIsImprintsOwn(t *testing.T) {
	own, err := os.ReadFile(filepath.Join("..", "imprint", "artifacts", "deck.js"))
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(shareDeckScript, own) {
		t.Fatal("Copy imprint/artifacts/deck.js to cmd/share/deck.js")
	}
}

func TestSharePinToolIsImprintsOwn(t *testing.T) {
	own, err := os.ReadFile(filepath.Join("..", "imprint", "artifacts", "pin.js"))
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(sharePinScript, own) {
		t.Fatal("cmd/share/pin.js differs from imprint/artifacts/pin.js: copy it again (cp imprint/artifacts/pin.js cmd/share/pin.js)")
	}
	st := newShareTest(t, shareTestHost)
	_, id := testProof("pin tool")
	for _, c := range []struct {
		host, path string
		body       []byte
	}{
		{id + "-p." + shareTestHost, sharePinPath, sharePinScript},
		{id + "-p." + shareTestHost, shareDeckPath, shareDeckScript},
		{id + "-p." + shareTestHost, shareCanvasPath, shareCanvasScript},
		{id + "." + shareTestHost, "/canvas-view.js", shareCanvasView},
		{id + "." + shareTestHost, shareCommentScriptPath, shareCommentScript},
	} {
		resp := st.request(http.MethodGet, c.host, c.path, nil)
		body, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		if resp.StatusCode != 200 || resp.Header.Get("Content-Type") != "text/javascript; charset=utf-8" ||
			resp.Header.Get("Cross-Origin-Resource-Policy") != "same-origin" || !bytes.Equal(body, c.body) {
			t.Errorf("%s%s: %d %q", c.host, c.path, resp.StatusCode, resp.Header.Get("Content-Type"))
		}
	}
	// Each on its own origin only.
	for _, c := range []struct{ host, path string }{
		{id + "." + shareTestHost, sharePinPath},
		{id + "." + shareTestHost, shareDeckPath},
		{id + "-p." + shareTestHost, shareCommentScriptPath},
	} {
		resp := st.request(http.MethodGet, c.host, c.path, nil)
		resp.Body.Close()
		if resp.StatusCode != http.StatusNotFound {
			t.Errorf("%s%s: %d", c.host, c.path, resp.StatusCode)
		}
	}
}
