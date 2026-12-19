package cmd

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"log"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/hunter/imprint/internal/testtime"
	"nhooyr.io/websocket"
)

// Tokens as an operator generates them: secrets.token_urlsafe(32).
const (
	aliceToken = "q5Yv3Jx2mWnR8sKdT0bLhPzA7uEgC1oFiN4yVwX6eQ9"
	bobToken   = "Zk8_Ue2-Wq5Lr1Xc9Vb3Nm7Ah0Sd4Fg6Jh2Kl8Pt1Qy"
	carolToken = "M3n_B7v-C1x5Z9a2S6d0F4g8H3j7K1l5Q9w2E6r0Ty4"
)

// captureLog sends the relay's log to a buffer for the test.
func captureLog(t *testing.T) *bytes.Buffer {
	t.Helper()
	var buf bytes.Buffer
	log.SetOutput(&buf)
	t.Cleanup(func() { log.SetOutput(os.Stderr) })
	return &buf
}

// writeTokens writes the tokens file, moving its modification time on so a
// rewrite within the file system's clock granularity still reads as changed.
func writeTokens(t *testing.T, path, text string) {
	t.Helper()
	var before time.Time
	if info, err := os.Stat(path); err == nil {
		before = info.ModTime()
	}
	if err := os.WriteFile(path, []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
	if !before.IsZero() {
		later := before.Add(time.Second)
		if err := os.Chtimes(path, later, later); err != nil {
			t.Fatal(err)
		}
	}
}

// newTokenShareTest runs a relay that admits the tokens in a file it returns.
func newTokenShareTest(t *testing.T, text string) (*shareTest, string) {
	t.Helper()
	path := filepath.Join(t.TempDir(), "share-tokens")
	writeTokens(t, path, text)
	access, err := loadShareAccess(path)
	if err != nil {
		t.Fatal(err)
	}
	access.list.settle = 0 // the tests write the file whole; TestShareTokensFileRewrittenInPlace does not
	return newShareTestWith(t, shareTestHost, func(s *shareRelay) { s.access = access }), path
}

// dial opens /_share with an Authorization header, or none when empty.
func (st *shareTest) dial(authorization string) (*testProvider, *http.Response, error) {
	st.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	header := http.Header{}
	if authorization != "" {
		header.Set("Authorization", authorization)
	}
	conn, resp, err := websocket.Dial(ctx, st.wsURL(shareProviderPath), &websocket.DialOptions{HTTPHeader: header})
	if err != nil {
		return nil, resp, err
	}
	conn.SetReadLimit(-1)
	st.t.Cleanup(func() { conn.CloseNow() })
	return &testProvider{t: st.t, conn: conn}, resp, nil
}

func (st *shareTest) tokenProvider(token string) *testProvider {
	st.t.Helper()
	p, _, err := st.dial("Bearer " + token)
	if err != nil {
		st.t.Fatalf("a listed token was refused: %v", err)
	}
	return p
}

// serves checks that a provider answers a visitor of the link it announces.
func (st *shareTest) serves(p *testProvider, seed string) {
	st.t.Helper()
	proof, id := testProof(seed)
	p.announce(proof)
	st.waitAnnounced(id, 1)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(15*time.Second))
	defer cancel()
	visit := st.visit(ctx, id)
	get := p.expect("get")
	p.send(map[string]any{"type": "head", "req": get.Req, "status": 200, "size": 2})
	p.data(get.Req, []byte("ok"))
	p.send(map[string]any{"type": "end", "req": get.Req})
	if r := waitVisit(st.t, visit); r.status != 200 || string(r.body) != "ok" {
		st.t.Fatalf("a visitor of %s got %d %q, %v", seed, r.status, r.body, r.err)
	}
}

