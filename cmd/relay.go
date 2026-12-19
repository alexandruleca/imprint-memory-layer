package cmd

import (
	"bytes"
	"context"
	_ "embed"
	"encoding/json"
	"fmt"
	"html"
	"io"
	"log"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"os"
	"os/signal"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"

	"github.com/hunter/imprint/internal/output"
	"nhooyr.io/websocket"
)

type relayFrame struct {
	kind         websocket.MessageType
	data         []byte
	globalCharge int64 // bytes counted against the shared held budget
	from         netip.Addr
}

type relayRoom struct {
	provider *websocket.Conn
	consumer *websocket.Conn
	// A peer receives forwarded frames once ready: after the frames held for
	// it are written, so they arrive first and in order.
	providerReady, consumerReady bool
	// Frames the connected peer sent before the other one joined. Paired
	// devices connect at the same moment and the consumer opens the key
	// exchange; dropping that frame left both sides waiting for each other.
	held       []relayFrame
	heldBytes  int // includes frames being written to a newly joined peer
	heldFrames int
	closed     bool
	// A member was closed for a restart (a drain, here or on the instance
	// it came through): the other member gets 1012 as well.
	restart bool
	created time.Time
	mu      sync.Mutex
}

var (
	rooms              = make(map[string]*relayRoom)
	roomsMu            sync.Mutex
	relayConnections   int
	relayAddressCounts = make(map[netip.Addr]int)
	relayHeldBytes     atomic.Int64
	heldBudgetMu       sync.Mutex
	relayAddressHeld   = make(map[netip.Addr]int64)

	// Rooms both machines joined since this relay started: the sessions it
	// has relayed. Kept in memory like everything else, so a restart resets it.
	relayedSessions atomic.Int64
	relayStarted    = time.Now().UTC().Truncate(time.Second)

	// Proxies whose X-Forwarded-For names the client (--trusted-proxy):
	// admission and the waiting budget count that client, not the proxy.
	relayTrustedProxies []netip.Prefix

	// Cloudflare's edge ranges (--cloudflare): a client counted at one of
	// them is counted under the CF-Connecting-IP Cloudflare set (ADR 0420).
	relayCloudflare []netip.Prefix

	// A peer that stops reading or writing must not hold a transfer forever.
	// Progress re-arms the deadline every relayThroughputChunk bytes. Held
	// in a variable tests can shorten while rooms run (relayFrameTimeout).
	relayFrameNanos atomic.Int64
)

func init() { relayFrameNanos.Store(int64(2 * time.Minute)) }

// relayFrameTimeout is how long a transfer may make no progress at either end.
func relayFrameTimeout() time.Duration { return time.Duration(relayFrameNanos.Load()) }

// What a browser gets from the relay: what this server is, with no scripts
// or third-party requests unless the operator adds analytics (relayPageFor).
//
//go:embed relay.html
var relayPage []byte

// The relay page's consent banner: Google Analytics loads only after the
// visitor accepts (ADR 0194). The website asks with Volenti instead (ADR 0231).
//
//go:embed relay-consent.js
var relayConsent []byte

var ga4IDPattern = regexp.MustCompile(`^G-[A-Z0-9]+$`)

const (
	// Peers cap frames at 64 MiB (imprint/sync_ws.py MAX_FRAME_BYTES); this
	// leaves room for framing and refuses anything larger.
	relayMaxMessage = 80 << 20
	// A paired room forwards each message in pieces of this size, so a
	// connection holds one piece, not a whole message.
	relayThroughputChunk = 64 << 10
	// A room still waiting for its second peer after this long is closed.
	relayUnpairedTTL = time.Hour
	// Until both peers are in a room, a peer only opens the handshake. A
	// peer sending more than this before the other joins is disconnected.
	relayHeldLimit      = 1 << 20
	relayHeldFrameLimit = 64
	relayAllHeldLimit   = 32 << 20
	// Each waiting room may always hold this much for the key exchange, even
	// when the shared budget is full. One socket address may not fill the
	// shared pool alone.
	relayHeldRoomReserve  = 16 << 10
	relayHeldAddressShare = 4 << 20

	relayConnectionLimit        = 256
	relayAddressConnectionLimit = 64
	relayRoomLimit              = 128
	relayRoomIDLimit            = 128
)

// relayValueFlags are the relay's flags that take a value, as "--flag value"
// or "--flag=value"; relayShareFlags are every --public-links flag there is.
var (
	relayValueFlags = map[string]bool{
		"--public-links-api-origin": true, "--public-links-viewer-host": true,
		"--port": true, "--ga4-id": true, "--privacy-url": true, "--trusted-proxy": true, "--cloudflare": true,
		"--public-links": true, "--public-links-tokens": true, "--public-links-block": true,
		"--peers": true, "--peer-port": true, "--peer-secret": true, "--presentation-visitors": true,
		"--peer-tls-cert": true, "--peer-tls-key": true, "--peer-tls-ca": true,
	}
	relayShareFlags = map[string]bool{
		"--public-links-api-origin": true, "--public-links-viewer-host": true, "--public-links-embedded-viewer": true,
		"--public-links": true, "--public-links-tokens": true, "--public-links-open": true, "--public-links-block": true,
	}
)

