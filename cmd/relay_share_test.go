package cmd

import (
	"bufio"
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"

	"github.com/hunter/imprint/internal/testtime"
	"nhooyr.io/websocket"
)

const shareTestHost = "share.test"

type shareTest struct {
	t     *testing.T
	share *shareRelay
	srv   *httptest.Server
}

// newShareTest runs the relay with Public links on host, as relayServer
// builds it, keeping the share side's state for the test to inspect.
func newShareTest(t *testing.T, host string) *shareTest {
	t.Helper()
	return newShareTestWith(t, host, func(*shareRelay) {})
}

// newShareTestWith changes the relay's limits before it serves anything.
func newShareTestWith(t *testing.T, host string, set func(*shareRelay)) *shareTest {
	t.Helper()
	share := newShareRelay(host)
	set(share)
	srv := httptest.NewServer(share.handler(relayMux("v1.2.3", relayPage, share, nil)))
	t.Cleanup(srv.Close)
	return &shareTest{t: t, share: share, srv: srv}
}

func (st *shareTest) wsURL(path string) string {
	return "ws" + strings.TrimPrefix(st.srv.URL, "http") + path
}

type testProvider struct {
	t    *testing.T
	conn *websocket.Conn
}

func (st *shareTest) provider() *testProvider {
	st.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	conn, _, err := websocket.Dial(ctx, st.wsURL(shareProviderPath), nil)
	if err != nil {
		st.t.Fatalf("dial the share provider path: %v", err)
	}
	conn.SetReadLimit(-1)
	st.t.Cleanup(func() { conn.CloseNow() })
	return &testProvider{t: st.t, conn: conn}
}

func (p *testProvider) raw(kind websocket.MessageType, data []byte) error {
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	return p.conn.Write(ctx, kind, data)
}

func (p *testProvider) send(message any) {
	p.t.Helper()
	data, err := json.Marshal(message)
	if err != nil {
		p.t.Fatal(err)
	}
	if err := p.raw(websocket.MessageText, data); err != nil {
		p.t.Fatalf("provider write %s: %v", data, err)
	}
}

func (p *testProvider) data(req uint32, chunk []byte) {
	p.t.Helper()
	if err := p.raw(websocket.MessageBinary, append(binary.BigEndian.AppendUint32(nil, req), chunk...)); err != nil {
		p.t.Fatalf("provider data: %v", err)
	}
}

func (p *testProvider) announce(proofs ...string) {
	p.t.Helper()
	p.send(map[string]any{"type": "announce", "proofs": proofs})
}

type shareTestMessage struct {
	Type string `json:"type"`
	Req  uint32 `json:"req"`
	Link string `json:"link"`
}

func (p *testProvider) next() shareTestMessage {
	p.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	kind, data, err := p.conn.Read(ctx)
	if err != nil {
		p.t.Fatalf("provider read: %v", err)
	}
	var m shareTestMessage
	if kind != websocket.MessageText || json.Unmarshal(data, &m) != nil {
		p.t.Fatalf("the relay sent %v %q, not a JSON text frame", kind, data)
	}
	return m
}

func (p *testProvider) expect(kind string) shareTestMessage {
	p.t.Helper()
	m := p.next()
	if m.Type != kind {
		p.t.Fatalf("the relay sent %+v, want %s", m, kind)
	}
	return m
}

// closed reads until the relay ends the connection and returns its status.
func (p *testProvider) closed() websocket.StatusCode {
	p.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	for {
		if _, _, err := p.conn.Read(ctx); err != nil {
			if ctx.Err() != nil {
				p.t.Fatal("the relay kept a connection that broke the protocol")
			}
			return websocket.CloseStatus(err)
		}
	}
}

// testProof is a proof as a device announces it, and the id the relay derives.
func testProof(seed string) (proof string, id string) {
	sum := sha256.Sum256([]byte(seed))
	return base64.RawURLEncoding.EncodeToString(sum[:]), shareLinkID(sum[:])
}

func (st *shareTest) waitAnnounced(id string, want int) {
	st.t.Helper()
	for deadline := time.Now().Add(testtime.Slack(10 * time.Second)); time.Now().Before(deadline); time.Sleep(2 * time.Millisecond) {
		st.share.mu.Lock()
		got := len(st.share.announced[id])
		st.share.mu.Unlock()
		if got == want {
			return
		}
	}
	st.t.Fatalf("link %s never had %d announcing connections", id, want)
}

func (st *shareTest) request(method, host, path string, header http.Header) *http.Response {
	st.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	st.t.Cleanup(cancel)
	req, err := http.NewRequestWithContext(ctx, method, st.srv.URL+path, nil)
	if err != nil {
		st.t.Fatal(err)
	}
	req.Host = host
	for k, v := range header {
		req.Header[k] = v
	}
	resp, err := st.srv.Client().Do(req)
	if err != nil {
		st.t.Fatalf("%s %s%s: %v", method, host, path, err)
	}
	return resp
}

type visitResult struct {
	status int
	header http.Header
	body   []byte
	err    error
}

// visit starts a visitor's GET /bundle for id; the result arrives once the
// body is read whole or breaks.
func (st *shareTest) visit(ctx context.Context, id string) <-chan visitResult {
	return st.visitWith(ctx, id, nil)
}

func (st *shareTest) visitWith(ctx context.Context, id string, header http.Header) <-chan visitResult {
	out := make(chan visitResult, 1)
	go func() {
		req, _ := http.NewRequestWithContext(ctx, http.MethodGet, st.srv.URL+"/bundle", nil)
		req.Host = id + "." + st.share.host
		for k, v := range header {
			req.Header[k] = v
		}
		resp, err := st.srv.Client().Do(req)
		if err != nil {
			out <- visitResult{err: err}
			return
		}
		defer resp.Body.Close()
		body, err := io.ReadAll(resp.Body)
		out <- visitResult{status: resp.StatusCode, header: resp.Header, body: body, err: err}
	}()
	return out
}

func waitVisit(t *testing.T, ch <-chan visitResult) visitResult {
	t.Helper()
	select {
	case r := <-ch:
		return r
	case <-time.After(testtime.Slack(15 * time.Second)):
		t.Fatal("the visitor's request never ended")
		return visitResult{}
	}
}

func TestRelayWithoutPublicLinksIsUnchanged(t *testing.T) {
	srv := httptest.NewServer(relayServer("v1.2.3", relayPage, nil, nil))
	t.Cleanup(srv.Close)
	_, id := testProof("unchanged")
	for host, want := range map[string]int{id + "." + shareTestHost: 200, "localhost": 200} {
		req, _ := http.NewRequest(http.MethodGet, srv.URL+"/", nil)
		req.Host = host
		resp, err := srv.Client().Do(req)
		if err != nil {
			t.Fatal(err)
		}
		body, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		if resp.StatusCode != want || !bytes.Equal(body, relayPage) || resp.Header.Get("Content-Security-Policy") != "" {
			t.Errorf("GET / on %s: %d, the relay page %v, CSP %q", host, resp.StatusCode, bytes.Equal(body, relayPage),
				resp.Header.Get("Content-Security-Policy"))
		}
	}
	req, _ := http.NewRequest(http.MethodGet, srv.URL+"/bundle", nil)
	req.Host = id + "." + shareTestHost
	resp, err := srv.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusNotFound {
		t.Errorf("GET /bundle without Public links: %d, want the page's 404", resp.StatusCode)
	}
	resp, err = http.Get(srv.URL + "/health")
	if err != nil {
		t.Fatal(err)
	}
	var fields map[string]json.RawMessage
	err = json.NewDecoder(resp.Body).Decode(&fields)
	resp.Body.Close()
	if err != nil {
		t.Fatal(err)
	}
	if _, ok := fields["public_links"]; ok || len(fields) != 6 || string(fields["remote"]) != "false" {
		t.Errorf("/health without Public links: %v", fields)
	}
	// /_share is a room like any other path there, as it always was.
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	conn, _, err := websocket.Dial(ctx, "ws"+strings.TrimPrefix(srv.URL, "http")+"/_share?role=consumer", nil)
	if err != nil {
		t.Fatalf("a relay without Public links refused the room _share: %v", err)
	}
	conn.Close(websocket.StatusNormalClosure, "")
}