func TestShareTokensFileFormat(t *testing.T) {
	buf := captureLog(t)
	text := strings.Join([]string{
		"# people who may share",
		"",
		"alice " + aliceToken,
		"  bob\t" + bobToken + "  ",
		"carol " + carolToken + " extra",                   // three fields
		carolToken + " carol",                              // written the wrong way round
		"dave short-token-of-31-characters-xx",             // too short
		"erin " + aliceToken,                               // alice's token again
		"fr\x1bank " + carolToken,                          // a control character in the label
		"gus " + strings.Repeat("A", 513),                  // too long
		"hal " + strings.TrimSuffix(carolToken, "4") + "=", // not base64url
		"ivy",
	}, "\n")
	tokens, problems := parseShareTokens([]byte(text))
	if got := shareTokenLabels(tokens); got != "2 token(s), for alice, bob" {
		t.Fatalf("tokens = %s", got)
	}
	if len(problems) != 8 {
		t.Fatalf("%d problems, want 8: %q", len(problems), problems)
	}
	for _, problem := range problems {
		log.Print(problem)
	}
	for _, secret := range []string{aliceToken, bobToken, carolToken, "short-token-of-31", strings.Repeat("A", 40)} {
		if strings.Contains(buf.String(), secret) {
			t.Fatalf("a problem shows a token: %s", buf.String())
		}
	}
	if !strings.Contains(buf.String(), "line 6:") || !strings.Contains(buf.String(), "line 8 (erin): the same token as alice") {
		t.Fatalf("problems do not name their lines: %s", buf.String())
	}

	dir := t.TempDir()
	if _, err := loadShareAccess(filepath.Join(dir, "missing")); err == nil {
		t.Fatal("a missing tokens file let the relay start")
	}
	if _, err := loadShareAccess(dir); err == nil {
		t.Fatal("a directory as the tokens file let the relay start")
	}
}

func TestShareProviderNeedsAListedToken(t *testing.T) {
	buf := captureLog(t)
	st, _ := newTokenShareTest(t, "alice "+aliceToken+"\nbob "+bobToken+"\n")
	for name, c := range map[string]struct{ authorization, challenge string }{
		"no header":    {"", "Bearer"},
		"empty":        {"Bearer ", "Bearer"},
		"basic":        {"Basic " + aliceToken, "Bearer"},
		"wrong":        {"Bearer " + carolToken, `Bearer error="invalid_token"`},
		"prefix":       {"Bearer " + aliceToken[:40], `Bearer error="invalid_token"`},
		"longer":       {"Bearer " + aliceToken + "x", `Bearer error="invalid_token"`},
		"two at once":  {"Bearer " + aliceToken + " " + bobToken, `Bearer error="invalid_token"`},
		"label as one": {"Bearer alice", `Bearer error="invalid_token"`},
	} {
		_, resp, err := st.dial(c.authorization)
		if err == nil {
			t.Fatalf("%s: the relay upgraded a connection without a listed token", name)
		}
		if resp == nil || resp.StatusCode != http.StatusUnauthorized || resp.Header.Get("WWW-Authenticate") != c.challenge {
			t.Fatalf("%s: %v, want 401 with WWW-Authenticate %q", name, resp, c.challenge)
		}
	}
	st.share.mu.Lock()
	joined := len(st.share.providers)
	st.share.mu.Unlock()
	if joined != 0 {
		t.Fatalf("%d refused connections were recorded", joined)
	}
	// The scheme is case-insensitive, as HTTP has it.
	st.serves(st.tokenProvider(aliceToken), "alice")
	p, _, err := st.dial("bearer " + bobToken)
	if err != nil {
		t.Fatalf("a lower-case scheme was refused: %v", err)
	}
	st.serves(p, "bob")
	for _, secret := range []string{aliceToken, bobToken, carolToken} {
		if strings.Contains(buf.String(), secret) {
			t.Fatalf("the relay logged a token: %s", buf.String())
		}
	}
}