// RelayUsage is the relay's part of the usage text: `istaryo --help` lists
// it among the commands and `istaryo relay --help` prints it alone.
const RelayUsage = `  istaryo relay [--port N] [--ga4-id G-…] [--privacy-url URL] [--trusted-proxy CIDR,…] [--cloudflare CIDR,…|@FILE]
                [--no-remote]
                [--public-links HOST (--public-links-tokens FILE | --public-links-open) [--public-links-block FILE]
                 [--public-links-api-origin HTTPS-ORIGIN] [--public-links-viewer-host HOST]
                 [--public-links-embedded-viewer] [--presentation-visitors N]]
                [--peers DNS-NAME --peer-tls-cert FILE --peer-tls-key FILE --peer-tls-ca FILE
                 [--peer-port N] [--peer-secret FILE [--peer-secret-optional]]]
                             Run the sync relay server; --ga4-id adds Google Analytics, behind a consent
                             banner, to its browser page; --privacy-url is the policy the banner links;
                             --trusted-proxy counts the clients behind those proxies by X-Forwarded-For;
                             --cloudflare counts a client at one of Cloudflare's ranges by CF-Connecting-IP;
                             --no-remote turns off /_remote, where browsers reach the devices they control;
                             --public-links names the sharing domain. --public-links-api-origin enables the
                             external viewer API on the public HTTPS relay origin. --public-links-viewer-host
                             allows a viewer suffix (repeatable, defaults to quentistaryo.com).
                             --public-links-embedded-viewer serves legacy links (wildcard DNS and TLS).
                             --public-links-tokens lets only devices with a token from FILE ("<label> <token>"
                             lines, reread when it changes) share, --public-links-open lets every device share;
                             --public-links-block takes down the link ids FILE lists, one per line;
                             --presentation-visitors lets N visitors follow one Presentation (50 by default);
                             --peers makes the instances DNS-NAME lists (such as tasks.<service>) act as one,
                             using mutual TLS 1.3 on the peer port (8431 by default).
                             --peer-secret adds deprecated HMAC inside TLS during migration.
                             --peer-secret-optional also accepts mTLS peers that have retired HMAC.
` + relayPKIUsage

// relayHelp reports whether args ask for the relay's usage: -h or --help,
// not as the value of a flag that takes one.
func relayHelp(args []string) bool {
	for i := 0; i < len(args); i++ {
		switch arg := args[i]; {
		case arg == "-h" || arg == "--help":
			return true
		case relayValueFlags[arg]:
			i++
		}
	}
	return false
}

// relayArgs spells every "--flag=value" of the relay's as "--flag value",
// and refuses a --public-links flag it does not know, one that takes no
// value given one, and a flag that takes a value given last with none: a
// mistyped security flag must not start a relay without it.
func relayArgs(args []string) ([]string, error) {
	out := make([]string, 0, len(args))
	for i, arg := range args {
		name, value, hasValue := strings.Cut(arg, "=")
		if strings.HasPrefix(name, "--peer") {
			switch {
			case name == "--peer-secret-optional" && !hasValue:
			case !relayValueFlags[name]:
				return nil, fmt.Errorf("invalid relay peer option %s", arg)
			case hasValue && value == "" || !hasValue && (i+1 == len(args) || args[i+1] == "" || strings.HasPrefix(args[i+1], "--")):
				return nil, fmt.Errorf("%s takes a value", name)
			}
		}
		if hasValue && relayValueFlags[name] {
			out = append(out, name, value)
			continue
		}
		if relayValueFlags[arg] && i == len(args)-1 {
			return nil, fmt.Errorf("%s takes a value", arg)
		}
		if (relayShareFlags[name] || name == "--no-remote") && hasValue {
			return nil, fmt.Errorf("%s takes no value", name)
		}
		if strings.HasPrefix(name, "--public-links") && !relayShareFlags[name] {
			return nil, fmt.Errorf("%s is not a flag of the relay's: Public links take --public-links <share host>, "+
				"--public-links-tokens <file>, --public-links-open and --public-links-block <file>", name)
		}
		out = append(out, arg)
	}
	return out, nil
}

func relayPort(flag string, values []string) int {
	if len(values) > 0 {
		if port, err := strconv.Atoi(values[0]); err == nil && port >= 1 && port <= 65535 {
			return port
		}
	}
	output.Fail(flag + " takes a port number from 1 to 65535")
	return 0
}