func TestRelayHealthReportsPublicLinks(t *testing.T) {
	srv := httptest.NewServer(relayServer("v1.2.3", relayPage, newShareRelay(shareTestHost), nil))
	t.Cleanup(srv.Close)
	resp, err := http.Get(srv.URL + "/health")
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	var health struct {
		Status      string `json:"status"`
		Version     string `json:"version"`
		PublicLinks string `json:"public_links"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&health); err != nil {
		t.Fatal(err)
	}
	if health.Status != "ok" || health.Version != "v1.2.3" || health.PublicLinks != shareTestHost {
		t.Fatalf("health = %+v, want public_links %s", health, shareTestHost)
	}
	_, id := testProof("health")
	req, _ := http.NewRequest(http.MethodGet, srv.URL+"/health", nil)
	req.Host = id + "." + shareTestHost
	resp, err = srv.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusNotFound {
		t.Fatalf("/health on a link's name: %d, want 404", resp.StatusCode)
	}
}

// TestOneDomainCarriesTheRelayAndItsLinks: with --public-links share.test the
// share host and every name under it that is not a link id's, such as
// sync.share.test, are the relay itself, with its page, /health and sync
// rooms, while a link id's two names are the link's.
func TestOneDomainCarriesTheRelayAndItsLinks(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	_, id := testProof("one domain")
	sync := "sync." + shareTestHost
	for host, want := range map[string][]byte{
		shareTestHost:              relayPage,
		sync:                       relayPage,
		"x." + shareTestHost:       relayPage, // a label that is no link id
		id + "." + shareTestHost:   shareViewerPage,
		id + "-p." + shareTestHost: shareBootstrapPage,
	} {
		resp := st.request(http.MethodGet, host, "/", nil)
		body, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		policy := resp.Header.Get("Content-Security-Policy")
		if resp.StatusCode != http.StatusOK || !bytes.Equal(body, want) || (policy == "") != bytes.Equal(want, relayPage) {
			t.Errorf("GET / on %s: %d, the page it should be %v, CSP %q", host, resp.StatusCode, bytes.Equal(body, want), policy)
		}
	}
	for host, want := range map[string]int{shareTestHost: 200, sync: 200, id + "." + shareTestHost: 404} {
		resp := st.request(http.MethodGet, host, "/health", nil)
		var health struct {
			PublicLinks string `json:"public_links"`
		}
		if resp.StatusCode == http.StatusOK {
			_ = json.NewDecoder(resp.Body).Decode(&health)
		}
		resp.Body.Close()
		if resp.StatusCode != want || (want == http.StatusOK && health.PublicLinks != shareTestHost) {
			t.Errorf("/health on %s: %d, public_links %q; want %d", host, resp.StatusCode, health.PublicLinks, want)
		}
	}
	// A sync room on the sync name pairs its peers and forwards between them.
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	room := nextRoom(t)
	dial := func(host, role string) (*websocket.Conn, error) {
		conn, _, err := websocket.Dial(ctx, st.wsURL("/"+room+"?role="+role), &websocket.DialOptions{Host: host})
		if err == nil {
			t.Cleanup(func() { conn.Close(websocket.StatusNormalClosure, "") })
		}
		return conn, err
	}
	if _, err := dial(id+"."+shareTestHost, "consumer"); err == nil {
		t.Error("a link's name took a sync room")
	}
	consumer, err := dial(sync, "consumer")
	if err != nil {
		t.Fatalf("the sync name refused a room: %v", err)
	}
	provider, err := dial(sync, "provider")
	if err != nil {
		t.Fatalf("the sync name refused the room's provider: %v", err)
	}
	if err := consumer.Write(ctx, websocket.MessageText, []byte("hello")); err != nil {
		t.Fatal(err)
	}
	if _, got, err := provider.Read(ctx); err != nil || string(got) != "hello" {
		t.Fatalf("the provider read %q, %v; want hello", got, err)
	}
}

// TestParseShareHost: the relay takes the share hosts devices take
// (imprint/artifacts/links.py SHARE_HOST) and no other.
func TestParseShareHost(t *testing.T) {
	for raw, want := range map[string]string{
		"share.example.com":       "share.example.com",
		"Share.Example.COM":       "share.example.com",
		"share.localhost":         "share.localhost",
		"share.localhost:8431":    "share.localhost:8431",
		"localhost":               "localhost",
		"localhost:1":             "localhost:1",
		"share.example.com:65535": "share.example.com:65535",
		"a-b.c0.example":          "a-b.c0.example",
	} {
		if got, err := parseShareHost(raw); err != nil || got != want {
			t.Errorf("parseShareHost(%q) = %q, %v; want %q", raw, got, err, want)
		}
	}
	for _, raw := range []string{
		"", "share", "localhost.", "share.example.com.", ".share.example.com", "share..example.com",
		"-share.example.com", "share-.example.com", "share_x.example.com", "https://share.example.com",
		"share.example.com/x", "192.0.2.1", "1.2.3.4:8430", "*.example.com", "sh are.example.com",
		"share.example.com\n", "share.example.com:", "share.example.com:0", "share.example.com:65536",
		"share.example.com:08430", "share.example.com:84a0", "share.example.com:8430:1", ":8430",
		"[::1]:8430", "localhost:99999", strings.Repeat("a", 64) + ".example.com",
		strings.Repeat("abcdefghi.", 22) + "example",
	} {
		if got, err := parseShareHost(raw); err == nil {
			t.Errorf("parseShareHost(%q) accepted as %q", raw, got)
		}
	}
	// The devices' own rule, read from links.py, takes every host the relay
	// takes. Go's regexp has no lookahead: the one in front of SHARE_HOST
	// only bounds the name to 253 characters, which the relay bounds lower.
	source, err := os.ReadFile(filepath.Join("..", "imprint", "artifacts", "links.py"))
	if err != nil {
		t.Fatal(err)
	}
	source = bytes.ReplaceAll(source, []byte("\r\n"), []byte("\n")) // a Windows checkout's line ends
	block := regexp.MustCompile(`(?s)SHARE_HOST = re\.compile\((.*?)\)\n`).FindSubmatch(source)
	if block == nil {
		t.Fatal("links.py has no SHARE_HOST")
	}
	var pattern string
	for _, piece := range regexp.MustCompile(`r'([^']*)'`).FindAllSubmatch(block[1], -1) {
		pattern += string(piece[1])
	}
	const lookahead = `(?=[^:]{1,253}(?::|$))`
	if !strings.HasPrefix(pattern, lookahead) {
		t.Fatalf("SHARE_HOST changed its form: %s", pattern)
	}
	devices := regexp.MustCompile(`^(?:` + strings.TrimPrefix(pattern, lookahead) + `)$`)
	for _, raw := range []string{"share.example.com", "share.localhost:8431", "localhost", "localhost:1",
		"share.example.com:65535", "a-b.c0.example", "x.y:9", "x.y:10000"} {
		host, err := parseShareHost(raw)
		if err != nil {
			t.Fatalf("parseShareHost(%q): %v", raw, err)
		}
		if !devices.MatchString(host) {
			t.Errorf("the relay takes %q, which devices refuse", host)
		}
	}
	for _, raw := range []string{"localhost:0", "x.y:65536", "x.y:070", "x", "x.y:"} {
		if devices.MatchString(raw) {
			t.Errorf("the devices' rule as read takes %q: the test reads it wrong", raw)
		}
	}
}

// TestShareLinkIDFollowsTheBundleVector: the relay derives the same id from a
// proof as the device (imprint/artifacts/bundle.py link_id), on the wire too.
func TestShareLinkIDFollowsTheBundleVector(t *testing.T) {
	raw, err := os.ReadFile(filepath.Join("..", "tests", "fixtures", "share-bundle-v1.json"))
	if err != nil {
		t.Fatal(err)
	}
	var vector struct {
		Proof string `json:"proof"`
		Link  string `json:"link"`
	}
	if err := json.Unmarshal(raw, &vector); err != nil {
		t.Fatal(err)
	}
	proof, err := base64.RawURLEncoding.DecodeString(vector.Proof)
	if err != nil {
		t.Fatal(err)
	}
	if got := shareLinkID(proof); got != vector.Link || vector.Link != "4jmu2l6x5unjgblrj4rn5ba4" {
		t.Fatalf("shareLinkID = %q, the vector's link %q", got, vector.Link)
	}
	st := newShareTest(t, shareTestHost)
	st.provider().announce(vector.Proof)
	st.waitAnnounced(vector.Link, 1)
}

func TestShareReadsLinkNamesFromTheHostHeader(t *testing.T) {
	s := newShareRelay(shareTestHost)
	_, id := testProof("names")
	type want struct {
		share, valid, page bool
	}
	for host, w := range map[string]want{
		id + ".share.test":                  {true, true, false},
		id + "-p.share.test":                {true, true, true},
		strings.ToUpper(id) + ".SHARE.TEST": {true, true, false},
		id + ".share.test:8443":             {true, true, false},
		id + "-p.share.test:443":            {true, true, true},
		"share.test":                        {false, false, false},
		"share.test:443":                    {false, false, false},
		"example.com":                       {false, false, false},
		"":                                  {false, false, false},
		"[::1]:8430":                        {false, false, false},
		id + ".share.test.evil.com":         {false, false, false},
		id + ".evil.com":                    {false, false, false},
		id + ".evilshare.test":              {false, false, false},
		"x" + id + ".notshare.test":         {false, false, false},
		id + ".share.test.":                 {true, false, false},
		id + "-p.share.test.":               {true, false, false},
		// Only a link id, alone or with -p, names a link; every other name
		// under the share host is the relay's own, sync.<share host> among them.
		"sync.share.test":              {false, false, false},
		"sync.share.test:443":          {false, false, false},
		"sync.share.test.":             {false, false, false},
		"x.share.test":                 {false, false, false},
		"bundle.share.test":            {false, false, false},
		id[:23] + ".share.test":        {false, false, false},
		id + "a.share.test":            {false, false, false},
		id + "-p-p.share.test":         {false, false, false},
		id + "-q.share.test":           {false, false, false},
		"a." + id + ".share.test":      {false, false, false},
		id + "." + id + ".share.test":  {false, false, false},
		"0" + id[1:] + ".share.test":   {false, false, false}, // 0, 1, 8, 9 are not base32
		"9" + id[1:] + "-p.share.test": {false, false, false},
		"-p.share.test":                {false, false, false},
		".share.test":                  {false, false, false},
		id + "%2e.share.test":          {false, false, false},
		id + ".share.test%00":          {false, false, false},
		id + "-p.share.test:x:y":       {false, false, false},
		"user@" + id + ".share.test":   {false, false, false},
		id + ".share.test\t":           {false, false, false},
	} {
		name, share, valid := s.nameOf(host)
		if share != w.share || valid != w.valid || (valid && (name.page != w.page || name.id != id)) {
			t.Errorf("nameOf(%q) = %+v share=%v valid=%v, want %+v", host, name, share, valid, w)
		}
	}
	// Links name each other as links.py address builds them: https, or http
	// on localhost and under .localhost, with the share host's own port.
	for host, want := range map[string]string{
		"share.test":           "https://" + id + "-p.share.test",
		"share.test:8443":      "https://" + id + "-p.share.test:8443",
		"share.localhost:8431": "http://" + id + "-p.share.localhost:8431",
		"share.localhost":      "http://" + id + "-p.share.localhost",
		"localhost:8431":       "http://" + id + "-p.localhost:8431",
	} {
		if got := newShareRelay(host).origin(id, true); got != want {
			t.Errorf("origin under %s = %q, want %q", host, got, want)
		}
	}
	// A share host with a port matches Host headers by name.
	withPort := newShareRelay("share.localhost:8431")
	for host, valid := range map[string]bool{
		id + ".share.localhost:8431": true, id + ".share.localhost": true, id + "-p.share.localhost:9": true,
		id + ".share.localhost:8431.evil": false,
	} {
		if _, _, ok := withPort.nameOf(host); ok != valid {
			t.Errorf("nameOf(%q) under share.localhost:8431 = %v", host, ok)
		}
	}
}

