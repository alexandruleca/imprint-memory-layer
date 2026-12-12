package cmd

import (
	"context"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/hunter/imprint/internal/testtime"
)

// newBlockShareTest runs an open relay that takes down the links a block
// list names, and returns the list's path.
func newBlockShareTest(t *testing.T, text string) (*shareTest, string) {
	t.Helper()
	path := filepath.Join(t.TempDir(), "share-block")
	writeTokens(t, path, text)
	blocks, err := loadShareBlocks(path)
	if err != nil {
		t.Fatal(err)
	}
	blocks.list.settle = 0 // the tests write the list whole; TestShareBlockListRewrittenInPlace does not
	return newShareTestWith(t, shareTestHost, func(s *shareRelay) { s.blocks = blocks }), path
}

// takenDown checks that a visitor of id gets the operator's 410.
func (st *shareTest) takenDown(id string) {
	st.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(10*time.Second))
	defer cancel()
	r := waitVisit(st.t, st.visit(ctx, id))
	if r.status != http.StatusGone || r.header.Get("Imprint-Share-Ended") != "taken-down" ||
		!strings.Contains(string(r.body), "taken down by the relay's operator") ||
		r.header.Get("Cache-Control") != "no-store, no-transform" {
		st.t.Fatalf("a visitor of %s got %d %q %v, want the operator's 410", id, r.status, r.body, r.header)
	}
}

// answers serves one visitor of a link the provider announced.
func (st *shareTest) answers(p *testProvider, id, body string) {
	st.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(15*time.Second))
	defer cancel()
	visit := st.visit(ctx, id)
	get := p.expect("get")
	if get.Link != id {
		st.t.Fatalf("the relay asked for %s, want %s", get.Link, id)
	}
	p.send(map[string]any{"type": "head", "req": get.Req, "status": 200, "size": len(body)})
	p.data(get.Req, []byte(body))
	p.send(map[string]any{"type": "end", "req": get.Req})
	if r := waitVisit(st.t, visit); r.status != 200 || string(r.body) != body || r.header.Get("Imprint-Share-Ended") != "" {
		st.t.Fatalf("a visitor of %s got %d %q", id, r.status, r.body)
	}
}

func TestShareBlockListFormat(t *testing.T) {
	_, a := testProof("a")
	_, b := testProof("b")
	_, c := testProof("c")
	text := strings.Join([]string{
		"# taken down",
		"",
		a,
		"  " + strings.ToUpper(b) + "  # phishing, reported 2026-12-12",
		c + "-p",
		a,                                 // twice
		a[:23],                            // too short
		a + "x",                           // too long
		strings.Replace(a, a[:1], "1", 1), // a digit no id has
		c + " " + b,                       // two ids on a line
		"https://" + a + ".examplelinks.net/#key",
		"*",
	}, "\n")
	ids, problems := parseShareBlocks([]byte(text))
	if len(ids) != 3 {
		t.Fatalf("ids = %v, want %s, %s and %s", ids, a, b, c)
	}
	for _, id := range []string{a, b, c} {
		if _, held := ids[id]; !held {
			t.Fatalf("%s is not taken down: %v", id, ids)
		}
	}
	if len(problems) != 6 || !strings.HasPrefix(problems[0], "line 7 is not a link id") {
		t.Fatalf("problems = %q", problems)
	}
	dir := t.TempDir()
	if _, err := loadShareBlocks(filepath.Join(dir, "missing")); err == nil {
		t.Fatal("a missing block list let the relay start")
	}
}