func Relay(args []string, version string) {
	// Asking for help prints the flags and starts nothing: a relay started by
	// accident on a server is a second relay nobody meant to run.
	if relayHelp(args) {
		fmt.Print("Usage:\n" + RelayUsage)
		return
	}
	if len(args) > 0 && args[0] == "pki" {
		if err := relayPKI(args[1:]); err != nil {
			output.Fail("relay pki: " + err.Error())
		}
		return
	}
	args, err := relayArgs(args)
	if err != nil {
		output.Fail(err.Error())
	}
	port := 8430
	ga4ID := ""
	privacyURL := ""
	publicLinks := ""
	var apiOrigin string
	var viewerHosts []string
	var embedded, apiSet bool
	tokensFile := ""
	openLinks := false
	blockFile := ""
	noRemote := false
	presentationVisitors, presentationVisitorsSet := presentVisitorsDefault, false
	var files peerFiles
	peersName, peerPort, peerPortSet := "", relayPeerPortDefault, false
	for i := 0; i < len(args); i++ {
		arg := args[i]
		if arg == "--port" {
			port = relayPort(arg, args[i+1:])
		}
		if arg == "--ga4-id" && i+1 < len(args) {
			ga4ID = args[i+1]
		}
		if arg == "--privacy-url" && i+1 < len(args) {
			privacyURL = args[i+1]
		}
		if arg == "--trusted-proxy" && i+1 < len(args) {
			prefixes, err := parseTrustedProxies(args[i+1])
			if err != nil {
				output.Fail("--trusted-proxy takes addresses or CIDR ranges, comma-separated: " + err.Error())
			}
			relayTrustedProxies = append(relayTrustedProxies, prefixes...)
		}
		if arg == "--cloudflare" && i+1 < len(args) {
			prefixes, err := parseCloudflareRanges(args[i+1])
			if err != nil {
				output.Fail("--cloudflare takes Cloudflare's ranges, comma-separated, or @FILE with one per line: " + err.Error())
			}
			relayCloudflare = append(relayCloudflare, prefixes...)
		}
		if arg == "--public-links-api-origin" {
			apiOrigin, apiSet = args[i+1], true
		}
		if arg == "--public-links-viewer-host" {
			viewerHosts = append(viewerHosts, args[i+1])
		}
		if arg == "--public-links-embedded-viewer" {
			embedded = true
		}
		if arg == "--public-links" {
			if i+1 >= len(args) {
				output.Fail("--public-links takes the share host, such as examplelinks.net")
			}
			host, err := parseShareHost(args[i+1])
			if err != nil {
				output.Fail("--public-links takes the share host, such as examplelinks.net: " + err.Error())
			}
			publicLinks = host
		}
		if arg == "--public-links-tokens" {
			if i+1 >= len(args) || args[i+1] == "" {
				output.Fail("--public-links-tokens takes the file that lists a share token per person")
			}
			tokensFile = args[i+1]
		}
		if arg == "--public-links-open" {
			openLinks = true
		}
		if arg == "--no-remote" {
			noRemote = true
		}
		if arg == "--public-links-block" {
			if i+1 >= len(args) || args[i+1] == "" {
				output.Fail("--public-links-block takes the file that lists the link ids taken down")
			}
			blockFile = args[i+1]
		}
		if arg == "--presentation-visitors" {
			n := 0
			if i+1 < len(args) {
				n, _ = strconv.Atoi(args[i+1])
			}
			if n < 1 || n > presentVisitorsAll {
				output.Fail(fmt.Sprintf("--presentation-visitors takes how many visitors may follow one Presentation, from 1 to %d", presentVisitorsAll))
			}
			presentationVisitors, presentationVisitorsSet = n, true
		}
		switch arg {
		case "--peers":
			peersName = args[i+1]
		case "--peer-tls-cert":
			files.cert = args[i+1]
		case "--peer-tls-key":
			files.key = args[i+1]
		case "--peer-tls-ca":
			files.ca = args[i+1]
		case "--peer-secret":
			files.secret = args[i+1]
		case "--peer-secret-optional":
			files.optional = true
		case "--peer-port":
			peerPort, peerPortSet = relayPort(arg, args[i+1:]), true
		}
		if relayValueFlags[arg] {
			i++
		}
	}
	if peersName == "" && (files != (peerFiles{}) || peerPortSet) {
		output.Fail("--peer-port, --peer-tls-* and --peer-secret apply only with --peers <dns name>")
	}
	if peersName != "" && peerPort == port {
		output.Fail("--peer-port must differ from --port: no proxy may reach the peer port")
	}
	if err := checkPublicLinksAccess(publicLinks, tokensFile, openLinks); err != nil {
		output.Fail(err.Error())
	}
	if (apiSet || embedded || len(viewerHosts) > 0) && publicLinks == "" {
		output.Fail("Viewer flags require --public-links")
	}
	if apiSet && apiOrigin == "" {
		output.Fail("--public-links-api-origin takes a public HTTPS origin")
	}
	if blockFile != "" && publicLinks == "" {
		output.Fail("--public-links-block applies only with --public-links <share host>")
	}
	if presentationVisitorsSet && publicLinks == "" {
		output.Fail("--presentation-visitors applies only with --public-links <share host>")
	}
	if ga4ID != "" && !ga4IDPattern.MatchString(ga4ID) {
		output.Fail("--ga4-id takes a GA4 measurement ID such as G-XXXXXXXXXX")
	}
	if privacyURL != "" && !validPrivacyURL(privacyURL) {
		output.Fail("--privacy-url takes an https:// address")
	}

	// Close rooms that never paired. Paired rooms live as long as their
	// transfer: closing them would cut off a large sync mid-stream.
	go func() {
		for {
			time.Sleep(5 * time.Minute)
			expireRelayRooms(time.Now())
		}
	}()

	var share *shareRelay
	if publicLinks != "" {
		share = newShareRelay(publicLinks)
		if err := share.configureViewer(apiOrigin, viewerHosts, embedded); err != nil {
			output.Fail(err.Error())
		}
		share.presentVisitors = presentationVisitors
	}
	if tokensFile != "" {
		access, err := loadShareAccess(tokensFile)
		if err != nil {
			output.Fail("--public-links-tokens: " + err.Error())
		}
		share.access = access
	}
	if blockFile != "" {
		blocks, err := loadShareBlocks(blockFile)
		if err != nil {
			output.Fail("--public-links-block: " + err.Error())
		}
		share.blocks = blocks
	}
	// The remote-control channel (ADR 0511), on unless --no-remote.
	var remote *remoteRelay
	if !noRemote {
		remote = newRemoteRelay()
	}
	var cluster *relayCluster
	if peersName != "" {
		auth, err := files.load(peersName)
		if err != nil {
			output.Fail(err.Error())
		}
		if files.secret != "" {
			log.Print("relay peers: --peer-secret is deprecated. Retire HMAC after the mutual TLS rollout.")
		}
		cluster = newRelayCluster(peersName, peerPort, auth, relayProcess{share: share, remote: remote})
		if share != nil {
			share.cluster = cluster
		}
		if remote != nil {
			remote.cluster = cluster
		}
	}
	handler := relayGate(relayServer(version, relayPageFor(ga4ID, privacyURL), share, remote))

	addr := fmt.Sprintf("0.0.0.0:%d", port)
	fmt.Println()
	output.Header("═══ Istaryo Relay ═══")
	fmt.Printf("  Listening on %s\n", addr)
	fmt.Printf("  Unpaired rooms expire after 1 hour\n")
	if ga4ID != "" {
		fmt.Printf("  Browser page reports views to Google Analytics %s once a visitor accepts\n", ga4ID)
	}
	if len(relayTrustedProxies) > 0 {
		fmt.Printf("  Counts clients by X-Forwarded-For from %d trusted proxy range(s)\n", len(relayTrustedProxies))
	}
	if len(relayCloudflare) > 0 {
		fmt.Printf("  Counts visitors from %d Cloudflare range(s) by CF-Connecting-IP\n", len(relayCloudflare))
	}
	if remote != nil {
		fmt.Printf("  Carries remote control between devices and their controllers on %s (--no-remote turns it off)\n", remotePath)
	} else {
		fmt.Printf("  Remote control is off (--no-remote): %s answers 404\n", remotePath)
	}
	if share != nil {
		if share.apiHost != "" {
			fmt.Printf("  Public links API v2 at https://%s%s\n", share.apiHost, visitorPrefix)
		}
		if share.embedded {
			fmt.Printf("  Embedded viewer at https://<id>.%s/ can read link keys. Configure --public-links-api-origin for independent viewing.\n", publicLinks)
		}
		if share.access == nil {
			fmt.Printf("  Lets every device that connects share Public links (--public-links-open)\n")
		} else {
			fmt.Printf("  Lets devices share Public links with the %s in %s\n",
				shareTokenLabels(share.access.tokens), tokensFile)
		}
		if share.blocks != nil {
			fmt.Printf("  Takes down the %d Public link(s) listed in %s\n", share.blocks.count(), blockFile)
		}
		fmt.Printf("  Lets up to %d visitors follow each Presentation (--presentation-visitors)\n", share.presentVisitors)
		go share.watchLists(shareListsCheck, nil)
	}

	listener, err := net.Listen("tcp", addr)
	if err != nil {
		output.Fail("Relay error: " + err.Error())
	}
	var peerServer *http.Server
	if cluster != nil {
		peerServer, err = cluster.listen(fmt.Sprintf("0.0.0.0:%d", peerPort), handler)
		if err != nil {
			output.Fail("Relay error on the peer port: " + err.Error())
		}
		relayClusterNow.Store(cluster)
		go cluster.run(nil)
		fmt.Printf("  Acts as one with the relay instances %s lists, over mutual TLS 1.3 on port %d\n", peersName, peerPort)
	}
	fmt.Printf("  Drains on SIGTERM: closes every connection with 1012 and ends within %s\n", relayDrainLimit)
	fmt.Println()

	server := &http.Server{
		Handler:           handler,
		ReadHeaderTimeout: 10 * time.Second,
		IdleTimeout:       time.Minute,
	}
	go func() {
		if err := server.Serve(listener); err != nil && err != http.ErrServerClosed {
			output.Fail("Relay error: " + err.Error())
		}
	}()
	relayUntilStopped(cluster)
	server.Close()
	if peerServer != nil {
		peerServer.Close()
	}
}