func TestShareServesTheViewerAndTheBootstrap(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	_, id := testProof("pages")
	viewer, page := id+"."+shareTestHost, id+"-p."+shareTestHost
	viewerPolicy := "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; " +
		"frame-src https://" + page + "; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
	bootstrapPolicy := "default-src 'none'; script-src 'self'; frame-ancestors https://" + viewer +
		"; base-uri 'none'; form-action 'none'"
	for _, c := range []struct {
		method, host, path string
		status             int
		media              string
		body               []byte
		policy             string
	}{
		{"GET", viewer, "/", 200, "text/html; charset=utf-8", shareViewerPage, viewerPolicy},
		{"HEAD", viewer, "/", 200, "text/html; charset=utf-8", nil, viewerPolicy},
		{"GET", viewer, "/?x=1", 200, "text/html; charset=utf-8", shareViewerPage, viewerPolicy},
		{"GET", viewer, "/viewer.js", 200, "text/javascript; charset=utf-8", shareViewerScript, viewerPolicy},
		{"GET", viewer, "/index.html", 404, "text/plain; charset=utf-8", nil, viewerPolicy},
		{"GET", viewer, "/sw.js", 404, "text/plain; charset=utf-8", nil, viewerPolicy},
		{"GET", viewer, "//bundle", 404, "text/plain; charset=utf-8", nil, viewerPolicy},
		{"GET", viewer, "/bundle/", 404, "text/plain; charset=utf-8", nil, viewerPolicy},
		{"POST", viewer, "/", 404, "text/plain; charset=utf-8", nil, viewerPolicy},
		{"POST", viewer, "/bundle", 404, "text/plain; charset=utf-8", nil, viewerPolicy},
		{"HEAD", viewer, "/bundle", 404, "text/plain; charset=utf-8", nil, viewerPolicy},
		{"GET", page, "/", 200, "text/html; charset=utf-8", shareBootstrapPage, bootstrapPolicy},
		{"GET", page, "/sw.js", 200, "text/javascript; charset=utf-8", shareServiceWorker, bootstrapPolicy},
		{"GET", page, shareBootstrapPath, 200, "text/javascript; charset=utf-8", shareBootstrapScript, bootstrapPolicy},
		{"GET", page, "/index.html", 404, "text/plain; charset=utf-8", nil, bootstrapPolicy},
		{"GET", page, "/viewer.js", 404, "text/plain; charset=utf-8", nil, bootstrapPolicy},
		{"GET", page, "/bundle", 404, "text/plain; charset=utf-8", nil, bootstrapPolicy},
		{"GET", page, "/.imprint/manifest", 404, "text/plain; charset=utf-8", nil, bootstrapPolicy},
		{"PUT", page, "/sw.js", 404, "text/plain; charset=utf-8", nil, bootstrapPolicy},
		// A link's name with a trailing dot is refused; a name that is no link's
		// is the relay's own (TestOneDomainCarriesTheRelayAndItsLinks).
		{"GET", page + ".", "/", 404, "text/plain; charset=utf-8", nil, "default-src 'none'; frame-ancestors 'none'"},
		{"GET", id + "." + shareTestHost + ".", "/viewer.js", 404, "text/plain; charset=utf-8", nil, "default-src 'none'; frame-ancestors 'none'"},
	} {
		resp := st.request(c.method, c.host, c.path, nil)
		body, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		h := resp.Header
		if resp.StatusCode != c.status || h.Get("Content-Type") != c.media || (c.body != nil && !bytes.Equal(body, c.body)) {
			t.Errorf("%s %s%s = %d %q %.60q", c.method, c.host, c.path, resp.StatusCode, h.Get("Content-Type"), body)
		}
		if h.Get("Content-Security-Policy") != c.policy {
			t.Errorf("%s %s%s: CSP %q\nwant %q", c.method, c.host, c.path, h.Get("Content-Security-Policy"), c.policy)
		}
		for name, want := range map[string]string{
			"Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow",
			"Cache-Control": "no-store, no-transform", "X-Content-Type-Options": "nosniff",
		} {
			if h.Get(name) != want {
				t.Errorf("%s %s%s: %s = %q, want %q", c.method, c.host, c.path, name, h.Get(name), want)
			}
		}
		if c.host == viewer && h.Get("X-Frame-Options") != "DENY" {
			t.Errorf("%s %s%s: the viewer may be framed", c.method, c.host, c.path)
		}
	}
	// On .localhost, a secure context over plain HTTP, the pages name each
	// other with http and the share host's port.
	local := newShareTest(t, "share.localhost:8431")
	resp := local.request("GET", id+".share.localhost:8431", "/", nil)
	resp.Body.Close()
	if got := resp.Header.Get("Content-Security-Policy"); !strings.Contains(got, "frame-src http://"+id+"-p.share.localhost:8431;") {
		t.Errorf("local viewer CSP %q", got)
	}
	resp = local.request("GET", id+"-p.share.localhost:8431", "/", nil)
	resp.Body.Close()
	if got := resp.Header.Get("Content-Security-Policy"); !strings.Contains(got, "frame-ancestors http://"+id+".share.localhost:8431;") {
		t.Errorf("local bootstrap CSP %q", got)
	}
}

func TestShareStreamsABundleFromAnAnnouncingDevice(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("stream")
	p := st.provider()
	p.announce(proof)
	st.waitAnnounced(id, 1)

	bundle := make([]byte, 3*shareChunkLimit+12345)
	if _, err := rand.Read(bundle); err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(15*time.Second))
	defer cancel()
	visit := st.visit(ctx, id)
	get := p.expect("get")
	if get.Req != 1 || get.Link != id {
		t.Fatalf("get = %+v, want req 1 for %s", get, id)
	}
	p.send(map[string]any{"type": "head", "req": get.Req, "status": 200, "size": len(bundle)})
	// Frames of every size the protocol allows, not aligned to anything.
	rest := bundle
	for _, n := range []int{shareChunkLimit, 1, 0, 40000, shareChunkLimit, 7} {
		n = min(n, len(rest))
		p.data(get.Req, rest[:n])
		rest = rest[n:]
	}
	for len(rest) > 0 {
		n := min(shareChunkLimit, len(rest))
		p.data(get.Req, rest[:n])
		rest = rest[n:]
	}
	p.send(map[string]any{"type": "end", "req": get.Req})
	r := waitVisit(t, visit)
	if r.err != nil || r.status != 200 || !bytes.Equal(r.body, bundle) {
		t.Fatalf("visitor got %d, %d bytes, %v; want the %d-byte bundle", r.status, len(r.body), r.err, len(bundle))
	}
	for name, want := range map[string]string{
		"Content-Type": "application/octet-stream", "Content-Length": fmt.Sprint(len(bundle)),
		"Cache-Control": "no-store, no-transform", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow",
		"Cross-Origin-Resource-Policy": "same-origin", "X-Content-Type-Options": "nosniff",
	} {
		if r.header.Get(name) != want {
			t.Errorf("%s = %q, want %q", name, r.header.Get(name), want)
		}
	}
	// The relay numbers requests per connection and keeps nothing after one.
	visit = st.visit(ctx, id)
	if get := p.expect("get"); get.Req != 2 {
		t.Fatalf("the second request is %d, want 2", get.Req)
	} else {
		p.send(map[string]any{"type": "head", "req": 2, "status": 410, "size": 0})
		p.send(map[string]any{"type": "end", "req": 2})
	}
	if r := waitVisit(t, visit); r.status != http.StatusGone {
		t.Fatalf("second visit: %d", r.status)
	}
}

func TestShareAnswers503WithoutAnAnnouncingDevice(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("offline")
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(15*time.Second))
	defer cancel()
	if r := waitVisit(t, st.visit(ctx, id)); r.status != http.StatusServiceUnavailable {
		t.Fatalf("no device: %d, want 503", r.status)
	}
	p := st.provider()
	p.announce(proof)
	st.waitAnnounced(id, 1)
	p.send(map[string]any{"type": "withdraw", "proofs": []string{proof}})
	st.waitAnnounced(id, 0)
	if r := waitVisit(t, st.visit(ctx, id)); r.status != http.StatusServiceUnavailable {
		t.Fatalf("after withdraw: %d, want 503", r.status)
	}
	p.announce(proof)
	st.waitAnnounced(id, 1)
	p.conn.Close(websocket.StatusNormalClosure, "")
	st.waitAnnounced(id, 0)
	if r := waitVisit(t, st.visit(ctx, id)); r.status != http.StatusServiceUnavailable {
		t.Fatalf("after the device left: %d, want 503", r.status)
	}
}

// TestSharePassesTheDevicesRefusals: a 404 or 410 reaches the visitor as it
// is, and the device, having ended the request, gets no cancel for it.
func TestSharePassesTheDevicesRefusals(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("refusals")
	p := st.provider()
	p.announce(proof)
	st.waitAnnounced(id, 1)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(15*time.Second))
	defer cancel()
	for _, status := range []int{404, 410, 410} {
		visit := st.visit(ctx, id)
		get := p.expect("get")
		p.send(map[string]any{"type": "head", "req": get.Req, "status": status, "size": 0})
		p.send(map[string]any{"type": "end", "req": get.Req})
		if r := waitVisit(t, visit); r.status != status || r.header.Get("Cache-Control") != "no-store, no-transform" {
			t.Fatalf("visitor got %d, want %d", r.status, status)
		}
	}
}

