package cmd

// The visitor's side of a Presentation (ADR 0418, docs/public-link-channels.md):
// the viewer opens the sealed channel with present.js, and a replica page on
// the link's page origin replays the person's view with rrweb's replayer,
// pinned to @rrweb/replay 2.4.0 and embedded here, never fetched from a CDN.
//
// The replica runs on the page origin, not the viewer's, so the viewer's
// policy stays as it was and the key never reaches it: it gets only opened
// events. It reads the visitor's own copy of the files from that origin's
// Cache Storage and gives them to the replayed page by blob: addresses,
// since Chromium does not route the replayer's about:blank frame through the
// origin's service worker.

import (
	_ "embed"
	"net/http"
)

// The replayer as npm publishes it: dist/replay.umd.min.cjs (the global
// rrwebReplay) and dist/style.min.css of @rrweb/replay@2.4.0, whose tarball's
// integrity is sha512-Czh3EA5gVVi597MXc1dqdOrMw0bSUWy6UJ5xB1vQQ7TVDETWZp0fkI/2apK1F37dk4lzDaMRWmjrXLLjZy0s7Q==.
// Its licence is share/vendor/rrweb/LICENSE; the files' SHA-256 are checked
// in relay_share_replica_test.go, so a change to them is a deliberate one.
var (
	//go:embed share/vendor/rrweb/replay.umd.min.cjs
	shareReplayerScript []byte
	//go:embed share/vendor/rrweb/style.min.css
	shareReplayerStyle []byte
	//go:embed share/present.js
	sharePresentScript []byte
	//go:embed share/replica.html
	shareReplicaPage []byte
	//go:embed share/replica.js
	shareReplicaScript []byte
)

const (
	shareReplicaPath         = "/.imprint/replica"
	shareReplicaScriptPath   = "/.imprint/replica.js"
	sharePresentScriptPath   = "/.imprint/present.js"
	shareReplayerScriptPath  = "/.imprint/rrweb-replay.js"
	shareReplayerStylePath   = "/.imprint/rrweb-replay.css"
	shareViewerPresentScript = "/present.js"
)

// shareArtifactCDNs are the CDNs an Artifact may load from, as
// imprint/artifacts/files.py CDNS lists them and share/sw.js repeats them.
const shareArtifactCDNs = "https://cdnjs.cloudflare.com https://cdn.jsdelivr.net https://unpkg.com " +
	"https://fonts.googleapis.com https://fonts.gstatic.com"

// replicaPolicy is the replica page's policy, which the replayer's
// about:blank frame inherits, so it is also what the replayed page may load:
//   - scripts: the relay's three files alone, by path, so nothing of the
//     Version (or anything an Artifact's script on this origin adds) runs
//     here; the replayed page runs none either, in its frame without scripts;
//   - styles, fonts, pictures and media: as the Artifact's own policy
//     allows (share/sw.js), and blob: for styles and fonts too, the
//     addresses of the visitor's copy of its files;
//   - no connections, frames or workers (default-src 'none'), framed only
//     by the link's viewer, with the viewer frame's own sandbox.
func (s *shareRelay) replicaPolicy(id string) string {
	page := s.origin(id, true)
	return "default-src 'none'; script-src " + page + shareReplayerScriptPath + " " + page + sharePresentScriptPath +
		" " + page + shareReplicaScriptPath + "; style-src 'self' 'unsafe-inline' blob: " + shareArtifactCDNs +
		"; font-src 'self' data: blob: " + shareArtifactCDNs + "; img-src 'self' data: blob: " + shareArtifactCDNs +
		"; media-src 'self' data: blob:; base-uri 'none'; form-action 'none'; frame-ancestors " + s.origin(id, false) +
		"; sandbox allow-scripts allow-same-origin"
}

// serveReplica answers the replica's files on a link's page origin; false
// for any other path. The caller has set the page origin's headers.
func (s *shareRelay) serveReplica(w http.ResponseWriter, path, id string) bool {
	switch path {
	case shareReplicaPath:
		w.Header().Set("Content-Security-Policy", s.replicaPolicy(id))
		serveShareFile(w, "text/html; charset=utf-8", shareReplicaPage)
	case shareReplicaScriptPath:
		serveShareFile(w, "text/javascript; charset=utf-8", shareReplicaScript)
	case sharePresentScriptPath:
		serveShareFile(w, "text/javascript; charset=utf-8", sharePresentScript)
	case shareReplayerScriptPath:
		serveShareFile(w, "text/javascript; charset=utf-8", shareReplayerScript)
	case shareReplayerStylePath:
		serveShareFile(w, "text/css; charset=utf-8", shareReplayerStyle)
	default:
		return false
	}
	return true
}