// relayUntilStopped returns once SIGTERM or an interrupt drained the relay,
// or at a second one.
func relayUntilStopped(cluster *relayCluster) {
	stop := make(chan os.Signal, 2)
	signal.Notify(stop, syscall.SIGTERM, os.Interrupt)
	<-stop
	log.Printf("Draining: closing every connection with 1012 (service restart)")
	drained := make(chan struct{})
	go func() {
		relayDrain(cluster, relayDrainLimit)
		close(drained)
	}()
	select {
	case <-drained:
	case <-stop:
	}
	log.Printf("Drained: %d connection(s) still open", relayActive())
}

// relayServer is the relay's whole HTTP side. Without share it serves
// /health, the browser page, the sync rooms and, with remote, /_remote;
// with share, also the share provider path and the share host's names
// (ADR 0412).
func relayServer(version string, page []byte, share *shareRelay, remote *remoteRelay) http.Handler {
	mux := relayMux(version, page, share, remote)
	if share == nil {
		return mux
	}
	return share.handler(mux)
}

// relayMux serves /health, the browser page, the sync rooms and /_remote
// (ADR 0511): never a room, and 404 without remote.
func relayMux(version string, page []byte, share *shareRelay, remote *remoteRelay) *http.ServeMux {
	mux := http.NewServeMux()
	mux.HandleFunc("/health", relayHealthFor(version, share, remote))
	mux.HandleFunc(remotePath, remoteHandler(remote, page))
	mux.HandleFunc(remotePath+"/", remoteHandler(remote, page))
	mux.HandleFunc("/", relayHandler(page))
	return mux
}

// relayPageFor adds the consent banner to the relay page when the operator
// passes a GA4 measurement ID: Google Analytics loads only after a visitor
// accepts, and the footer gains Cookie settings to change the choice. Every
// view is reported as the root or as /not-found (data-page-location="root"),
// so an address carrying a share code never leaves the browser. The banner
// links privacyURL when one is given; a self-hosted relay has its own policy.
func relayPageFor(ga4ID, privacyURL string) []byte {
	return withConsent(relayPage, ga4ID, privacyURL)
}

func withConsent(page []byte, ga4ID, privacyURL string) []byte {
	if ga4ID == "" {
		return page
	}
	script := fmt.Sprintf("<script data-ga4=\"%s\" data-page-location=\"root\" data-privacy=\"%s\">\n%s</script>\n</body>",
		ga4ID, html.EscapeString(privacyURL), relayConsent)
	return withCookieSettings(bytes.Replace(page, []byte("</body>"), []byte(script), 1))
}

// withCookieSettings adds the link that reopens the banner after the footer's
// last link. It finds the footer's </nav> by tags, not by the whitespace
// around them: a Windows checkout gives relay.html CRLF line endings.
func withCookieSettings(page []byte) []byte {
	footer := bytes.LastIndex(page, []byte("</footer>"))
	if footer < 0 {
		return page
	}
	end := bytes.LastIndex(page[:footer], []byte("</nav>"))
	if end < 0 {
		return page
	}
	at := len(bytes.TrimRight(page[:end], " \t\r\n"))
	link := ` <a href="#" data-consent-open data-track-ignore>Cookie settings</a>`
	out := make([]byte, 0, len(page)+len(link))
	out = append(out, page[:at]...)
	out = append(out, link...)
	return append(out, page[at:]...)
}

func validPrivacyURL(raw string) bool {
	u, err := url.Parse(raw)
	return err == nil && u.Scheme == "https" && u.Host != "" && u.User == nil
}