func TestShareTokensFileChanges(t *testing.T) {
	buf := captureLog(t)
	st, path := newTokenShareTest(t, "alice "+aliceToken+"\nbob "+bobToken+"\n")
	alice, bob := st.tokenProvider(aliceToken), st.tokenProvider(bobToken)
	if _, resp, err := st.dial("Bearer " + carolToken); err == nil || resp.StatusCode != http.StatusUnauthorized {
		t.Fatal("carol connected before she was listed")
	}

	// Listing a token admits it at the next upgrade, without a restart.
	writeTokens(t, path, "alice "+aliceToken+"\nbob "+bobToken+"\ncarol "+carolToken+"\n")
	st.serves(st.tokenProvider(carolToken), "carol")

	// Removing one closes its connections at the next check, here the
	// periodic one, and leaves the others.
	done := make(chan struct{})
	defer close(done)
	go st.share.watchLists(10*time.Millisecond, done)
	writeTokens(t, path, "alice "+aliceToken+"\ncarol "+carolToken+"\n")
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	_, _, err := bob.conn.Read(ctx)
	var closed websocket.CloseError
	if !errors.As(err, &closed) || closed.Code != websocket.StatusPolicyViolation || closed.Reason != shareTokenWithdrawn {
		t.Fatalf("bob's connection ended with %v, want %d %q", err, websocket.StatusPolicyViolation, shareTokenWithdrawn)
	}
	if _, resp, err := st.dial("Bearer " + bobToken); err == nil || resp.StatusCode != http.StatusUnauthorized {
		t.Fatal("bob connected again after his token was removed")
	}
	st.serves(alice, "alice")

	// A file that cannot be read keeps the tokens last read.
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	st.share.refreshTokens()
	st.serves(st.tokenProvider(aliceToken), "alice again")
	writeTokens(t, path, "alice "+aliceToken+"\n")
	st.share.refreshTokens()
	if _, resp, err := st.dial("Bearer " + carolToken); err == nil || resp.StatusCode != http.StatusUnauthorized {
		t.Fatal("carol connected after the file came back without her")
	}
	if !strings.Contains(buf.String(), "closing a connection of bob") || !strings.Contains(buf.String(), "keeping the 2 token(s) last read") {
		t.Fatalf("the log does not say what happened: %s", buf.String())
	}
	for _, secret := range []string{aliceToken, bobToken, carolToken} {
		if strings.Contains(buf.String(), secret) {
			t.Fatalf("the relay logged a token: %s", buf.String())
		}
	}
}

func TestShareOpenRelayTakesEveryDevice(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	if st.share.accessMode() != "open" {
		t.Fatalf("access %q, want open", st.share.accessMode())
	}
	p, _, err := st.dial("")
	if err != nil {
		t.Fatalf("an open relay refused a device without a token: %v", err)
	}
	st.serves(p, "open")
	p, _, err = st.dial("Bearer " + aliceToken)
	if err != nil {
		t.Fatalf("an open relay refused a device with a token: %v", err)
	}
	st.serves(p, "open with a token")
}

func TestRelayHealthReportsPublicLinksAccess(t *testing.T) {
	path := filepath.Join(t.TempDir(), "share-tokens")
	writeTokens(t, path, "alice "+aliceToken+"\n")
	access, err := loadShareAccess(path)
	if err != nil {
		t.Fatal(err)
	}
	tokened := newShareRelay(shareTestHost)
	tokened.access = access
	for want, share := range map[string]*shareRelay{"open": newShareRelay(shareTestHost), "token": tokened, "": nil} {
		rec := httptest.NewRecorder()
		relayHealthFor("v1.2.3", share, nil)(rec, httptest.NewRequest(http.MethodGet, "/health", nil))
		var fields map[string]any
		if err := json.Unmarshal(rec.Body.Bytes(), &fields); err != nil {
			t.Fatal(err)
		}
		got, ok := fields["public_links_access"]
		if want == "" && ok || want != "" && got != want {
			t.Fatalf("public_links_access = %v, want %q (%v)", got, want, fields)
		}
		if strings.Contains(rec.Body.String(), aliceToken) || strings.Contains(rec.Body.String(), "alice") {
			t.Fatalf("/health shows a token or a label: %s", rec.Body.String())
		}
	}
}

func TestRelayRefusesPublicLinksWithoutAnAccessRule(t *testing.T) {
	for _, c := range []struct {
		host, tokens string
		open         bool
		problem      string
	}{
		{"examplelinks.net", "", false, "--public-links needs to know who may share"},
		{"examplelinks.net", "/run/secrets/share-tokens", true, "exclude each other"},
		{"", "/run/secrets/share-tokens", false, "apply only with --public-links"},
		{"", "", true, "apply only with --public-links"},
		{"examplelinks.net", "/run/secrets/share-tokens", false, ""},
		{"examplelinks.net", "", true, ""},
		{"", "", false, ""},
	} {
		err := checkPublicLinksAccess(c.host, c.tokens, c.open)
		if c.problem == "" && err != nil || c.problem != "" && (err == nil || !strings.Contains(err.Error(), c.problem)) {
			t.Errorf("checkPublicLinksAccess(%q, %q, %v) = %v, want %q", c.host, c.tokens, c.open, err, c.problem)
		}
	}
}