func TestShareCancelsWhenTheVisitorLeaves(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("leaves")
	p := st.provider()
	p.announce(proof)
	st.waitAnnounced(id, 1)

	// Before the device answered.
	ctx, cancel := context.WithCancel(context.Background())
	visit := st.visit(ctx, id)
	get := p.expect("get")
	cancel()
	<-visit
	if m := p.expect("cancel"); m.Req != get.Req {
		t.Fatalf("cancel for %d, want %d", m.Req, get.Req)
	}

	// Midway through the bundle.
	ctx, cancel = context.WithCancel(context.Background())
	defer cancel()
	req, _ := http.NewRequestWithContext(ctx, http.MethodGet, st.srv.URL+"/bundle", nil)
	req.Host = id + "." + shareTestHost
	started := make(chan *http.Response, 1)
	go func() {
		resp, err := st.srv.Client().Do(req)
		if err != nil {
			close(started)
			return
		}
		started <- resp
	}()
	get = p.expect("get")
	p.send(map[string]any{"type": "head", "req": get.Req, "status": 200, "size": 1 << 20})
	p.data(get.Req, []byte("first piece"))
	resp := <-started
	if resp == nil {
		t.Fatal("the visitor never got the response's head")
	}
	piece := make([]byte, len("first piece"))
	if _, err := io.ReadFull(resp.Body, piece); err != nil || string(piece) != "first piece" {
		t.Fatalf("visitor read %q, %v", piece, err)
	}
	cancel()
	resp.Body.Close()
	if m := p.expect("cancel"); m.Req != get.Req {
		t.Fatalf("cancel for %d, want %d", m.Req, get.Req)
	}
	// Data the device had in flight for the cancelled request is dropped, and
	// its end after the cancel ends nothing else.
	p.data(get.Req, []byte("late"))
	p.send(map[string]any{"type": "end", "req": get.Req})
	visit = st.visit(context.Background(), id)
	get = p.expect("get")
	p.send(map[string]any{"type": "head", "req": get.Req, "status": 410, "size": 0})
	p.send(map[string]any{"type": "end", "req": get.Req})
	if r := waitVisit(t, visit); r.status != http.StatusGone {
		t.Fatalf("after a cancel the connection served %d", r.status)
	}
}

func TestShareCutsTheResponseWhenTheDeviceLeaves(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("device leaves")
	p := st.provider()
	p.announce(proof)
	st.waitAnnounced(id, 1)
	visit := st.visit(context.Background(), id)
	get := p.expect("get")
	p.send(map[string]any{"type": "head", "req": get.Req, "status": 200, "size": 1000})
	p.data(get.Req, make([]byte, 400))
	p.conn.Close(websocket.StatusNormalClosure, "")
	r := waitVisit(t, visit)
	if r.status != 200 || r.err == nil || len(r.body) == 1000 {
		t.Fatalf("visitor got %d, %d bytes, err %v; want a cut body", r.status, len(r.body), r.err)
	}
	// Before the head: the visitor learns the device failed.
	p = st.provider()
	p.announce(proof)
	st.waitAnnounced(id, 1)
	visit = st.visit(context.Background(), id)
	p.expect("get")
	p.conn.Close(websocket.StatusNormalClosure, "")
	if r := waitVisit(t, visit); r.status != http.StatusBadGateway {
		t.Fatalf("device left before its head: %d, want 502", r.status)
	}
}

// TestShareEndsRequestsADeviceBreaks: what a device sends wrong for one
// request ends that request, with a cancel unless the device ended it; its
// connection and other requests go on.
func TestShareEndsRequestsADeviceBreaks(t *testing.T) {
	for _, c := range []struct {
		name   string
		answer func(p *testProvider, req uint32)
		status int  // the visitor's status
		cut    bool // the body breaks after a 200
		cancel bool // the relay cancels on the device
	}{
		{"a status it may not send", func(p *testProvider, req uint32) {
			p.send(map[string]any{"type": "head", "req": req, "status": 500, "size": 0})
		}, 502, false, true},
		{"a redirect", func(p *testProvider, req uint32) {
			p.send(map[string]any{"type": "head", "req": req, "status": 302, "size": 0})
		}, 502, false, true},
		{"a 200 without size", func(p *testProvider, req uint32) {
			p.send(map[string]any{"type": "head", "req": req, "status": 200})
		}, 502, false, true},
		{"a 200 of zero bytes", func(p *testProvider, req uint32) {
			p.send(map[string]any{"type": "head", "req": req, "status": 200, "size": 0})
		}, 502, false, true},
		{"a bundle over 64 MiB", func(p *testProvider, req uint32) {
			p.send(map[string]any{"type": "head", "req": req, "status": 200, "size": shareBundleLimit + 1})
		}, 502, false, true},
		{"a negative size", func(p *testProvider, req uint32) {
			p.send(map[string]any{"type": "head", "req": req, "status": 200, "size": -1})
		}, 502, false, true},
		{"data before its head", func(p *testProvider, req uint32) {
			p.data(req, []byte("early"))
		}, 502, false, true},
		{"end before its head", func(p *testProvider, req uint32) {
			p.send(map[string]any{"type": "end", "req": req})
		}, 502, false, false},
		{"data after a 410", func(p *testProvider, req uint32) {
			p.send(map[string]any{"type": "head", "req": req, "status": 410, "size": 0})
			p.data(req, []byte("ignored"))
			p.send(map[string]any{"type": "end", "req": req})
		}, 410, false, false},
		{"more data than its size", func(p *testProvider, req uint32) {
			p.send(map[string]any{"type": "head", "req": req, "status": 200, "size": 10})
			p.data(req, []byte("01234"))
			p.data(req, []byte("567890"))
		}, 200, true, true},
		{"a second head", func(p *testProvider, req uint32) {
			p.send(map[string]any{"type": "head", "req": req, "status": 200, "size": 10})
			p.data(req, []byte("01234"))
			p.send(map[string]any{"type": "head", "req": req, "status": 200, "size": 10})
		}, 200, true, true},
		{"end short of its size", func(p *testProvider, req uint32) {
			p.send(map[string]any{"type": "head", "req": req, "status": 200, "size": 10})
			p.data(req, []byte("01234"))
			p.send(map[string]any{"type": "end", "req": req})
		}, 200, true, false},
	} {
		t.Run(c.name, func(t *testing.T) {
			st := newShareTest(t, shareTestHost)
			proof, id := testProof(c.name)
			p := st.provider()
			p.announce(proof)
			st.waitAnnounced(id, 1)
			visit := st.visit(context.Background(), id)
			get := p.expect("get")
			c.answer(p, get.Req)
			r := waitVisit(t, visit)
			if r.status != c.status || (r.err != nil) != c.cut {
				t.Fatalf("visitor got %d, err %v; want %d, cut %v", r.status, r.err, c.status, c.cut)
			}
			// The next message tells whether the relay cancelled: a cancel for
			// this request comes before the next visitor's get.
			next := st.visit(context.Background(), id)
			m := p.next()
			if (m.Type == "cancel") != c.cancel {
				t.Fatalf("after the broken request the relay sent %+v; cancel wanted: %v", m, c.cancel)
			}
			if m.Type == "cancel" {
				if m.Req != get.Req {
					t.Fatalf("cancel for %d, want %d", m.Req, get.Req)
				}
				m = p.expect("get")
			}
			p.send(map[string]any{"type": "head", "req": m.Req, "status": 200, "size": 2})
			p.data(m.Req, []byte("ok"))
			p.send(map[string]any{"type": "end", "req": m.Req})
			if r := waitVisit(t, next); r.status != 200 || string(r.body) != "ok" {
				t.Fatalf("the connection did not go on: %d %q %v", r.status, r.body, r.err)
			}
		})
	}
}