// serveRelayPage answers 404 off the root, so no other path, such as one
// carrying a share code, reads as a page of its own.
func serveRelayPage(w http.ResponseWriter, r *http.Request, page []byte) {
	status := http.StatusOK
	if r.URL.Path != "/" {
		status = http.StatusNotFound
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.WriteHeader(status)
	_, _ = w.Write(page)
}

// relayHealth reports liveness, the running release (a deploy waits for it),
// the number of open rooms and the sessions relayed since the relay started.
// Any origin may read it: the Imprint website shows it live.
func relayHealth(version string) http.HandlerFunc { return relayHealthFor(version, nil, nil) }

// relayHealthFor adds the share host when the relay serves Public links:
// devices offer links only through a relay that reports one. Beside it,
// whether sharing takes a token from the operator (ADR 0413). remote says
// whether it carries remote control on /_remote (ADR 0511).
func relayHealthFor(version string, share *shareRelay, remote *remoteRelay) http.HandlerFunc {
	remoteOn := remote != nil
	publicLinks, access, scope := "", "", ""
	var api int
	var embedded *bool
	var viewers []string
	if share != nil {
		publicLinks, access = share.host, share.accessMode()
		embedded = &share.embedded
		if share.apiHost != "" {
			api = 2
			scope = share.host
			if !share.embedded {
				publicLinks = ""
			}
			viewers = share.viewerHosts
		}
	}
	return func(w http.ResponseWriter, r *http.Request) {
		roomsMu.Lock()
		count := len(rooms)
		roomsMu.Unlock()
		// Among several instances (ADR 0415), which one answered and how many
		// others it sees; alone, the answer is as it always was.
		instance, peers := "", (*int)(nil)
		if c := relayClusterNow.Load(); c != nil {
			n := c.peerCount()
			instance, peers = relayInstance, &n
		}
		// A draining relay answers 503, so the proxy stops sending it clients.
		status, code := "ok", http.StatusOK
		if relayDraining.Load() {
			status, code = "draining", http.StatusServiceUnavailable
		}
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("Access-Control-Allow-Origin", "*")
		w.WriteHeader(code)
		_ = json.NewEncoder(w).Encode(struct {
			Status      string    `json:"status"`
			Version     string    `json:"version"`
			Rooms       int       `json:"rooms"`
			Sessions    int64     `json:"sessions"`
			Since       time.Time `json:"since"`
			Instance    string    `json:"instance,omitempty"`
			Peers       *int      `json:"peers,omitempty"`
			Remote      bool      `json:"remote"`
			PublicLinks string    `json:"public_links,omitempty"`
			Access      string    `json:"public_links_access,omitempty"`
			API         int       `json:"public_links_api_version,omitempty"`
			Embedded    *bool     `json:"public_links_embedded_viewer,omitempty"`
			Viewers     []string  `json:"public_links_viewer_hosts,omitempty"`
			Scope       string    `json:"public_links_scope,omitempty"`
		}{status, version, count, relayedSessions.Load(), relayStarted, instance, peers, remoteOn, publicLinks, access, api, embedded,
			viewers, scope})
	}
}

func relayHandler(page []byte) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		// Sync peers always open a WebSocket, and only they see protocol errors.
		if !strings.EqualFold(r.Header.Get("Upgrade"), "websocket") {
			serveRelayPage(w, r, page)
			return
		}
		relayPeer(w, r)
	}
}

func relayAddress(remote string) netip.Addr {
	host, _, _ := net.SplitHostPort(remote)
	ip, _ := netip.ParseAddr(host)
	// Use the socket peer. Treat IPv4 and IPv4-mapped IPv6 as one address.
	return ip.Unmap().WithZone("")
}

// parseTrustedProxies reads --trusted-proxy: addresses or CIDR ranges,
// comma-separated. An IPv4-mapped IPv6 range names the IPv4 range, as
// connections are counted under unmapped addresses.
func parseTrustedProxies(value string) ([]netip.Prefix, error) {
	var prefixes []netip.Prefix
	for _, item := range strings.Split(value, ",") {
		item = strings.TrimSpace(item)
		if item == "" {
			continue
		}
		if prefix, err := netip.ParsePrefix(item); err == nil {
			if prefix.Addr().Is4In6() && prefix.Bits() >= 96 {
				prefix = netip.PrefixFrom(prefix.Addr().Unmap(), prefix.Bits()-96)
			}
			prefixes = append(prefixes, prefix.Masked())
			continue
		}
		ip, err := netip.ParseAddr(item)
		if err != nil {
			return nil, fmt.Errorf("%q is neither an address nor a CIDR range", item)
		}
		ip = ip.Unmap().WithZone("")
		prefixes = append(prefixes, netip.PrefixFrom(ip, ip.BitLen()))
	}
	return prefixes, nil
}

// parseCloudflareRanges reads --cloudflare: Cloudflare's published ranges,
// comma-separated, or @FILE with one per line, where # starts a comment.
// Cloudflare changes them rarely, so the operator refreshes the file from
// https://www.cloudflare.com/ips/ and restarts the relay.
func parseCloudflareRanges(value string) ([]netip.Prefix, error) {
	if path, ok := strings.CutPrefix(value, "@"); ok {
		data, err := os.ReadFile(path)
		if err != nil {
			return nil, err
		}
		var items []string
		for _, line := range strings.Split(string(data), "\n") {
			line, _, _ = strings.Cut(line, "#")
			if line = strings.TrimSpace(line); line != "" {
				items = append(items, line)
			}
		}
		value = strings.Join(items, ",")
	}
	prefixes, err := parseTrustedProxies(value)
	if err == nil && len(prefixes) == 0 {
		err = fmt.Errorf("no ranges given")
	}
	return prefixes, err
}

func relayTrusted(ip netip.Addr) bool {
	for _, prefix := range relayTrustedProxies {
		if prefix.Contains(ip) {
			return true
		}
	}
	return false
}

// relayForwardedHops is how many X-Forwarded-For entries, from the right,
// the relay reads before it stops: more proxies than any deployment chains.
const relayForwardedHops = 16

