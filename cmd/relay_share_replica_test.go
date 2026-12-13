package cmd

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"io"
	"os"
	"regexp"
	"strings"
	"testing"
)

// The pinned replayer: @rrweb/replay@2.4.0's dist/replay.umd.min.cjs and
// dist/style.min.css, byte for byte as npm publishes them.
const (
	rrwebReplaySHA256 = "a00646547cfc8bc7d1c45b274532921587c6938b27471583c79055adb466788f"
	rrwebStyleSHA256  = "334d222824ebab92111f7db3231829847443a86ae26326cf4f68d5c5fdee40f9"
)

func TestShareEmbedsThePinnedReplayerWithItsLicence(t *testing.T) {
	for name, c := range map[string]struct {
		body []byte
		want string
	}{
		"replay.umd.min.cjs": {shareReplayerScript, rrwebReplaySHA256},
		"style.min.css":      {shareReplayerStyle, rrwebStyleSHA256},
	} {
		sum := sha256.Sum256(c.body)
		if got := hex.EncodeToString(sum[:]); got != c.want {
			t.Errorf("%s: SHA-256 %s, want %s (the pinned @rrweb/replay 2.4.0)", name, got, c.want)
		}
	}
	// The UMD build sets the global the replica reads, and carries no
	// require() of anything outside it.
	if !bytes.Contains(shareReplayerScript, []byte(`g["rrwebReplay"] = f()`)) {
		t.Error("the replayer does not define the global rrwebReplay")
	}
	if regexp.MustCompile(`require\(["']`).Match(shareReplayerScript) {
		t.Error("the replayer requires another module")
	}
	licence, err := os.ReadFile("share/vendor/rrweb/LICENSE")
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.HasPrefix(licence, []byte("MIT License\n\nCopyright (c) 2018 Contributors (https://github.com/rrweb-io/rrweb/graphs/contributors)")) {
		t.Errorf("rrweb's licence is not beside it: %.80q", licence)
	}
}

// policyOf reads a Content-Security-Policy into its directives.
func policyOf(header string) map[string][]string {
	directives := map[string][]string{}
	for _, part := range strings.Split(header, ";") {
		fields := strings.Fields(part)
		if len(fields) > 0 {
			directives[fields[0]] = fields[1:]
		}
	}
	return directives
}