// TestShareClosesProvidersThatBreakTheProtocol covers frames no device sends.
func TestShareClosesProvidersThatBreakTheProtocol(t *testing.T) {
	proof, _ := testProof("protocol")
	padded := base64.URLEncoding.EncodeToString(bytes.Repeat([]byte{7}, 32))
	short := base64.RawURLEncoding.EncodeToString(bytes.Repeat([]byte{7}, 31))
	long := base64.RawURLEncoding.EncodeToString(bytes.Repeat([]byte{7}, 33))
	standard := strings.NewReplacer("-", "+", "_", "/").Replace(base64.RawURLEncoding.EncodeToString(bytes.Repeat([]byte{0xfb}, 32)))
	loose := proof[:42] + "B" // the last character's spare bits set: a second spelling
	if strings.HasSuffix(proof, "B") {
		loose = proof[:42] + "C"
	}
	many := make([]string, shareLinksPerConnection+1)
	for i := range many {
		many[i], _ = testProof(fmt.Sprint("many ", i))
	}
	text := func(s string) func(*testProvider) {
		return func(p *testProvider) { _ = p.raw(websocket.MessageText, []byte(s)) }
	}
	frame := func(m map[string]any) func(*testProvider) {
		return func(p *testProvider) { p.send(m) }
	}
	for _, c := range []struct {
		name string
		send func(*testProvider)
		want websocket.StatusCode
	}{
		{"malformed JSON", text(`{"type":"announce",`), websocket.StatusPolicyViolation},
		{"a JSON array", text(`[1,2]`), websocket.StatusPolicyViolation},
		{"no type", text(`{"proofs":[]}`), websocket.StatusPolicyViolation},
		{"an unknown type", frame(map[string]any{"type": "get", "req": 1, "link": "x"}), websocket.StatusPolicyViolation},
		{"type in another case", frame(map[string]any{"type": "Announce", "proofs": []string{proof}}), websocket.StatusPolicyViolation},
		{"a proof with padding", frame(map[string]any{"type": "announce", "proofs": []string{proof, padded}}), websocket.StatusPolicyViolation},
		{"a 31-byte proof", frame(map[string]any{"type": "announce", "proofs": []string{short}}), websocket.StatusPolicyViolation},
		{"a 33-byte proof", frame(map[string]any{"type": "announce", "proofs": []string{long}}), websocket.StatusPolicyViolation},
		{"standard base64", frame(map[string]any{"type": "announce", "proofs": []string{standard}}), websocket.StatusPolicyViolation},
		{"a second spelling", frame(map[string]any{"type": "announce", "proofs": []string{loose}}), websocket.StatusPolicyViolation},
		{"a proof with a newline", frame(map[string]any{"type": "announce", "proofs": []string{proof[:20] + "\n" + proof[20:42]}}), websocket.StatusPolicyViolation},
		{"proofs not strings", text(`{"type":"announce","proofs":[1]}`), websocket.StatusPolicyViolation},
		{"a bad withdraw", frame(map[string]any{"type": "withdraw", "proofs": []string{"nope"}}), websocket.StatusPolicyViolation},
		{"1,001 links at once", frame(map[string]any{"type": "announce", "proofs": many}), websocket.StatusPolicyViolation},
		{"1,001 links in two announces", func(p *testProvider) {
			p.send(map[string]any{"type": "announce", "proofs": many[:shareLinksPerConnection]})
			// The same links again change nothing; one more is too many.
			p.send(map[string]any{"type": "announce", "proofs": many[:shareLinksPerConnection]})
			p.send(map[string]any{"type": "announce", "proofs": many[shareLinksPerConnection:]})
		}, websocket.StatusPolicyViolation},
		{"a head for a request never sent", frame(map[string]any{"type": "head", "req": 1, "status": 200, "size": 1}), websocket.StatusPolicyViolation},
		{"an end for request 0", frame(map[string]any{"type": "end", "req": 0}), websocket.StatusPolicyViolation},
		{"a head without req", frame(map[string]any{"type": "head", "status": 200, "size": 1}), websocket.StatusPolicyViolation},
		{"a req past 2^32", text(`{"type":"end","req":4294967296}`), websocket.StatusPolicyViolation},
		{"a negative req", text(`{"type":"end","req":-1}`), websocket.StatusPolicyViolation},
		{"a fractional req", text(`{"type":"end","req":1.5}`), websocket.StatusPolicyViolation},
		{"data for a request never sent", func(p *testProvider) { p.data(7, []byte("x")) }, websocket.StatusPolicyViolation},
		{"data for the largest request number", func(p *testProvider) { p.data(1<<32-1, nil) }, websocket.StatusPolicyViolation},
		{"a binary frame without its number", func(p *testProvider) {
			_ = p.raw(websocket.MessageBinary, []byte{0, 0, 1})
		}, websocket.StatusPolicyViolation},
		{"a binary frame over 64 KiB", func(p *testProvider) {
			_ = p.raw(websocket.MessageBinary, make([]byte, 4+shareChunkLimit+1))
		}, websocket.StatusMessageTooBig},
		{"a text frame over the limit", text(`{"type":"withdraw","proofs":[],"pad":"` + strings.Repeat("x", presentMessageLimit) + `"}`),
			websocket.StatusMessageTooBig},
	} {
		t.Run(c.name, func(t *testing.T) {
			st := newShareTest(t, shareTestHost)
			p := st.provider()
			c.send(p)
			if got := p.closed(); got != c.want {
				t.Fatalf("closed with %v, want %v", got, c.want)
			}
			st.share.mu.Lock()
			left := len(st.share.announced)
			st.share.mu.Unlock()
			if left != 0 {
				t.Fatalf("%d links stay announced by a closed connection", left)
			}
		})
	}
	// Exactly 1,000 links, a payload of exactly 64 KiB and empty announces are fine.
	st := newShareTest(t, shareTestHost)
	p := st.provider()
	p.send(map[string]any{"type": "announce", "proofs": many[:shareLinksPerConnection]})
	p.send(map[string]any{"type": "announce", "proofs": []string{}})
	p.send(map[string]any{"type": "announce"})
	p.send(map[string]any{"type": "withdraw", "proofs": []string{many[shareLinksPerConnection]}})
	_, last := testProof(fmt.Sprint("many ", shareLinksPerConnection-1))
	st.waitAnnounced(last, 1)
	_, id := testProof("many 0")
	visit := st.visit(context.Background(), id)
	get := p.expect("get")
	p.send(map[string]any{"type": "head", "req": get.Req, "status": 200, "size": shareChunkLimit})
	p.data(get.Req, make([]byte, shareChunkLimit))
	p.send(map[string]any{"type": "end", "req": get.Req})
	if r := waitVisit(t, visit); r.status != 200 || len(r.body) != shareChunkLimit {
		t.Fatalf("a full 64 KiB frame: %d, %d bytes, %v", r.status, len(r.body), r.err)
	}
}

// TestShareKeepsDevicesToTheirOwnRequests: request numbers belong to their
// connection, so a device cannot answer, or break, another one's requests.
func TestShareKeepsDevicesToTheirOwnRequests(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proofA, idA := testProof("device A")
	proofB, idB := testProof("device B")
	a, b := st.provider(), st.provider()
	a.announce(proofA)
	b.announce(proofB)
	st.waitAnnounced(idA, 1)
	st.waitAnnounced(idB, 1)

	// B's own request 1 ends; then A's request 1 runs.
	visitB := st.visit(context.Background(), idB)
	getB := b.expect("get")
	b.send(map[string]any{"type": "head", "req": getB.Req, "status": 410, "size": 0})
	b.send(map[string]any{"type": "end", "req": getB.Req})
	waitVisit(t, visitB)
	visitA := st.visit(context.Background(), idA)
	getA := a.expect("get")
	if getA.Req != getB.Req {
		t.Fatalf("A's request is %d, B's was %d: the test needs the same number", getA.Req, getB.Req)
	}
	a.send(map[string]any{"type": "head", "req": getA.Req, "status": 200, "size": 5})
	// B answers "its" request 1: its own, already ended, so nothing happens.
	b.send(map[string]any{"type": "head", "req": getA.Req, "status": 200, "size": 5})
	b.data(getA.Req, []byte("evil!"))
	b.send(map[string]any{"type": "end", "req": getA.Req})
	// And a number it was never sent closes B, not A.
	b.data(getA.Req+1, []byte("evil!"))
	if got := b.closed(); got != websocket.StatusPolicyViolation {
		t.Fatalf("B closed with %v", got)
	}
	a.data(getA.Req, []byte("hello"))
	a.send(map[string]any{"type": "end", "req": getA.Req})
	if r := waitVisit(t, visitA); r.status != 200 || string(r.body) != "hello" {
		t.Fatalf("A's visitor got %d %q %v", r.status, r.body, r.err)
	}
}

func TestShareLimitsRequestsPerLinkAndPerDevice(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proof1, id1 := testProof("limit 1")
	proof2, id2 := testProof("limit 2")
	proof3, id3 := testProof("limit 3")
	p := st.provider()
	p.announce(proof1, proof2, proof3)
	st.waitAnnounced(id3, 1)
	var visits []<-chan visitResult
	var gets []uint32
	for i := 0; i < shareGetsPerLink; i++ {
		visits = append(visits, st.visit(context.Background(), id1))
		gets = append(gets, p.expect("get").Req)
	}
	if r := waitVisit(t, st.visit(context.Background(), id1)); r.status != http.StatusTooManyRequests {
		t.Fatalf("visitor %d on one link: %d, want 429", shareGetsPerLink+1, r.status)
	}
	for i := 0; i < shareGetsPerProvider-shareGetsPerLink; i++ {
		visits = append(visits, st.visit(context.Background(), id2))
		gets = append(gets, p.expect("get").Req)
	}
	if r := waitVisit(t, st.visit(context.Background(), id3)); r.status != http.StatusTooManyRequests {
		t.Fatalf("request %d on one device: %d, want 429", shareGetsPerProvider+1, r.status)
	}
	// Another device holding the link takes what this one cannot.
	q := st.provider()
	q.announce(proof3)
	st.waitAnnounced(id3, 2)
	visit3 := st.visit(context.Background(), id3)
	get := q.expect("get")
	q.send(map[string]any{"type": "head", "req": get.Req, "status": 410, "size": 0})
	q.send(map[string]any{"type": "end", "req": get.Req})
	if r := waitVisit(t, visit3); r.status != http.StatusGone {
		t.Fatalf("the second device's visitor got %d", r.status)
	}
	for _, req := range gets {
		p.send(map[string]any{"type": "head", "req": req, "status": 410, "size": 0})
		p.send(map[string]any{"type": "end", "req": req})
	}
	for _, v := range visits {
		if r := waitVisit(t, v); r.status != http.StatusGone {
			t.Fatalf("a waiting visitor got %d", r.status)
		}
	}
	// Once they end, the link takes visitors again.
	again := st.visit(context.Background(), id1)
	get = p.expect("get")
	p.send(map[string]any{"type": "head", "req": get.Req, "status": 404, "size": 0})
	p.send(map[string]any{"type": "end", "req": get.Req})
	if r := waitVisit(t, again); r.status != http.StatusNotFound {
		t.Fatalf("after the limit: %d", r.status)
	}
}