// relayClientAddress is the address a connection is counted under. A socket
// from a trusted proxy is counted under the client its X-Forwarded-For names:
// the right-most entry that is not itself a trusted proxy, as each proxy
// appends the address it received from. Without one, or from any other
// socket, the socket address counts, whatever the header says. The header is
// read from the right one entry at a time, never split whole. A client that
// is one of Cloudflare's edges (--cloudflare) is counted as the visitor
// Cloudflare names.
func relayClientAddress(r *http.Request) netip.Addr {
	peer := relayAddress(r.RemoteAddr)
	if relayFromPeer(r) {
		// Another instance forwarded it, naming the client as it counted it
		// (ADR 0415): the last X-Forwarded-For entry.
		values := r.Header.Values("X-Forwarded-For")
		if len(values) > 0 {
			last := values[len(values)-1]
			if hop, err := netip.ParseAddr(strings.TrimSpace(last[strings.LastIndexByte(last, ',')+1:])); err == nil {
				return hop.Unmap().WithZone("")
			}
		}
		return peer
	}
	return relayBehindCloudflare(r, relayForwardedClient(r, peer))
}

// relayBehindCloudflare is the visitor Cloudflare names for a client counted
// at one of Cloudflare's edge addresses (--cloudflare). Cloudflare sets
// CF-Connecting-IP itself, replacing any a visitor sent, and only its edge
// connects from those ranges, so a visitor who reaches the server directly
// is counted at its own address whatever it sends. The relay trusts it only
// as one header holding one address.
func relayBehindCloudflare(r *http.Request, client netip.Addr) netip.Addr {
	if !relayInCloudflare(client) {
		return client
	}
	values := r.Header.Values("CF-Connecting-IP")
	if len(values) != 1 || len(values[0]) > 64 {
		return client
	}
	visitor, err := netip.ParseAddr(strings.TrimSpace(values[0]))
	if err != nil {
		return client
	}
	return visitor.Unmap().WithZone("")
}

func relayInCloudflare(ip netip.Addr) bool {
	for _, prefix := range relayCloudflare {
		if prefix.Contains(ip) {
			return true
		}
	}
	return false
}

// relayForwardedClient is the client a socket from peer is counted under
// by X-Forwarded-For, as relayClientAddress describes.
func relayForwardedClient(r *http.Request, peer netip.Addr) netip.Addr {
	if !relayTrusted(peer) {
		return peer
	}
	values := r.Header.Values("X-Forwarded-For")
	client, read := peer, 0
	for v := len(values) - 1; v >= 0; v-- {
		rest := values[v]
		for {
			if read == relayForwardedHops {
				return client
			}
			read++
			comma := strings.LastIndexByte(rest, ',')
			hop, err := netip.ParseAddr(strings.TrimSpace(rest[comma+1:]))
			if err != nil {
				// A hop nobody can parse: count the last proxy that vouched for it.
				return client
			}
			client = hop.Unmap().WithZone("")
			if !relayTrusted(client) {
				return client
			}
			if comma < 0 {
				break
			}
			rest = rest[:comma]
		}
	}
	return client
}

func reserveRelayConnection(ip netip.Addr) bool {
	roomsMu.Lock()
	defer roomsMu.Unlock()
	if relayConnections >= relayConnectionLimit || relayAddressCounts[ip] >= relayAddressConnectionLimit {
		return false
	}
	relayConnections++
	relayAddressCounts[ip]++
	return true
}

func releaseRelayConnection(ip netip.Addr) {
	roomsMu.Lock()
	defer roomsMu.Unlock()
	relayConnections--
	relayAddressCounts[ip]--
	if relayAddressCounts[ip] == 0 {
		delete(relayAddressCounts, ip)
	}
}

// close detaches the sockets and releases queued frames under room.mu. A batch
// already being written keeps its reservation until that write returns.
func (room *relayRoom) close() {
	room.closed = true
	room.provider, room.consumer = nil, nil
	room.releaseFrames(room.held)
	room.held = nil
}

func (room *relayRoom) releaseFrames(frames []relayFrame) {
	if len(frames) == 0 {
		return
	}
	bytes := 0
	var global int64
	byAddr := make(map[netip.Addr]int64)
	for _, frame := range frames {
		bytes += len(frame.data)
		global += frame.globalCharge
		if frame.globalCharge > 0 {
			byAddr[frame.from] += frame.globalCharge
		}
	}
	room.heldBytes -= bytes
	room.heldFrames -= len(frames)
	if global != 0 {
		relayHeldBytes.Add(-global)
	}
	if len(byAddr) == 0 {
		return
	}
	heldBudgetMu.Lock()
	for ip, n := range byAddr {
		relayAddressHeld[ip] -= n
		if relayAddressHeld[ip] <= 0 {
			delete(relayAddressHeld, ip)
		}
	}
	heldBudgetMu.Unlock()
}

func expireRelayRooms(now time.Time) {
	var expired []*websocket.Conn
	roomsMu.Lock()
	for id, room := range rooms {
		room.mu.Lock()
		if (room.provider == nil || room.consumer == nil) && now.Sub(room.created) >= relayUnpairedTTL {
			if room.provider != nil {
				expired = append(expired, room.provider)
			}
			if room.consumer != nil {
				expired = append(expired, room.consumer)
			}
			room.close()
			delete(rooms, id)
		}
		room.mu.Unlock()
	}
	roomsMu.Unlock()
	for _, conn := range expired {
		conn.CloseNow()
	}
	if len(expired) > 0 {
		relayClusterChanged()
	}
}

func relayPeer(w http.ResponseWriter, r *http.Request) {
	id := r.URL.Path[1:]
	if id == "" || len(id) > relayRoomIDLimit {
		http.Error(w, "invalid room ID", http.StatusBadRequest)
		return
	}
	role := r.URL.Query().Get("role")
	if role != "provider" && role != "consumer" {
		http.Error(w, "role must be provider or consumer", 400)
		return
	}
	ip := relayClientAddress(r)
	if !reserveRelayConnection(ip) {
		http.Error(w, "relay connection limit reached", http.StatusTooManyRequests)
		return
	}
	defer releaseRelayConnection(ip)

	// Among several instances, the room may live on another (ADR 0415): the
	// connection goes there, byte for byte, unless it came forwarded.
	if c := relayClusterNow.Load(); c != nil && relayRouteOf(r) == "" {
		if target := c.roomTarget(r.Context(), id); target != "" {
			c.forward(w, r, &relayForwarding{addr: target, route: relayRouteHolder, client: ip,
				fallback: func(w http.ResponseWriter, r *http.Request, _ bool) { relayJoin(w, r, id, role, ip) }})
			return
		}
	}
	relayJoin(w, r, id, role, ip)
}