func TestShareServesTheReplicaOnThePageOriginOnly(t *testing.T) {
	st := newShareTest(t, shareTestHost)
	_, id := testProof("replica")
	viewer, page := id+"."+shareTestHost, id+"-p."+shareTestHost
	// The viewer's policy is the one it had before Presentations.
	viewerPolicy := "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; " +
		"frame-src https://" + page + "; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
	bootstrapPolicy := st.share.bootstrapPolicy(id)
	replicaPolicy := st.share.replicaPolicy(id)
	for _, c := range []struct {
		method, host, path string
		status             int
		media              string
		body               []byte
		policy             string
	}{
		{"GET", page, "/.imprint/replica", 200, "text/html; charset=utf-8", shareReplicaPage, replicaPolicy},
		{"HEAD", page, "/.imprint/replica", 200, "text/html; charset=utf-8", nil, replicaPolicy},
		{"GET", page, "/.imprint/replica?x=1", 200, "text/html; charset=utf-8", shareReplicaPage, replicaPolicy},
		{"GET", page, "/.imprint/replica.js", 200, "text/javascript; charset=utf-8", shareReplicaScript, bootstrapPolicy},
		{"GET", page, "/.imprint/present.js", 200, "text/javascript; charset=utf-8", sharePresentScript, bootstrapPolicy},
		{"GET", page, "/.imprint/rrweb-replay.js", 200, "text/javascript; charset=utf-8", shareReplayerScript, bootstrapPolicy},
		{"GET", page, "/.imprint/rrweb-replay.css", 200, "text/css; charset=utf-8", shareReplayerStyle, bootstrapPolicy},
		{"POST", page, "/.imprint/replica", 404, "text/plain; charset=utf-8", nil, bootstrapPolicy},
		{"GET", page, "/.imprint/replica/", 404, "text/plain; charset=utf-8", nil, bootstrapPolicy},
		{"GET", page, "/.imprint/replica.html", 404, "text/plain; charset=utf-8", nil, bootstrapPolicy},
		{"GET", page, "/present.js", 404, "text/plain; charset=utf-8", nil, bootstrapPolicy},
		{"GET", viewer, "/present.js", 200, "text/javascript; charset=utf-8", sharePresentScript, viewerPolicy},
		{"GET", viewer, "/.imprint/replica", 404, "text/plain; charset=utf-8", nil, viewerPolicy},
		{"GET", viewer, "/.imprint/replica.js", 404, "text/plain; charset=utf-8", nil, viewerPolicy},
		{"GET", viewer, "/.imprint/present.js", 404, "text/plain; charset=utf-8", nil, viewerPolicy},
		{"GET", viewer, "/.imprint/rrweb-replay.js", 404, "text/plain; charset=utf-8", nil, viewerPolicy},
		{"GET", viewer, "/.imprint/rrweb-replay.css", 404, "text/plain; charset=utf-8", nil, viewerPolicy},
		{"GET", viewer, "/", 200, "text/html; charset=utf-8", shareViewerPage, viewerPolicy},
		{"GET", shareTestHost, "/.imprint/replica", 404, "", nil, ""},
	} {
		resp := st.request(c.method, c.host, c.path, nil)
		body, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		h := resp.Header
		if resp.StatusCode != c.status || (c.media != "" && h.Get("Content-Type") != c.media) ||
			(c.body != nil && !bytes.Equal(body, c.body)) {
			t.Errorf("%s %s%s = %d %q %.60q", c.method, c.host, c.path, resp.StatusCode, h.Get("Content-Type"), body)
		}
		if c.host == shareTestHost {
			continue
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
		if c.status == 200 && strings.HasPrefix(c.media, "text/javascript") && h.Get("Cross-Origin-Resource-Policy") != "same-origin" {
			t.Errorf("%s %s%s: a script other sites may load", c.method, c.host, c.path)
		}
	}
}

func TestShareReplicaPolicyRunsOnlyTheRelaysScripts(t *testing.T) {
	for _, host := range []string{shareTestHost, "share.localhost:8431"} {
		s := newShareRelay(host)
		_, id := testProof("replica policy")
		page, viewer := s.origin(id, true), s.origin(id, false)
		policy := policyOf(s.replicaPolicy(id))
		want := []string{page + "/.imprint/rrweb-replay.js", page + "/.imprint/present.js", page + "/.imprint/replica.js"}
		if got := policy["script-src"]; strings.Join(got, " ") != strings.Join(want, " ") {
			t.Errorf("%s: script-src %q, want the relay's three files alone %q", host, got, want)
		}
		if got := policy["default-src"]; len(got) != 1 || got[0] != "'none'" {
			t.Errorf("%s: default-src %q", host, got)
		}
		// No connections, frames or workers: default-src 'none' answers them.
		for _, directive := range []string{"connect-src", "frame-src", "child-src", "worker-src", "object-src", "manifest-src"} {
			if got, ok := policy[directive]; ok {
				t.Errorf("%s: %s %q, want none of its own", host, directive, got)
			}
		}
		for directive, want := range map[string]string{
			"style-src":       "'self' 'unsafe-inline' blob: " + shareArtifactCDNs,
			"font-src":        "'self' data: blob: " + shareArtifactCDNs,
			"img-src":         "'self' data: blob: " + shareArtifactCDNs,
			"media-src":       "'self' data: blob:",
			"base-uri":        "'none'",
			"form-action":     "'none'",
			"frame-ancestors": viewer,
			"sandbox":         "allow-scripts allow-same-origin",
		} {
			if got := strings.Join(policy[directive], " "); got != want {
				t.Errorf("%s: %s %q, want %q", host, directive, got, want)
			}
		}
	}
}

func TestShareServiceWorkerLeavesTheReplicaToTheRelay(t *testing.T) {
	worker := string(shareServiceWorker)
	start := strings.Index(worker, "const RELAY_PATHS = new Set([")
	if start < 0 {
		t.Fatal("sw.js names no RELAY_PATHS")
	}
	set := worker[start : start+strings.Index(worker[start:], "]);")]
	for _, path := range []string{shareReplicaPath, shareReplicaScriptPath, sharePresentScriptPath,
		shareReplayerScriptPath, shareReplayerStylePath, shareBootstrapPath} {
		if !strings.Contains(set, "'"+path+"'") {
			t.Errorf("sw.js answers %s itself, which the relay serves", path)
		}
	}
	// The replica's policy repeats the Artifact's CDNs as sw.js lists them.
	cdns := regexp.MustCompile(`const CDNS = '([^']*)' \+\s*'([^']*)';`).FindStringSubmatch(worker)
	if cdns == nil || cdns[1]+cdns[2] != shareArtifactCDNs {
		t.Errorf("sw.js CDNS %q, the replica's %q", cdns, shareArtifactCDNs)
	}
}

func TestSharePagesLoadThePresentationScripts(t *testing.T) {
	viewer := string(shareViewerPage)
	if p, v := strings.Index(viewer, `<script src="/present.js"></script>`), strings.Index(viewer, `<script src="/viewer.js"></script>`); p < 0 || v < p {
		t.Error("the viewer does not load present.js before viewer.js")
	}
	replica := string(shareReplicaPage)
	at := -1
	for _, src := range []string{shareReplayerScriptPath, sharePresentScriptPath, shareReplicaScriptPath} {
		next := strings.Index(replica, `<script src="`+src+`"></script>`)
		if next <= at {
			t.Errorf("the replica does not load %s in order", src)
		}
		at = next
	}
	if strings.Count(replica, "<script") != 3 {
		t.Error("the replica page has a script of its own")
	}
	if !strings.Contains(replica, `<link rel="stylesheet" href="`+shareReplayerStylePath+`">`) {
		t.Error("the replica does not load the replayer's stylesheet")
	}
}