func TestShareSpreadsVisitorsOverTheAnnouncingDevices(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("spread")
	served := make(chan string, 64)
	for _, name := range []string{"a", "b"} {
		p := st.provider()
		p.announce(proof)
		go func() {
			for {
				ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
				_, data, err := p.conn.Read(ctx)
				cancel()
				if err != nil {
					return
				}
				var m shareTestMessage
				_ = json.Unmarshal(data, &m)
				if m.Type == "get" {
					served <- name
					_ = p.raw(websocket.MessageText, []byte(fmt.Sprintf(`{"type":"head","req":%d,"status":410,"size":0}`, m.Req)))
					_ = p.raw(websocket.MessageText, []byte(fmt.Sprintf(`{"type":"end","req":%d}`, m.Req)))
				}
			}
		}()
	}
	st.waitAnnounced(id, 2)
	count := map[string]int{}
	for i := 0; i < 32; i++ {
		waitVisit(t, st.visit(context.Background(), id))
		count[<-served]++
	}
	if count["a"] == 0 || count["b"] == 0 {
		t.Fatalf("visitors went %v", count)
	}
}

func TestShareEndsStalledRequests(t *testing.T) {
	shortTransferDeadline(t, 300*time.Millisecond)
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("stall")
	p := st.provider()
	p.announce(proof)
	st.waitAnnounced(id, 1)

	// No head.
	visit := st.visit(context.Background(), id)
	get := p.expect("get")
	if r := waitVisit(t, visit); r.status != http.StatusGatewayTimeout {
		t.Fatalf("a device that never answered: %d, want 504", r.status)
	}
	if m := p.expect("cancel"); m.Req != get.Req {
		t.Fatalf("cancel %d, want %d", m.Req, get.Req)
	}
	// A stream that stops.
	visit = st.visit(context.Background(), id)
	get = p.expect("get")
	p.send(map[string]any{"type": "head", "req": get.Req, "status": 200, "size": 100})
	p.data(get.Req, make([]byte, 10))
	if r := waitVisit(t, visit); r.status != 200 || r.err == nil {
		t.Fatalf("a stalled stream: %d, err %v; want a cut body", r.status, r.err)
	}
	if m := p.expect("cancel"); m.Req != get.Req {
		t.Fatalf("cancel %d, want %d", m.Req, get.Req)
	}
}

// TestShareCutsAVisitorWhoStopsReading: a visitor who takes nothing cannot
// hold the device's connection, which other visitors share.
func TestShareCutsAVisitorWhoStopsReading(t *testing.T) {
	shortTransferDeadline(t, 2*time.Second)
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("stops reading")
	other, otherID := testProof("another link")
	p := st.provider()
	p.announce(proof, other)
	st.waitAnnounced(otherID, 1)

	host := strings.TrimPrefix(st.srv.URL, "http://")
	visitor, err := net.Dial("tcp", host)
	if err != nil {
		t.Fatal(err)
	}
	defer visitor.Close()
	fmt.Fprintf(visitor, "GET /bundle HTTP/1.1\r\nHost: %s.%s\r\n\r\n", id, shareTestHost)
	get := p.expect("get")
	p.send(map[string]any{"type": "head", "req": get.Req, "status": 200, "size": shareBundleLimit})
	// The device streams until the relay cancels; the visitor reads nothing.
	cancelled := make(chan shareTestMessage, 1)
	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(30*time.Second))
		defer cancel()
		for {
			_, data, err := p.conn.Read(ctx)
			if err != nil {
				close(cancelled)
				return
			}
			var m shareTestMessage
			_ = json.Unmarshal(data, &m)
			cancelled <- m
			return
		}
	}()
	chunk := make([]byte, shareChunkLimit)
	frame := append(binary.BigEndian.AppendUint32(nil, get.Req), chunk...)
	var m shareTestMessage
	sending := true
	for sent := 0; sending && sent < shareBundleLimit; sent += len(chunk) {
		select {
		case m = <-cancelled:
			sending = false
		default:
			if err := p.raw(websocket.MessageBinary, frame); err != nil {
				t.Fatalf("device write: %v", err)
			}
		}
	}
	if sending {
		m = <-cancelled
	}
	if m.Type != "cancel" || m.Req != get.Req {
		t.Fatalf("the relay sent %+v, want a cancel for %d", m, get.Req)
	}
	// The connection serves other visitors again.
	visit := st.visit(context.Background(), otherID)
	next := p.expect("get")
	if next.Link != otherID {
		t.Fatalf("get %+v", next)
	}
	p.send(map[string]any{"type": "head", "req": next.Req, "status": 410, "size": 0})
	p.send(map[string]any{"type": "end", "req": next.Req})
	if r := waitVisit(t, visit); r.status != http.StatusGone {
		t.Fatalf("the next visitor got %d", r.status)
	}
}

// streamingDevice answers every get at once with a bundle of the size given
// for its link, as fast as the relay reads, and ignores cancels: the relay
// keeps a device's other requests moving even so. Cancels go to cancels.
func streamingDevice(p *testProvider, sizes map[string]int, cancels chan<- uint32) {
	go func() {
		for {
			_, data, err := p.conn.Read(context.Background())
			if err != nil {
				return
			}
			var m shareTestMessage
			_ = json.Unmarshal(data, &m)
			if m.Type == "cancel" {
				cancels <- m.Req
				continue
			}
			if m.Type != "get" {
				continue
			}
			go func(req uint32, size int) {
				ctx := context.Background()
				head, _ := json.Marshal(map[string]any{"type": "head", "req": req, "status": 200, "size": size})
				if p.conn.Write(ctx, websocket.MessageText, head) != nil {
					return
				}
				chunk := make([]byte, shareChunkLimit)
				for sent := 0; sent < size; sent += len(chunk) {
					frame := append(binary.BigEndian.AppendUint32(nil, req), chunk[:min(len(chunk), size-sent)]...)
					if p.conn.Write(ctx, websocket.MessageBinary, frame) != nil {
						return
					}
				}
				end, _ := json.Marshal(map[string]any{"type": "end", "req": req})
				_ = p.conn.Write(ctx, websocket.MessageText, end)
			}(m.Req, sizes[m.Link])
		}
	}()
}

// stuckVisitor asks for id's bundle and never reads, with a small receive
// buffer so the sockets on the way take little of it.
func (st *shareTest) stuckVisitor(id string) {
	st.t.Helper()
	conn, err := net.Dial("tcp", strings.TrimPrefix(st.srv.URL, "http://"))
	if err != nil {
		st.t.Fatal(err)
	}
	st.t.Cleanup(func() { conn.Close() })
	_ = conn.(*net.TCPConn).SetReadBuffer(4096)
	fmt.Fprintf(conn, "GET /bundle HTTP/1.1\r\nHost: %s.%s\r\n\r\n", id, shareTestHost)
}

// TestShareKeepsALinkMovingPastVisitorsWhoDoNotRead: one connection carries
// all of a device's requests, so visitors who take nothing on one link must
// not hold up the device's other links.
func TestShareKeepsALinkMovingPastVisitorsWhoDoNotRead(t *testing.T) {
	// A write to a visitor times out after 10 s: what happens sooner is
	// the queue's doing. A 16 MiB pool: the stuck visitors' bundles fill
	// half of it, so each is cut at 4 MiB behind, the last one too.
	shortTransferDeadline(t, 40*time.Second)
	st := newShareTestWith(t, shareTestHost, func(s *shareRelay) { s.queueAll = 16 << 20 })
	stuckProof, stuck := testProof("visitors who do not read")
	proof, id := testProof("a visitor who reads")
	p := st.provider()
	p.announce(stuckProof, proof)
	st.waitAnnounced(id, 1)
	cancels := make(chan uint32, 64)
	// The reading visitor's bundle fits within queueLimit: however the
	// scheduler treats this process, the visitor is never a queue behind.
	streamingDevice(p, map[string]int{stuck: 16 << 20, id: 2 << 20}, cancels)
	for i := 0; i < shareGetsPerLink; i++ {
		st.stuckVisitor(stuck)
	}
	time.Sleep(300 * time.Millisecond)

	start := time.Now()
	r := waitVisit(t, st.visit(context.Background(), id))
	took := time.Since(start)
	t.Logf("the reading visitor took %v", took)
	if r.status != 200 || r.err != nil || len(r.body) != 2<<20 {
		t.Fatalf("the reading visitor got %d, %d bytes, %v", r.status, len(r.body), r.err)
	}
	if took > testtime.Slack(1500*time.Millisecond) {
		t.Fatalf("the reading visitor waited %v behind visitors of another link", took)
	}
	// Each stuck request fell a queue behind: it is cut and cancelled on the
	// device, and gives its place back, long before its write times out.
	deadline := time.After(testtime.Slack(3 * time.Second))
	for i := 0; i < shareGetsPerLink; i++ {
		select {
		case <-cancels:
		case <-deadline:
			t.Fatalf("%d of %d stuck requests were cancelled", i, shareGetsPerLink)
		}
	}
	st.share.mu.Lock()
	running, queued := st.share.running[stuck], st.share.queued.Load()
	st.share.mu.Unlock()
	if running != 0 || queued != 0 {
		t.Fatalf("after the cuts %d requests run on the stuck link and %d bytes wait", running, queued)
	}
}