// relayJoin serves a room's client on this instance.
func relayJoin(w http.ResponseWriter, r *http.Request, id, role string, ip netip.Addr) {
	conn, err := websocket.Accept(w, r, &websocket.AcceptOptions{
		InsecureSkipVerify: true,
	})
	if err != nil {
		return
	}
	// Above the 32 KiB default — sync batches are MBs — but bounded.
	conn.SetReadLimit(relayMaxMessage)
	cl := relayTrack(conn, relayPathOf(r))
	defer relayUntrack(cl)

	roomsMu.Lock()
	room, exists := rooms[id]
	if !exists {
		if len(rooms) >= relayRoomLimit {
			roomsMu.Unlock()
			conn.Close(websocket.StatusTryAgainLater, "relay room limit reached")
			return
		}
		room = &relayRoom{created: time.Now()}
		rooms[id] = room
	}
	room.mu.Lock()
	slot, ready := &room.consumer, &room.consumerReady
	if role == "provider" {
		slot, ready = &room.provider, &room.providerReady
	}
	// A taken role is refused: a later connection must not replace the
	// peer a session is already talking to. A holder that stops answering
	// pings is closed, which frees its role (ADR 0416).
	taken := *slot != nil
	if !taken {
		*slot = conn
		cl.room.Store(room)
		if room.provider != nil && room.consumer != nil {
			relayedSessions.Add(1)
		}
	}
	room.mu.Unlock()
	roomsMu.Unlock()
	if !exists {
		relayClusterChanged()
	}
	if taken {
		conn.Close(websocket.StatusPolicyViolation, "role already taken in this room")
		return
	}
	alive, stop := context.WithCancel(context.Background())
	defer stop()
	go cl.keepAlive(alive)

	// Deliver what the other peer sent before this one joined, including
	// frames it sends while that is under way, then receive directly.
	if room.flushHeld(cl, ready) {
		for room.relayFrame(cl, role, ip) {
		}
	}

	// Close both slots for this room, without deleting a room with the same
	// ID created after this one had already expired or disconnected.
	roomsMu.Lock()
	room.mu.Lock()
	var peer *websocket.Conn
	deleted := false
	restart := room.restart || relayDraining.Load()
	if !room.closed {
		peer = room.provider
		if peer == conn {
			peer = room.consumer
		}
		room.close()
		delete(rooms, id)
		deleted = true
	}
	room.mu.Unlock()
	roomsMu.Unlock()
	if deleted {
		relayClusterChanged()
	}
	conn.Close(websocket.StatusNormalClosure, "done")
	if peer != nil {
		if restart {
			peer.Close(websocket.StatusServiceRestart, relayRestartReason)
		} else {
			peer.Close(websocket.StatusGoingAway, "peer disconnected")
		}
	}
}

func (room *relayRoom) flushHeld(cl *relayClient, ready *bool) bool {
	conn := cl.conn
	for {
		room.mu.Lock()
		if room.closed {
			room.mu.Unlock()
			return false
		}
		frames := room.held
		room.held = nil
		if len(frames) == 0 {
			*ready = true
			room.mu.Unlock()
			return true
		}
		room.mu.Unlock()
		var err error
		done := cl.waiting()
		for _, frame := range frames {
			err = writeRelayFrame(conn, frame)
			if err != nil {
				break
			}
		}
		done()
		room.mu.Lock()
		room.releaseFrames(frames)
		room.mu.Unlock()
		if err != nil {
			return false
		}
	}
}

func (room *relayRoom) readyPeer(role string) *websocket.Conn {
	if role == "provider" && room.consumerReady {
		return room.consumer
	}
	if role == "consumer" && room.providerReady {
		return room.provider
	}
	return nil
}

func (room *relayRoom) relayFrame(cl *relayClient, role string, ip netip.Addr) bool {
	conn := cl.conn
	room.mu.Lock()
	paired := room.provider != nil && room.consumer != nil
	var wait time.Duration
	if !paired {
		wait = relayUnpairedTTL - time.Since(room.created)
		if wait <= 0 {
			room.mu.Unlock()
			return false
		}
	}
	room.mu.Unlock()

	// Paired peers keep their Readers open without a between-message idle:
	// one side of a one-shot sync only receives for the whole transfer.
	var ctx context.Context
	var cancel context.CancelFunc
	if paired {
		ctx, cancel = context.WithCancel(context.Background())
	} else {
		ctx, cancel = context.WithTimeout(context.Background(), wait)
	}
	defer cancel()

	kind, reader, err := conn.Reader(ctx)
	if err != nil {
		return false
	}
	cl.hear()
	reader = relayHeard{reader, cl}

	timer := time.AfterFunc(relayFrameTimeout(), func() {
		_ = conn.Close(websocket.StatusPolicyViolation, "message transfer timed out")
	})
	defer timer.Stop()
	progress := func() { timer.Reset(relayFrameTimeout()) }

	room.mu.Lock()
	peer := room.readyPeer(role)
	limit := room.heldCapacity(ip)
	room.mu.Unlock()
	if peer != nil {
		// No process-wide forward slots: each room forwards on its own, so a
		// stalled peer only delays its room. The message streams through in
		// pieces, so this connection holds one piece, not the message.
		return forwardRelayMessage(peer, kind, reader, progress, cl, relayClientOf(peer))
	}
	data, fits, err := readRelayHeld(reader, limit, progress)
	if err != nil {
		return false
	}
	timer.Stop()
	if fits {
		frame := relayFrame{kind: kind, data: data, from: ip}
		room.mu.Lock()
		if room.closed {
			room.mu.Unlock()
			return false
		}
		peer = room.readyPeer(role)
		if peer != nil {
			room.mu.Unlock()
			done, doneTo := cl.waiting(), relayClientOf(peer).waiting()
			defer doneTo()
			defer done()
			return writeRelayFrame(peer, frame) == nil
		}
		fits = room.hold(frame)
		room.mu.Unlock()
	}
	if !fits {
		conn.Close(websocket.StatusPolicyViolation, "too much data before the other peer joined")
	}
	return fits
}