func TestShareTakesDownBlockedLinks(t *testing.T) {
	buf := captureLog(t)
	blocked, blockedID := testProof("reported")
	kept, keptID := testProof("kept")
	st, path := newBlockShareTest(t, "# taken down\n")
	p := st.provider()
	p.announce(blocked, kept)
	st.waitAnnounced(keptID, 1)
	st.answers(p, blockedID, "before")

	// Listed: its visitors get the operator's 410 at the next visit, and the
	// device is not asked; the other link goes on. A malformed line blocks
	// nothing more.
	writeTokens(t, path, "# taken down\nnot-a-link-id\n"+blockedID+"\n")
	st.takenDown(blockedID)
	st.answers(p, keptID, "kept") // the next frame the device gets is this link's get
	// Announcing it again changes nothing.
	p.announce(blocked)
	st.takenDown(blockedID)
	st.answers(p, keptID, "kept again")
	// Its page's name keeps serving the static bootstrap, which the viewer's
	// 410 clears.
	if resp := st.request(http.MethodGet, blockedID+"-p."+shareTestHost, "/", nil); resp.StatusCode != 200 {
		t.Fatalf("the taken-down link's page origin answered %d", resp.StatusCode)
	} else {
		resp.Body.Close()
	}

	// A list that cannot be read keeps the links last read.
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	st.takenDown(blockedID)

	// Removed: the link works again, without the device announcing it again.
	writeTokens(t, path, "# taken down\n")
	st.answers(p, blockedID, "after")
	log := buf.String()
	for _, want := range []string{"line 2 is not a link id", "keeping the 1 link(s) last read", "read " + path + " again: 0 link(s)"} {
		if !strings.Contains(log, want) {
			t.Fatalf("the log does not say %q: %s", want, log)
		}
	}
}

// A list rewritten in place is empty for a moment: a check then lifts no
// takedown, and the list is read once it has settled.
func TestShareBlockListRewrittenInPlace(t *testing.T) {
	buf := captureLog(t)
	first, firstID := testProof("first")
	second, secondID := testProof("second")
	both := firstID + "\n" + secondID + "\n"
	st, path := newBlockShareTest(t, both)
	st.share.blocks.list.settle = time.Second // far longer than a check takes, even on a loaded machine
	p := st.provider()
	p.announce(first, second)
	st.waitAnnounced(secondID, 1)

	rewriteInPlace(t, path, both, func() {
		st.share.refreshBlocks()
		st.takenDown(firstID)
		st.takenDown(secondID)
	})

	// Lifting one, written the same way, applies at a check once the list settled.
	rewriteInPlace(t, path, firstID+"\n", func() {
		st.share.refreshBlocks()
		st.takenDown(secondID)
	})
	time.Sleep(1200 * time.Millisecond)
	st.share.refreshBlocks()
	st.takenDown(firstID)
	st.answers(p, secondID, "back")
	if n := strings.Count(buf.String(), "share block list: read "); n != 1 {
		t.Fatalf("the list was read %d times while it was rewritten: %s", n, buf.String())
	}
}

func TestShareTakedownCutsVisitorsMidway(t *testing.T) {
	proof, id := testProof("midway")
	st, path := newBlockShareTest(t, "")
	done := make(chan struct{})
	defer close(done)
	go st.share.watchLists(10*time.Millisecond, done)
	p := st.provider()
	p.announce(proof)
	st.waitAnnounced(id, 1)
	ctx, cancel := context.WithTimeout(context.Background(), testtime.Slack(15*time.Second))
	defer cancel()
	visit := st.visit(ctx, id)
	get := p.expect("get")
	p.send(map[string]any{"type": "head", "req": get.Req, "status": 200, "size": 2 * shareChunkLimit})
	p.data(get.Req, make([]byte, shareChunkLimit))

	// The periodic check finds the takedown; the visitor's response is cut
	// and the device told to stop.
	writeTokens(t, path, id+"\n")
	if m := p.expect("cancel"); m.Req != get.Req {
		t.Fatalf("cancel for %d, want %d", m.Req, get.Req)
	}
	if r := waitVisit(t, visit); r.err == nil && len(r.body) == 2*shareChunkLimit {
		t.Fatalf("the visitor got the whole bundle of a link taken down midway: %d", r.status)
	}
	st.takenDown(id)
}