// TestShareQueuesBoundWhatWaitsForVisitors: what waits for a visitor is
// bounded per request and in all, and when the shared bound is full the
// request furthest behind gives way to one that keeps up.
func TestShareQueuesBoundWhatWaitsForVisitors(t *testing.T) {
	const frame = 64 << 10
	s := newShareRelay(shareTestHost)
	s.queueLimit, s.queueAll = 4*frame, 3*frame
	request := func() *shareRequest {
		req := &shareRequest{failed: make(chan struct{}), ready: make(chan struct{}, 1)}
		s.requests[req] = struct{}{}
		return req
	}
	data := func() shareEvent { return shareEvent{data: make([]byte, frame)} }
	cut := func(req *shareRequest) bool {
		select {
		case <-req.failed:
			return true
		default:
			return false
		}
	}
	check := func(what string, queued int64) {
		t.Helper()
		if got := s.queued.Load(); got != queued {
			t.Fatalf("%s: %d bytes wait in all, want %d", what, got, queued)
		}
	}

	behind, keeping := request(), request()
	for i := 0; i < 3; i++ {
		s.enqueue(behind, data())
	}
	check("one request three frames behind", 3*frame)
	s.enqueue(keeping, shareEvent{status: http.StatusOK, size: 10 * frame})
	s.enqueue(keeping, data())
	if !cut(behind) || cut(keeping) || behind.held.Load() != 0 || keeping.held.Load() != frame {
		t.Fatalf("full: cut behind %v, keeping %v; held %d, %d",
			cut(behind), cut(keeping), behind.held.Load(), keeping.held.Load())
	}
	check("after the request furthest behind gave way", frame)
	// What the device still sends for a cut request is let go at once.
	s.enqueue(behind, data())
	check("after a frame for the cut request", frame)

	// A request that is itself furthest behind gives way.
	late := request()
	s.enqueue(late, data())
	s.enqueue(late, data())
	s.enqueue(late, data())
	if !cut(late) || cut(keeping) {
		t.Fatalf("full again: cut late %v, keeping %v", cut(late), cut(keeping))
	}
	check("after the late request gave way", frame)

	// A frame for a request already cut cuts nobody, even with the pool full.
	other := request()
	s.enqueue(other, data())
	s.enqueue(other, data())
	check("the pool full again", 3*frame)
	s.enqueue(late, data())
	if cut(other) || cut(keeping) || !late.stopped {
		t.Fatalf("a frame for a cut request: cut other %v, keeping %v; late stopped %v", cut(other), cut(keeping), late.stopped)
	}
	check("after a frame for a cut request with the pool full", 3*frame)
	s.cut(other)
	check("after the other request was cut", frame)

	// The handler takes and writes what waits, and its bytes are let go.
	head, ok := s.take(keeping)
	if !ok || head.status != http.StatusOK {
		t.Fatalf("first event %+v, %v", head, ok)
	}
	event, _ := s.take(keeping)
	s.release(keeping, event.held)
	check("after the handler wrote the frame", 0)

	// While half the pool is free, one request may run past queueLimit; once
	// half is held, a request past it is cut.
	s.queueAll = 64 * frame
	alone, crowd := request(), request()
	for i := 0; i < 8; i++ {
		s.enqueue(alone, data())
	}
	if cut(alone) {
		t.Fatal("a request was cut past queueLimit with the pool nearly empty")
	}
	for i := 0; i < 24; i++ {
		s.enqueue(crowd, data())
	}
	check("half the pool held", 32*frame)
	s.enqueue(alone, data())
	if !cut(alone) || !alone.stopped || cut(crowd) {
		t.Fatalf("half the pool held: cut alone %v (stopped %v), crowd %v", cut(alone), alone.stopped, cut(crowd))
	}
	check("after the request past queueLimit was cut", 24*frame)
}

// TestShareServesAVisitorSlowerThanTheDevice: on a relay with room, a visitor
// who reads slower than the device sends still gets a large bundle whole.
func TestShareServesAVisitorSlowerThanTheDevice(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("a slow visitor")
	p := st.provider()
	p.announce(proof)
	st.waitAnnounced(id, 1)
	const size = 16 << 20
	streamingDevice(p, map[string]int{id: size}, make(chan uint32, 8))

	// A fixed receive buffer, so most of what the visitor has not read waits
	// at the relay rather than in this machine's sockets. It stays above
	// loopback's 64 KiB segments: a buffer smaller than one segment leaves Linux 6.8
	// sending no window updates, and the transfer then moves one window per
	// 200 ms persist probe, too slow to finish in time.
	client := &http.Client{Transport: &http.Transport{
		DialContext: func(ctx context.Context, network, address string) (net.Conn, error) {
			conn, err := (&net.Dialer{}).DialContext(ctx, network, address)
			if err == nil {
				_ = conn.(*net.TCPConn).SetReadBuffer(256 << 10)
			}
			return conn, err
		},
	}}
	t.Cleanup(client.CloseIdleConnections)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(30*time.Second))
	defer cancel()
	req, _ := http.NewRequestWithContext(ctx, http.MethodGet, st.srv.URL+"/bundle", nil)
	req.Host = id + "." + shareTestHost
	resp, err := client.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	// At most 16 KiB a millisecond: far below what the device sends here.
	// The pause goes by what was read, not by reads, which the small
	// buffer makes many and short.
	buf := make([]byte, 16<<10)
	got, unpaced := 0, 0
	for {
		n, err := resp.Body.Read(buf)
		got += n
		if err == io.EOF {
			break
		}
		if err != nil {
			t.Fatalf("the slow visitor was cut after %d of %d bytes: %v", got, size, err)
		}
		for unpaced += n; unpaced >= len(buf); unpaced -= len(buf) {
			time.Sleep(time.Millisecond)
		}
	}
	if resp.StatusCode != 200 || got != size {
		t.Fatalf("the slow visitor got %d, %d of %d bytes", resp.StatusCode, got, size)
	}
}

// TestShareLimitsRequestsPerVisitorAddress: one address, counted behind a
// trusted proxy as the client it names, runs at most 32 requests across
// links and devices.
func TestShareLimitsRequestsPerVisitorAddress(t *testing.T) {
	saved := relayTrustedProxies
	t.Cleanup(func() { relayTrustedProxies = saved })
	var err error
	if relayTrustedProxies, err = parseTrustedProxies("127.0.0.1,::1"); err != nil {
		t.Fatal(err)
	}
	st := newShareTest(t, shareTestHost)
	var proofs, ids []string
	for i := 0; i < 5; i++ {
		proof, id := testProof(fmt.Sprint("address ", i))
		proofs, ids = append(proofs, proof), append(ids, id)
	}
	// Room on links and devices for more than one address takes.
	for i := 0; i < 3; i++ {
		st.provider().announce(proofs...)
	}
	st.waitAnnounced(ids[4], 3)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	from := func(address string) http.Header { return http.Header{"X-Forwarded-For": {address}} }
	running := func(address string) int {
		st.share.mu.Lock()
		defer st.share.mu.Unlock()
		return st.share.visitors[netip.MustParseAddr(address)]
	}
	waitRunning := func(address string, want int) {
		t.Helper()
		for deadline := time.Now().Add(testtime.Slack(10 * time.Second)); running(address) != want; time.Sleep(2 * time.Millisecond) {
			if time.Now().After(deadline) {
				t.Fatalf("%s runs %d requests, want %d", address, running(address), want)
			}
		}
	}
	for i := 0; i < shareGetsPerAddress; i++ {
		st.visitWith(ctx, ids[i/shareGetsPerLink], from("198.51.100.7"))
	}
	waitRunning("198.51.100.7", shareGetsPerAddress)
	if r := waitVisit(t, st.visitWith(ctx, ids[4], from("198.51.100.7"))); r.status != http.StatusTooManyRequests {
		t.Fatalf("request %d from one address: %d, want 429", shareGetsPerAddress+1, r.status)
	}
	st.visitWith(ctx, ids[4], from("198.51.100.8"))
	waitRunning("198.51.100.8", 1)
	cancel()
	waitRunning("198.51.100.7", 0)
}

// TestShareClosesDevicesThatStopAnsweringPings: a device that sleeps answers
// no ping, and its links stop taking visitors; one that answers stays.
func TestShareClosesDevicesThatStopAnsweringPings(t *testing.T) {
	st := newShareTestWith(t, shareTestHost, func(s *shareRelay) {
		s.pingEvery, s.pingWait = 50*time.Millisecond, 200*time.Millisecond
	})
	asleepProof, asleep := testProof("asleep")
	awakeProof, awake := testProof("awake")
	sleeper := st.provider()
	sleeper.announce(asleepProof)
	waker := st.provider()
	waker.announce(awakeProof)
	st.waitAnnounced(asleep, 1)
	st.waitAnnounced(awake, 1)
	// A busy device's pong may wait behind what it sends: this one never
	// reads, so it answers no ping, but it keeps sending.
	busyProof, busy := testProof("busy")
	busier := st.provider()
	busier.announce(busyProof)
	st.waitAnnounced(busy, 1)
	stop, stopped := make(chan struct{}), make(chan struct{})
	go func() {
		defer close(stopped)
		for {
			select {
			case <-stop:
				return
			case <-time.After(20 * time.Millisecond):
			}
			_ = busier.raw(websocket.MessageText, []byte(`{"type":"announce","proofs":[]}`))
		}
	}()
	// The client answers pings only while it reads: the sleeper never does.
	waker.conn.CloseRead(context.Background())
	st.waitAnnounced(asleep, 0)
	if r := waitVisit(t, st.visit(context.Background(), asleep)); r.status != http.StatusServiceUnavailable {
		t.Fatalf("the sleeping device's link: %d, want 503", r.status)
	}
	time.Sleep(500 * time.Millisecond)
	st.share.mu.Lock()
	awakeHeld, busyHeld := len(st.share.announced[awake]), len(st.share.announced[busy])
	st.share.mu.Unlock()
	if awakeHeld != 1 || busyHeld != 1 {
		t.Fatalf("the relay closed a device that answers its pings (%v) or keeps sending (%v)", awakeHeld == 0, busyHeld == 0)
	}
	// Once the busy device falls silent too, it goes.
	close(stop)
	<-stopped
	st.waitAnnounced(busy, 0)
}

func TestShareRefusesProvidersFromWebPages(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	_, id := testProof("origin")
	for _, origin := range []string{"https://" + id + "-p." + shareTestHost, "https://example.com", "null"} {
		ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
		_, resp, err := websocket.Dial(ctx, st.wsURL(shareProviderPath), &websocket.DialOptions{
			HTTPHeader: http.Header{"Origin": {origin}},
		})
		cancel()
		if err == nil || resp == nil || resp.StatusCode != http.StatusForbidden {
			t.Errorf("a provider from %s: %v, %v", origin, resp, err)
		}
	}
}