// forwardRelayMessage streams one message from reader to peer in
// relayThroughputChunk pieces. Every piece read or written re-arms both the
// sender's deadline (progress) and the peer's, so a transfer that moves at
// either end goes on, and one that moves at neither is cut. A message the
// relay stops partway, too large or stalled, is never finished: the room's end
// then sends the peer a close frame inside the message, which every client
// reads as an error. A sender whose connection ends cleanly between frames
// reads to the websocket library as the end of its message, so that message
// is finished as sent; sync's end-to-end seal rejects it.
//
// While a piece waits to be written, from and to are marked busy: neither
// one's pong can be read meanwhile.
func forwardRelayMessage(peer *websocket.Conn, kind websocket.MessageType, reader io.Reader, progress func(), from, to *relayClient) bool {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	timer := time.AfterFunc(relayFrameTimeout(), cancel)
	defer timer.Stop()
	moved := func() {
		progress()
		timer.Reset(relayFrameTimeout())
	}
	w, err := peer.Writer(ctx, kind)
	if err != nil {
		return false
	}
	chunk := make([]byte, relayThroughputChunk)
	for {
		n, err := reader.Read(chunk)
		if n > 0 {
			moved()
			done, doneTo := from.waiting(), to.waiting()
			_, werr := w.Write(chunk[:n])
			doneTo()
			done()
			if werr != nil {
				peer.CloseNow()
				return false
			}
			moved()
		}
		if err == io.EOF {
			return w.Close() == nil
		}
		if err != nil {
			return false
		}
	}
}

// relayHeard notes every part of a message read from a client: a client
// that sends is alive, though its pong waits behind what it sends.
type relayHeard struct {
	io.Reader
	cl *relayClient
}

func (h relayHeard) Read(p []byte) (int, error) {
	n, err := h.Reader.Read(p)
	if n > 0 {
		h.cl.hear()
	}
	return n, err
}

// readRelayBody copies a complete websocket message in fixed-size pieces and
// calls progress after each piece so a transfer deadline can re-arm.
func readRelayBody(reader io.Reader, progress func()) ([]byte, error) {
	var data []byte
	chunk := make([]byte, relayThroughputChunk)
	for {
		n, err := reader.Read(chunk)
		if n > 0 {
			progress()
			data = append(data, chunk[:n]...)
		}
		if err == io.EOF {
			return data, nil
		}
		if err != nil {
			return nil, err
		}
	}
}

func readRelayHeld(reader io.Reader, limit int, progress func()) ([]byte, bool, error) {
	if limit < 0 {
		return nil, false, nil
	}
	// At most one byte past the available capacity is read, and only a
	// complete message within the capacity can be queued.
	data, err := readRelayBody(io.LimitReader(reader, int64(limit)+1), progress)
	if len(data) > limit {
		return nil, false, err
	}
	return data, err == nil, err
}

// heldCapacity is how many more waiting bytes this room may accept from ip.
// Call with room.mu held. The room's handshake reserve is always available;
// bytes above it share the process and per-address budgets.
func (room *relayRoom) heldCapacity(ip netip.Addr) int {
	if room.heldFrames >= relayHeldFrameLimit {
		return -1
	}
	roomLeft := relayHeldLimit - room.heldBytes
	if roomLeft <= 0 {
		return -1
	}
	reserveLeft := relayHeldRoomReserve - room.heldBytes
	if reserveLeft < 0 {
		reserveLeft = 0
	}
	heldBudgetMu.Lock()
	addrLeft := int(relayHeldAddressShare - relayAddressHeld[ip])
	globalLeft := int(relayAllHeldLimit - relayHeldBytes.Load())
	heldBudgetMu.Unlock()
	if addrLeft < 0 {
		addrLeft = 0
	}
	if globalLeft < 0 {
		globalLeft = 0
	}
	return min(roomLeft, reserveLeft+min(addrLeft, globalLeft))
}

func (room *relayRoom) hold(frame relayFrame) bool {
	size := len(frame.data)
	if room.heldBytes+size > relayHeldLimit || room.heldFrames >= relayHeldFrameLimit {
		return false
	}
	var globalCharge int64
	if room.heldBytes >= relayHeldRoomReserve {
		globalCharge = int64(size)
	} else if room.heldBytes+size > relayHeldRoomReserve {
		globalCharge = int64(room.heldBytes + size - relayHeldRoomReserve)
	}

	heldBudgetMu.Lock()
	defer heldBudgetMu.Unlock()
	if globalCharge > 0 {
		if relayAddressHeld[frame.from]+globalCharge > relayHeldAddressShare {
			return false
		}
		for {
			used := relayHeldBytes.Load()
			if used+globalCharge > relayAllHeldLimit {
				return false
			}
			if relayHeldBytes.CompareAndSwap(used, used+globalCharge) {
				break
			}
		}
		relayAddressHeld[frame.from] += globalCharge
	}
	frame.globalCharge = globalCharge
	room.held = append(room.held, frame)
	room.heldBytes += size
	room.heldFrames++
	return true
}

func writeRelayFrame(conn *websocket.Conn, frame relayFrame) error {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	timer := time.AfterFunc(relayFrameTimeout(), cancel)
	defer timer.Stop()
	w, err := conn.Writer(ctx, frame.kind)
	if err != nil {
		return err
	}
	buf := frame.data
	for len(buf) > 0 {
		chunk := min(len(buf), relayThroughputChunk)
		if _, err := w.Write(buf[:chunk]); err != nil {
			_ = w.Close()
			return err
		}
		timer.Reset(relayFrameTimeout())
		buf = buf[chunk:]
	}
	return w.Close()
}