// rewriteInPlace writes a file as `cat > file` does: emptied first, written
// after, with a check in between.
func rewriteInPlace(t *testing.T, path, text string, between func()) {
	t.Helper()
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_TRUNC, 0)
	if err != nil {
		t.Fatal(err)
	}
	between()
	if _, err := f.WriteString(text); err != nil {
		t.Fatal(err)
	}
	if err := f.Close(); err != nil {
		t.Fatal(err)
	}
	between()
}

func TestShareTokensFileRewrittenInPlace(t *testing.T) {
	buf := captureLog(t)
	both := "alice " + aliceToken + "\nbob " + bobToken + "\n"
	st, path := newTokenShareTest(t, both)
	st.share.access.list.settle = time.Second // far longer than a check takes, even on a loaded machine
	alice, bob := st.tokenProvider(aliceToken), st.tokenProvider(bobToken)
	held := func() int {
		st.share.access.mu.Lock()
		defer st.share.access.mu.Unlock()
		return len(st.share.access.tokens)
	}

	// Checks while the file is empty, and just after it is written again,
	// keep both tokens and close nobody.
	rewriteInPlace(t, path, both, func() {
		st.share.refreshTokens()
		if _, _, err := st.dial("Bearer " + aliceToken); err != nil {
			t.Fatalf("a token was refused while its file was rewritten: %v", err)
		}
		if held() != 2 {
			t.Fatalf("%d tokens held while the file was rewritten", held())
		}
	})
	st.serves(alice, "alice")
	st.serves(bob, "bob")

	// A removal written the same way applies at a check once the file settled.
	rewriteInPlace(t, path, "alice "+aliceToken+"\n", func() { st.share.refreshTokens() })
	if held() != 2 {
		t.Fatalf("a check right after the rewrite read it: %d tokens", held())
	}
	time.Sleep(1200 * time.Millisecond)
	st.share.refreshTokens()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	if _, _, err := bob.conn.Read(ctx); websocket.CloseStatus(err) != websocket.StatusPolicyViolation {
		t.Fatalf("bob's connection ended with %v once the file settled", err)
	}
	st.serves(alice, "alice again")
	if strings.Count(buf.String(), "closing a connection of") != 1 {
		t.Fatalf("connections closed while the file was rewritten: %s", buf.String())
	}
}

func TestRelayArgsTakeBothSpellingsAndRefuseUnknownShareFlags(t *testing.T) {
	got, err := relayArgs([]string{"--port=8431", "--public-links=examplelinks.net", "--public-links-tokens=/run/a=b",
		"--public-links-open", "--trusted-proxy", "10.0.0.0/8"})
	want := []string{"--port", "8431", "--public-links", "examplelinks.net", "--public-links-tokens", "/run/a=b",
		"--public-links-open", "--trusted-proxy", "10.0.0.0/8"}
	if err != nil || strings.Join(got, " ") != strings.Join(want, " ") {
		t.Fatalf("relayArgs = %q, %v; want %q", got, err, want)
	}
	got, err = relayArgs([]string{"--public-links-block=/run/share/share-block"})
	if err != nil || strings.Join(got, " ") != "--public-links-block /run/share/share-block" {
		t.Fatalf("relayArgs = %q, %v for the block list", got, err)
	}
	for _, arg := range []string{"--public-links-token", "--public-links-tokens-file=x", "--public-links-open=true",
		"--public-links-opn", "--public-linksx", "--public-links-blocks", "--public-links-blocklist=x"} {
		if _, err := relayArgs([]string{"--public-links", "examplelinks.net", arg}); err == nil {
			t.Errorf("relayArgs took %s", arg)
		}
	}
}