// TestShareProvidersCountAgainstTheConnectionLimits and never become rooms.
func TestShareProvidersCountAgainstTheConnectionLimits(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	local := relayAddress("127.0.0.1:1")
	roomsMu.Lock()
	before, roomsBefore := relayAddressCounts[local], len(rooms)
	roomsMu.Unlock()
	p := st.provider()
	proof, id := testProof("counted")
	p.announce(proof)
	st.waitAnnounced(id, 1)
	roomsMu.Lock()
	during, roomsDuring := relayAddressCounts[local], len(rooms)
	_, room := rooms["_share"]
	roomsMu.Unlock()
	if during != before+1 || roomsDuring != roomsBefore || room {
		t.Fatalf("a provider counted %d→%d connections and %d→%d rooms (room _share: %v)",
			before, during, roomsBefore, roomsDuring, room)
	}
	p.conn.Close(websocket.StatusNormalClosure, "")
	st.waitAnnounced(id, 0)
	for deadline := time.Now().Add(testtime.Slack(5 * time.Second)); ; time.Sleep(5 * time.Millisecond) {
		roomsMu.Lock()
		after := relayAddressCounts[local]
		roomsMu.Unlock()
		if after == before {
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("the provider's connection was not released: %d, want %d", after, before)
		}
	}

	full := "203.0.113.77"
	for i := 0; i < relayAddressConnectionLimit; i++ {
		ip := relayAddress(full + ":1")
		if !reserveRelayConnection(ip) {
			t.Fatalf("could not reserve slot %d", i+1)
		}
		t.Cleanup(func() { releaseRelayConnection(ip) })
	}
	r := httptest.NewRequest(http.MethodGet, shareProviderPath, nil)
	r.RemoteAddr = full + ":5678"
	r.Header.Set("Upgrade", "websocket")
	w := httptest.NewRecorder()
	st.share.handler(http.NotFoundHandler()).ServeHTTP(w, r)
	if w.Code != http.StatusTooManyRequests {
		t.Fatalf("a provider past the address limit: %d, want 429", w.Code)
	}
	// /_share/… is no room either.
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	_, resp, err := websocket.Dial(ctx, st.wsURL(shareProviderPath+"/x?role=consumer"), nil)
	if err == nil || resp == nil || resp.StatusCode != http.StatusNotFound {
		t.Fatalf("/_share/x: %v, %v", resp, err)
	}
	// The provider path answers on any host, a link's included.
	conn, err := net.Dial("tcp", strings.TrimPrefix(st.srv.URL, "http://"))
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	fmt.Fprintf(conn, "GET /_share HTTP/1.1\r\nHost: %s.%s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"+
		"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n", id, shareTestHost)
	if resp, err := http.ReadResponse(bufio.NewReader(conn), nil); err != nil || resp.StatusCode != http.StatusSwitchingProtocols {
		t.Fatalf("/_share on a link's name: %v %v", resp, err)
	}
}

func TestShareRefusesCrossSiteBundleReads(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	proof, id := testProof("cross-site")
	p := st.provider()
	p.announce(proof)
	st.waitAnnounced(id, 1)
	for _, site := range []string{"cross-site", "same-site", "none"} {
		resp := st.request(http.MethodGet, id+"."+shareTestHost, "/bundle", http.Header{"Sec-Fetch-Site": {site}})
		resp.Body.Close()
		if resp.StatusCode != http.StatusForbidden {
			t.Errorf("Sec-Fetch-Site %s: %d, want 403", site, resp.StatusCode)
		}
	}
	// None of them reached the device: its first get is the viewer's own.
	visit := st.visitWith(context.Background(), id, http.Header{"Sec-Fetch-Site": {"same-origin"}})
	get := p.expect("get")
	if get.Req != 1 {
		t.Fatalf("a refused read reached the device: req %d", get.Req)
	}
	p.send(map[string]any{"type": "head", "req": get.Req, "status": 410, "size": 0})
	p.send(map[string]any{"type": "end", "req": get.Req})
	if r := waitVisit(t, visit); r.status != http.StatusGone {
		t.Fatalf("the viewer's own read: %d", r.status)
	}
}

// TestShareWorkerKeepsTheArtifactPolicy: the page's service worker answers
// with the Artifact origin's policy (imprint/artifacts/origin.py) and its
// CDNs (imprint/artifacts/files.py), and the three scripts read paths and
// media types alike.
func TestShareWorkerKeepsTheArtifactPolicy(t *testing.T) {
	files, err := os.ReadFile(filepath.Join("..", "imprint", "artifacts", "files.py"))
	if err != nil {
		t.Fatal(err)
	}
	origin, err := os.ReadFile(filepath.Join("..", "imprint", "artifacts", "origin.py"))
	if err != nil {
		t.Fatal(err)
	}
	origin = bytes.ReplaceAll(origin, []byte("\r\n"), []byte("\n")) // a Windows checkout's line ends
	worker := string(shareServiceWorker)
	cdnBlock := regexp.MustCompile(`(?s)CDNS = \((.*?)\)`).FindSubmatch(files)
	if cdnBlock == nil {
		t.Fatal("files.py has no CDNS")
	}
	var cdns []string
	for _, m := range regexp.MustCompile(`'([^']+)'`).FindAllSubmatch(cdnBlock[1], -1) {
		cdns = append(cdns, string(m[1]))
	}
	workerCDNs := regexp.MustCompile(`(?s)const CDNS = (.*?);`).FindStringSubmatch(worker)
	if workerCDNs == nil {
		t.Fatal("sw.js has no CDNS")
	}
	var listed []string
	for _, m := range regexp.MustCompile(`'([^']*)'`).FindAllStringSubmatch(workerCDNs[1], -1) {
		listed = append(listed, strings.Fields(m[1])...)
	}
	if strings.Join(listed, " ") != strings.Join(cdns, " ") {
		t.Fatalf("sw.js CDNs %v, files.py %v", listed, cdns)
	}
	directives := func(block string, quotes string, own, cdn string) map[string]string {
		out := map[string]string{}
		for _, line := range strings.Split(block, "\n") {
			line = strings.TrimSuffix(strings.TrimSpace(line), ",")
			line = strings.TrimPrefix(line, "f")
			if len(line) < 2 || !strings.ContainsRune(quotes, rune(line[0])) || line[len(line)-1] != line[0] {
				continue
			}
			line = line[1 : len(line)-1]
			line = strings.ReplaceAll(strings.ReplaceAll(line, own, "'self'"), cdn, strings.Join(cdns, " "))
			name, value, _ := strings.Cut(line, " ")
			out[name] = value
		}
		return out
	}
	pyBlock := regexp.MustCompile(`(?s)\ndef policy\((.*?)\n\n\n`).FindSubmatch(origin)
	jsBlock := regexp.MustCompile(`(?s)const POLICY = \[(.*?)\]\.join`).FindStringSubmatch(worker)
	if pyBlock == nil || jsBlock == nil {
		t.Fatal("cannot find the policies")
	}
	py := directives(string(pyBlock[1]), `"'`, "{own}", "{cdns}")
	js := directives(jsBlock[1], "\"'`", "'self'", "${CDNS}")
	if len(py) < 10 {
		t.Fatalf("read %d directives from origin.py", len(py))
	}
	for name, value := range py {
		switch name {
		case "frame-ancestors":
			if js[name] != "${VIEWER}" {
				t.Errorf("frame-ancestors %q, want the viewer alone", js[name])
			}
		case "sandbox":
			if js[name] != "allow-scripts allow-same-origin" {
				t.Errorf("sandbox %q, want the frame's own flags", js[name])
			}
		default:
			if js[name] != value {
				t.Errorf("%s: sw.js %q, origin.py %q", name, js[name], value)
			}
		}
	}
	if len(js) != len(py) {
		t.Errorf("sw.js has %d directives, origin.py %d", len(js), len(py))
	}
	segment := regexp.MustCompile(`const SEGMENT = (/.*/);`)
	media := regexp.MustCompile(`const MEDIA = (/.*/);`)
	viewerSegment := segment.FindSubmatch(shareViewerScript)
	viewerMedia := media.FindSubmatch(shareViewerScript)
	if viewerSegment == nil || viewerMedia == nil {
		t.Fatal("viewer.js has no SEGMENT or MEDIA")
	}
	for name, script := range map[string][]byte{"bootstrap.js": shareBootstrapScript, "sw.js": shareServiceWorker} {
		if m := media.FindSubmatch(script); m == nil || !bytes.Equal(m[1], viewerMedia[1]) {
			t.Errorf("%s reads media types unlike viewer.js", name)
		}
	}
	if m := segment.FindSubmatch(shareBootstrapScript); m == nil || !bytes.Equal(m[1], viewerSegment[1]) {
		t.Error("bootstrap.js reads paths unlike viewer.js")
	}
	pyMedia := regexp.MustCompile(`MEDIA_TYPE = re\.compile\(r'(.*)'\)`).FindSubmatch(files)
	if pyMedia == nil || "/^"+string(pyMedia[1])+"$/" != strings.ReplaceAll(string(viewerMedia[1]), `\/`, "/") {
		t.Errorf("viewer.js MEDIA %s, files.py MEDIA_TYPE %s", viewerMedia[1], pyMedia)
	}
	if !bytes.Contains(shareBootstrapPage, []byte(`<script src="`+shareBootstrapPath+`">`)) ||
		!strings.Contains(worker, `'`+shareBootstrapPath+`'`) {
		t.Error("the bootstrap's script path differs between the relay, the page and the worker")
	}
}

func TestRelayPageDescribesPublicLinks(t *testing.T) {
	for _, want := range []string{"Public links", "only ciphertext", "keeps none of it"} {
		if !bytes.Contains(relayPage, []byte(want)) {
			t.Errorf("the relay page does not say %q", want)
		}
	}
}
