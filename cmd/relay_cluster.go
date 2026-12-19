package cmd

// Several relay instances act as one (ADR 0415). With --peers <name>, an
// instance resolves that DNS name every 10 seconds; the instances it lists
// and that answer on the peer port are the members. Every sync or live-link
// room, every Public link and every remote-control id has a home among
// them, picked by rendezvous hashing of its name, and the home knows where
// each of its keys is live.
//
// A client that reaches an instance is forwarded, over the peer port, to the
// instance that holds its key: a room's client after asking the room's home
// where it is, a link's visitor or a remote controller to its home, which
// forwards it on to an instance where a device announced the link or id. A key opens at its home
// when it is live nowhere, and it stays where it opened while it is in use:
// an instance that holds keys of another home registers them there, again
// whenever the members change, so a change of members never moves them.
//
// The peer port carries HTTP/1.1 over mutually authenticated TLS 1.3
// (ADR 0507). A request with an Imprint-Peer-Op header is a
// call between instances; any other is a client's, forwarded with the
// client's address in X-Forwarded-For and the instances it came through.

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	mathrand "math/rand/v2"
	"net"
	"net/http"
	"net/http/httputil"
	"net/netip"
	"os"
	"slices"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

const (
	relayPeerPortDefault = 8431
	relayResolveEvery    = 10 * time.Second
	// Each instance tells every home again what it holds of theirs this
	// often, besides at every change: a call lost on the way is made good.
	relayRegisterEvery   = time.Minute
	relayPeerCallTimeout = 3 * time.Second
	relayPeerDialTimeout = 3 * time.Second
	// Connections on the peer port still proving themselves, in all and from
	// one address; more are closed at once, so nobody holds the port with
	// connections that never answer. An instance needs one at a time.
	relayPeerHandshakes            = 32
	relayPeerHandshakesFromAddress = 4
	// Handshakes this instance runs toward one peer at once: fewer than the
	// peer takes from one address, since the peer counts one until it reads
	// the dialer's last bytes, after the dialer is done with it. A burst of
	// forwards waits its turn rather than being refused, which would look
	// like the peer being down.
	relayPeerDialsAtOnce = 2
	// A registration lists at most every link, room and remote-control id
	// one instance may hold (256 connections of 1,000 links, or of 64 ids,
	// each).
	relayPeerBodyLimit   = 32 << 20
	relayPeerAnswerLimit = 4 << 20
	// A forwarded request passes through at most the entry and the home.
	relayForwardHops = 2

	relayOpHeader    = "Imprint-Peer-Op"
	relayRouteHeader = "Imprint-Relay-Route"
	relayPathHeader  = "Imprint-Relay-Path"
	relayRouteHome   = "home"   // to the key's home, which may forward it on once
	relayRouteHolder = "holder" // to the instance that serves it

	// Test-only: a comma-separated list of host:port peer addresses used
	// instead of resolving --peers, so tests run several instances on one
	// loopback address. Nothing else reads it.
	relayTestPeersEnv = "IMPRINT_RELAY_TEST_PEERS"
)

var (
	// Only the random suffix is public on /health. The key binding stays
	// inside the authenticated peer protocol.
	relayInstance = newRelayInstance()
	// The cluster this process belongs to, or nil when it runs alone.
	relayClusterNow atomic.Pointer[relayCluster]
)

func newRelayInstance() string {
	b := make([]byte, 8)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

// relayClusterChanged tells the cluster, if any, that the keys live here
// changed: it registers them with their homes.
func relayClusterChanged() {
	if c := relayClusterNow.Load(); c != nil {
		c.changed()
	}
}

// relayLocal is what a cluster asks of the relay it runs in.
type relayLocal interface {
	room(id string) (live, paired bool)
	rooms() []string
	links() []string
	// remotes is every remote-control id a device announced here.
	remotes() []string
	announces(id string) bool
	// closeUnpaired closes, with 1012, the one client of a room that waits
	// here while the room is open elsewhere.
	closeUnpaired(id string)
	// closeFrom closes, with 1012, every client forwarded through instance.
	closeFrom(instance string)
}

// relayProcess is the relay this process runs: its global rooms, its share
// relay with --public-links, and its /_remote channel unless --no-remote.
type relayProcess struct {
	share  *shareRelay
	remote *remoteRelay
}

func (p relayProcess) room(id string) (live, paired bool) {
	roomsMu.Lock()
	defer roomsMu.Unlock()
	room := rooms[id]
	if room == nil {
		return false, false
	}
	room.mu.Lock()
	defer room.mu.Unlock()
	return !room.closed, room.provider != nil && room.consumer != nil
}

func (p relayProcess) rooms() []string {
	roomsMu.Lock()
	defer roomsMu.Unlock()
	ids := make([]string, 0, len(rooms))
	for id := range rooms {
		ids = append(ids, id)
	}
	return ids
}

func (p relayProcess) links() []string {
	if p.share == nil {
		return nil
	}
	return p.share.announcedLinks()
}

func (p relayProcess) remotes() []string {
	if p.remote == nil {
		return nil
	}
	return p.remote.announcedIDs()
}

func (p relayProcess) announces(id string) bool  { return p.share != nil && p.share.announces(id) }
func (p relayProcess) closeUnpaired(id string)   { relayCloseUnpaired(id) }
func (p relayProcess) closeFrom(instance string) { relayCloseForwardedFrom(instance) }

type relayCluster struct {
	instance string
	port     int // the peer port
	auth     *relayPeerAuth
	local    relayLocal
	resolve  func(context.Context) ([]string, error)
	locals   func() []netip.Addr // this machine's addresses

	resolveEvery, registerEvery time.Duration

	transport *relayPeerTransport
	proxy     *httputil.ReverseProxy
	dialing   sync.Map // peer address → chan struct{}: its handshakes running

	mu        sync.Mutex
	self      string   // this instance's listed address, or "" when the name does not list it
	listed    []string // every address last listed, this one's included
	peers     map[string]*relayPeerSeen
	members   []string // sorted: self, when listed, and the peers that answer and do not drain
	resolveAt string   // the last resolve problem, logged once
	unlisted  bool     // warned that the name does not list this instance

	// As a home: where keys live on other instances, by what they registered.
	roomsAt   map[string]string
	linksAt   map[string]map[string]struct{}
	remotesAt map[string]map[string]struct{}
	held      map[string]*relayHeld // holder address → what it registered
	// As a holder: the homes holding a non-empty registration from here.
	told map[string]bool

	dirty chan struct{} // registrations to send
	poke  chan struct{} // resolve now

	draining atomic.Bool // set by a drain: calls are answered as draining
}

type relayPeerSeen struct {
	instance  string
	down      bool      // did not answer: out until it answers again
	downSince time.Time // when it stopped answering
	draining  bool
}

type relayHeld struct {
	rooms, links, remotes []string
}

func newRelayCluster(name string, port int, auth *relayPeerAuth, local relayLocal) *relayCluster {
	c := &relayCluster{
		instance: peerKeyID(auth.config.Certificates[0].Leaf) + relayInstance, port: port, auth: auth, local: local,
		resolve: relayDNSPeers(name, port), locals: relayMachineAddresses,
		resolveEvery: relayResolveEvery, registerEvery: relayRegisterEvery,
		peers:   make(map[string]*relayPeerSeen),
		roomsAt: make(map[string]string), linksAt: make(map[string]map[string]struct{}),
		held: make(map[string]*relayHeld), told: make(map[string]bool), remotesAt: make(map[string]map[string]struct{}),
		dirty: make(chan struct{}, 1), poke: make(chan struct{}, 1),
	}
	if list := os.Getenv(relayTestPeersEnv); list != "" {
		c.resolve = relayStaticPeers(list)
	}
	c.transport = &relayPeerTransport{cluster: c, Transport: &http.Transport{
		DialTLSContext:         c.dial,
		MaxIdleConnsPerHost:    16,
		IdleConnTimeout:        90 * time.Second,
		DisableCompression:     true,
		MaxResponseHeaderBytes: 64 << 10,
		WriteBufferSize:        64 << 10,
		ReadBufferSize:         64 << 10,
	}}
	c.proxy = &httputil.ReverseProxy{
		Rewrite:       c.rewrite,
		Transport:     c.transport,
		FlushInterval: -1, // byte for byte, as it arrives
		ErrorHandler:  c.forwardFailed,
		ErrorLog:      log.New(io.Discard, "", 0),
	}
	return c
}

// ── Who the members are ──

func relayDNSPeers(name string, port int) func(context.Context) ([]string, error) {
	return func(ctx context.Context) ([]string, error) {
		ips, err := net.DefaultResolver.LookupIPAddr(ctx, name)
		if err != nil {
			return nil, err
		}
		addrs := make([]string, 0, len(ips))
		for _, ip := range ips {
			addr, ok := netip.AddrFromSlice(ip.IP)
			if !ok {
				continue
			}
			addrs = append(addrs, netip.AddrPortFrom(addr.Unmap(), uint16(port)).String())
		}
		return relayUnique(addrs), nil
	}
}

func relayStaticPeers(list string) func(context.Context) ([]string, error) {
	var addrs []string
	for _, item := range strings.Split(list, ",") {
		if item = strings.TrimSpace(item); item != "" {
			addrs = append(addrs, item)
		}
	}
	return func(context.Context) ([]string, error) { return relayUnique(addrs), nil }
}

func relayUnique(addrs []string) []string {
	sort.Strings(addrs)
	return slices.Compact(addrs)
}

func relayMachineAddresses() []netip.Addr {
	found, _ := net.InterfaceAddrs()
	addrs := make([]netip.Addr, 0, len(found))
	for _, a := range found {
		if prefix, err := netip.ParsePrefix(a.String()); err == nil {
			addrs = append(addrs, prefix.Addr().Unmap())
		}
	}
	return addrs
}

// isSelf says whether addr is this instance's: its peer port on one of this
// machine's addresses.
func (c *relayCluster) isSelf(addr string, machine []netip.Addr) bool {
	ap, err := netip.ParseAddrPort(addr)
	if err != nil || int(ap.Port()) != c.port {
		return false
	}
	ip := ap.Addr().Unmap()
	return ip.IsLoopback() || slices.Contains(machine, ip)
}

// run keeps the members current until stop closes.
func (c *relayCluster) run(stop <-chan struct{}) {
	go c.registerLoop(stop)
	c.refresh()
	tick := time.NewTicker(c.resolveEvery)
	defer tick.Stop()
	again := time.NewTicker(c.registerEvery)
	defer again.Stop()
	for {
		select {
		case <-stop:
			return
		case <-tick.C:
		case <-c.poke:
		case <-again.C:
			c.changed()
			continue
		}
		c.refresh()
	}
}

// refresh publishes the discovery list before probing so that two relays
// starting together can authenticate each other on the first round.
func (c *relayCluster) refresh() {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	listed, err := c.resolve(ctx)
	cancel()
	c.mu.Lock()
	if err != nil {
		if err.Error() != c.resolveAt {
			log.Printf("relay peers: cannot resolve the instances (%v); keeping the %d last listed", err, len(c.listed))
		}
		c.resolveAt = err.Error()
		listed = c.listed
	} else {
		c.resolveAt = ""
	}
	machine := c.locals()
	self, probe := "", make(map[string]bool)
	for _, addr := range listed {
		if c.isSelf(addr, machine) {
			self = addr
		} else {
			probe[addr] = true
		}
	}
	c.listed = listed
	for addr := range c.held {
		if !probe[addr] {
			c.purgeLocked(addr)
		}
	}
	for addr := range c.told {
		if !probe[addr] {
			delete(c.told, addr)
		}
	}
	c.mu.Unlock()

	answers := make(map[string]*relayHello, len(probe))
	var answered sync.Mutex
	var wg sync.WaitGroup
	for addr := range probe {
		wg.Add(1)
		go func() {
			defer wg.Done()
			hello, err := c.hello(addr)
			if err != nil {
				hello = nil
			}
			answered.Lock()
			answers[addr] = hello
			answered.Unlock()
		}()
	}
	wg.Wait()

	c.mu.Lock()
	defer c.mu.Unlock()
	c.self = self
	if self == "" && len(listed) > 0 && !c.unlisted {
		log.Printf("relay peers: the instances listed (%s) do not include this one on port %d; "+
			"other instances will refuse this one's calls until it is listed", strings.Join(listed, ", "), c.port)
	}
	c.unlisted = self == "" && len(listed) > 0
	restarted := false
	for addr, hello := range answers {
		seen := c.seenLocked(addr)
		if hello == nil {
			c.downLocked(seen)
			// What it registered is kept while it may come back with it:
			// whereHere and linkHolder pass it over meanwhile. Silent for
			// longer than a registration takes to come round, it is gone.
			if time.Since(seen.downSince) > c.registerEvery {
				c.purgeLocked(addr)
			}
			continue
		}
		if seen.instance != "" && seen.instance != hello.Instance {
			// Restarted: it knows nothing of what was registered with it.
			restarted = true
			c.purgeLocked(addr)
			delete(c.told, addr)
		}
		seen.instance, seen.down, seen.downSince, seen.draining = hello.Instance, false, time.Time{}, hello.Draining
		if hello.Draining {
			c.purgeLocked(addr)
		}
	}
	for addr := range c.peers {
		if !probe[addr] {
			delete(c.peers, addr)
		}
	}
	c.settleLocked(restarted)
}

func (c *relayCluster) seenLocked(addr string) *relayPeerSeen {
	seen := c.peers[addr]
	if seen == nil {
		seen = &relayPeerSeen{}
		c.peers[addr] = seen
	}
	return seen
}

// deadLocked says whether addr is an instance that does not answer or drains.
func (c *relayCluster) deadLocked(addr string) bool {
	seen := c.peers[addr]
	return seen != nil && (seen.down || seen.draining)
}

// settleLocked recomputes the members; a change, or force, sends the
// registrations again, as the homes of some keys moved.
func (c *relayCluster) settleLocked(force bool) {
	var members []string
	if c.self != "" {
		members = append(members, c.self)
	}
	for _, addr := range c.listed {
		if addr != c.self && !c.deadLocked(addr) {
			if seen := c.peers[addr]; seen != nil && seen.instance != "" {
				members = append(members, addr)
			}
		}
	}
	sort.Strings(members)
	if force || !slices.Equal(members, c.members) {
		c.members = members
		c.changed()
	}
}

// markDown takes addr out of the members until it answers again. One
// failed call may be a blip, so what addr registered here is kept: the
// refresh it starts finds out whether addr still answers.
func (c *relayCluster) markDown(addr string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	seen := c.seenLocked(addr)
	if seen.down {
		return
	}
	log.Printf("relay peers: %s does not answer; leaving it out until it does", addr)
	c.downLocked(seen)
	c.settleLocked(false)
	c.pokeRefresh()
}

func (c *relayCluster) downLocked(seen *relayPeerSeen) {
	if !seen.down {
		seen.down, seen.downSince = true, time.Now()
	}
}

func (c *relayCluster) pokeRefresh() {
	select {
	case c.poke <- struct{}{}:
	default:
	}
}

// peerCount is the number of other members: /health's peers.
func (c *relayCluster) peerCount() int {
	c.mu.Lock()
	defer c.mu.Unlock()
	n := len(c.members)
	if c.self != "" && slices.Contains(c.members, c.self) {
		n--
	}
	return n
}

// ── Homes ──

func relayScore(member, key string) uint64 {
	sum := sha256.Sum256([]byte(member + "\x00" + key))
	return binary.BigEndian.Uint64(sum[:8])
}

// relayRank orders members by their rendezvous score for key, highest
// first: the first is the key's home, the next takes over if it leaves.
func relayRank(key string, members []string) []string {
	ranked := slices.Clone(members)
	sort.Slice(ranked, func(i, j int) bool {
		si, sj := relayScore(ranked[i], key), relayScore(ranked[j], key)
		if si != sj {
			return si > sj
		}
		return ranked[i] < ranked[j]
	})
	return ranked
}

// relayHome is key's home among members, or "" when there are none.
func relayHome(key string, members []string) string {
	home, best := "", uint64(0)
	for _, m := range members {
		if s := relayScore(m, key); home == "" || s > best || s == best && m < home {
			home, best = m, s
		}
	}
	return home
}

func (c *relayCluster) view() (members []string, self string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.members, c.self
}

// roomTarget is where a client of room id is served: "" for here. It asks
// the room's home, and when the home does not answer, the next instance in
// the room's rank, which every instance that sees the home go picks alike.
func (c *relayCluster) roomTarget(ctx context.Context, id string) string {
	for range 4 {
		members, self := c.view()
		home := relayHome("room:"+id, members)
		if home == "" {
			return ""
		}
		if home == self {
			return c.whereHere(id)
		}
		var out relayWhere
		call, cancel := context.WithTimeout(ctx, relayPeerCallTimeout)
		err := c.call(call, home, "where", relayWhereIn{Room: id}, &out)
		cancel()
		if err != nil {
			if ctx.Err() != nil {
				return ""
			}
			c.markDown(home)
			continue
		}
		switch out.At {
		case "":
			return home
		case self:
			return ""
		}
		return out.At
	}
	return ""
}

// whereHere answers, as room id's home, where it lives: "" when here or
// nowhere, so it opens here.
func (c *relayCluster) whereHere(id string) string {
	if live, _ := c.local.room(id); live {
		return ""
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	if at := c.roomsAt[id]; at != "" && at != c.self && !c.deadLocked(at) {
		return at
	}
	return ""
}

// linkHome is link id's home, or "" when that is this instance or it runs
// alone.
func (c *relayCluster) linkHome(id string) string {
	members, self := c.view()
	if home := relayHome("link:"+id, members); home != self {
		return home
	}
	return ""
}

// linkHolder is, at link id's home, an instance where a device announced
// it, at random, or "" when none but this one did.
func (c *relayCluster) linkHolder(id string) string {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.holderLocked(c.linksAt[id])
}

// remoteHome is remote-control id's home, or "" when that is this instance
// or it runs alone (ADR 0511).
func (c *relayCluster) remoteHome(id string) string {
	members, self := c.view()
	if home := relayHome("remote:"+id, members); home != self {
		return home
	}
	return ""
}

// remoteHolder is, at remote-control id's home, an instance where a device
// announced it, at random, or "" when none but this one did.
func (c *relayCluster) remoteHolder(id string) string {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.holderLocked(c.remotesAt[id])
}

// holderLocked picks one of the instances in at that answer, other than
// this one, at random.
func (c *relayCluster) holderLocked(at map[string]struct{}) string {
	var found []string
	for addr := range at {
		if addr != c.self && !c.deadLocked(addr) {
			found = append(found, addr)
		}
	}
	if len(found) == 0 {
		return ""
	}
	sort.Strings(found)
	return found[mathrand.IntN(len(found))]
}

// ── Registrations ──

// changed asks for the registrations to be sent again.
func (c *relayCluster) changed() {
	select {
	case c.dirty <- struct{}{}:
	default:
	}
}

func (c *relayCluster) registerLoop(stop <-chan struct{}) {
	for {
		select {
		case <-stop:
			return
		case <-c.dirty:
		}
		if !c.registerAll() {
			time.AfterFunc(2*time.Second, c.changed)
		}
	}
}

// registerAll tells each home the keys of its that live here, all of them
// at once, so a call that was lost or reordered is made good by the next.
// One goroutine sends them, in order. A room another instance already
// holds, which opened here while the members changed, is closed here if it
// waits for its second client: that client reconnects and finds the first.
func (c *relayCluster) registerAll() bool {
	rooms, links, remotes := c.local.rooms(), c.local.links(), c.local.remotes()
	c.mu.Lock()
	sets := make(map[string]*relayRegistration)
	add := func(key string) *relayRegistration {
		home := relayHome(key, c.members)
		if home == "" || home == c.self {
			return nil
		}
		set := sets[home]
		if set == nil {
			set = &relayRegistration{Instance: c.instance, Port: c.port}
			sets[home] = set
		}
		return set
	}
	for _, id := range rooms {
		if set := add("room:" + id); set != nil {
			set.Rooms = append(set.Rooms, id)
		}
	}
	for _, id := range links {
		if set := add("link:" + id); set != nil {
			set.Links = append(set.Links, id)
		}
	}
	for _, id := range remotes {
		if set := add("remote:" + id); set != nil {
			set.Remotes = append(set.Remotes, id)
		}
	}
	for home := range c.told {
		if sets[home] == nil && !c.deadLocked(home) {
			sets[home] = &relayRegistration{Instance: c.instance, Port: c.port}
		}
	}
	c.mu.Unlock()

	ok := atomic.Bool{}
	ok.Store(true)
	var wg sync.WaitGroup
	for home, set := range sets {
		wg.Add(1)
		go func() {
			defer wg.Done()
			ctx, cancel := context.WithTimeout(context.Background(), 2*relayPeerCallTimeout)
			defer cancel()
			var out relayRegistered
			if err := c.call(ctx, home, "register", set, &out); err != nil {
				var dial *relayDialError
				if errors.As(err, &dial) {
					c.markDown(home)
				} else {
					ok.Store(false)
				}
				return
			}
			c.mu.Lock()
			if len(set.Rooms)+len(set.Links)+len(set.Remotes) > 0 {
				c.told[home] = true
			} else {
				delete(c.told, home)
			}
			c.mu.Unlock()
			for _, room := range out.Conflicts {
				log.Printf("relay peers: room %s opened here and on another instance; its client here reconnects", room)
				c.local.closeUnpaired(room)
			}
		}()
	}
	wg.Wait()
	return ok.Load()
}

// register records, at this home, every key holder holds of its: what it
// registered before is replaced. It returns the rooms already live here or
// on another instance.
func (c *relayCluster) register(holder string, set relayRegistration) []string {
	var conflicts, rooms []string
	for _, id := range set.Rooms {
		if live, _ := c.local.room(id); live {
			conflicts = append(conflicts, id)
		} else {
			rooms = append(rooms, id)
		}
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	c.purgeLocked(holder)
	kept := &relayHeld{}
	for _, id := range rooms {
		if at := c.roomsAt[id]; at != "" && at != holder && !c.deadLocked(at) {
			conflicts = append(conflicts, id)
			continue
		}
		c.roomsAt[id] = holder
		kept.rooms = append(kept.rooms, id)
	}
	for _, id := range set.Links {
		if c.linksAt[id] == nil {
			c.linksAt[id] = make(map[string]struct{})
		}
		c.linksAt[id][holder] = struct{}{}
		kept.links = append(kept.links, id)
	}
	for _, id := range set.Remotes {
		if c.remotesAt[id] == nil {
			c.remotesAt[id] = make(map[string]struct{})
		}
		c.remotesAt[id][holder] = struct{}{}
		kept.remotes = append(kept.remotes, id)
	}
	if len(kept.rooms)+len(kept.links)+len(kept.remotes) > 0 {
		c.held[holder] = kept
	}
	if seen := c.peers[holder]; seen == nil || seen.down {
		c.pokeRefresh()
	}
	return conflicts
}

// purgeLocked forgets what holder registered.
func (c *relayCluster) purgeLocked(holder string) {
	held := c.held[holder]
	if held == nil {
		return
	}
	for _, id := range held.rooms {
		if c.roomsAt[id] == holder {
			delete(c.roomsAt, id)
		}
	}
	for _, id := range held.links {
		if set := c.linksAt[id]; set != nil {
			delete(set, holder)
			if len(set) == 0 {
				delete(c.linksAt, id)
			}
		}
	}
	for _, id := range held.remotes {
		if set := c.remotesAt[id]; set != nil {
			delete(set, holder)
			if len(set) == 0 {
				delete(c.remotesAt, id)
			}
		}
	}
	delete(c.held, holder)
}

// announceDraining tells every peer this instance drains: they stop sending
// it clients and close, with 1012, the clients they serve through it.
func (c *relayCluster) announceDraining(wait time.Duration) {
	c.mu.Lock()
	var peers []string
	for addr, seen := range c.peers {
		if !seen.down {
			peers = append(peers, addr)
		}
	}
	c.mu.Unlock()
	var wg sync.WaitGroup
	for _, addr := range peers {
		wg.Add(1)
		go func() {
			defer wg.Done()
			ctx, cancel := context.WithTimeout(context.Background(), wait)
			defer cancel()
			_ = c.call(ctx, addr, "draining", relayHelloIn{Instance: c.instance, Port: c.port}, &struct{}{})
		}()
	}
	wg.Wait()
}

// ── Calls between instances ──

type relayHelloIn struct {
	Instance string `json:"instance"`
	Port     int    `json:"port"`
}

type relayHello struct {
	Instance string `json:"instance"`
	Draining bool   `json:"draining"`
}

type relayWhereIn struct {
	Room string `json:"room"`
}

type relayWhere struct {
	At string `json:"at"` // "" for the home itself
}

type relayRegistration struct {
	Instance string   `json:"instance"`
	Port     int      `json:"port"`
	Rooms    []string `json:"rooms"`
	Links    []string `json:"links"`
	// Remote-control ids (ADR 0511); an instance of an earlier release
	// sends none and ignores them.
	Remotes []string `json:"remotes,omitempty"`
}

type relayRegistered struct {
	Conflicts []string `json:"conflicts"`
}

// relayDialError is a peer that could not be reached or did not prove
// itself: it is left out of the members until it answers again.
type relayDialError struct{ err error }

func (e *relayDialError) Error() string { return e.err.Error() }
func (e *relayDialError) Unwrap() error { return e.err }

// Enforce discovery on each request, including pooled connections, peer
// redirects and destinations returned by a room's home. No plaintext dial.
type relayPeerTransport struct {
	*http.Transport
	cluster *relayCluster
}

func (t *relayPeerTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	if req.URL.Scheme != "https" || !t.cluster.listedPeer(req.URL.Host) {
		return nil, &relayDialError{errors.New("relay peer requires HTTPS to a discovered address")}
	}
	return t.Transport.RoundTrip(req)
}

func (c *relayCluster) listedPeer(addr string) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	return slices.Contains(c.listed, addr)
}

// The source port on an incoming connection is ephemeral. Check the IP
// here and the claimed listening port on every call that supplies one.
func (c *relayCluster) listedIP(ip netip.Addr) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	for _, addr := range c.listed {
		if ap, err := netip.ParseAddrPort(addr); err == nil && addr != c.self && ap.Addr().Unmap() == ip {
			return true
		}
	}
	return false
}

func (c *relayCluster) dial(ctx context.Context, _, addr string) (net.Conn, error) {
	slots, _ := c.dialing.LoadOrStore(addr, make(chan struct{}, relayPeerDialsAtOnce))
	select {
	case slots.(chan struct{}) <- struct{}{}:
	case <-ctx.Done():
		return nil, ctx.Err()
	}
	defer func() { <-slots.(chan struct{}) }()
	d := net.Dialer{Timeout: relayPeerDialTimeout, KeepAlive: 30 * time.Second}
	conn, err := d.DialContext(ctx, "tcp", addr)
	if err != nil {
		return nil, &relayDialError{err}
	}
	secure, err := c.auth.handshake(ctx, conn, false)
	if err != nil {
		conn.Close()
		relayLogRefusal("relay peers: cannot authenticate %s: %v", addr, err)
		return nil, &relayDialError{err}
	}
	return secure, nil
}

func (c *relayCluster) hello(addr string) (*relayHello, error) {
	ctx, cancel := context.WithTimeout(context.Background(), relayPeerCallTimeout)
	defer cancel()
	var out relayHello
	if err := c.call(ctx, addr, "hello", relayHelloIn{Instance: c.instance, Port: c.port}, &out); err != nil {
		return nil, err
	}
	return &out, nil
}

func (c *relayCluster) call(ctx context.Context, addr, op string, in, out any) error {
	body, err := json.Marshal(in)
	if err != nil {
		return err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, "https://"+addr+"/", bytes.NewReader(body))
	if err != nil {
		return err
	}
	req.Header.Set(relayOpHeader, op)
	req.Header.Set("Content-Type", "application/json")
	resp, err := c.transport.RoundTrip(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, relayPeerAnswerLimit))
		return fmt.Errorf("%s answered %s with %d", addr, op, resp.StatusCode)
	}
	if err := json.NewDecoder(io.LimitReader(resp.Body, relayPeerAnswerLimit)).Decode(out); err != nil {
		return err
	}
	if hello, ok := out.(*relayHello); ok && !peerOwnsInstance(resp.TLS, hello.Instance) {
		return errors.New("peer hello does not match its certificate")
	}
	return nil
}

// serveCall answers another instance's call.
func (c *relayCluster) serveCall(w http.ResponseWriter, r *http.Request, op string) {
	if r.Method != http.MethodPost {
		http.Error(w, "calls are POSTs", http.StatusMethodNotAllowed)
		return
	}
	body := http.MaxBytesReader(w, r.Body, relayPeerBodyLimit)
	draining := c.draining.Load() || relayDraining.Load()
	var answer any
	switch op {
	case "hello", "draining":
		var in relayHelloIn
		if json.NewDecoder(body).Decode(&in) != nil {
			http.Error(w, "malformed call", http.StatusBadRequest)
			return
		}
		from, ok := relayCaller(r, in.Port)
		if !ok || !c.listedPeer(from) || !peerOwnsInstance(r.TLS, in.Instance) {
			http.Error(w, "unverified caller", http.StatusForbidden)
			return
		}
		if op == "draining" {
			c.drained(from)
			c.local.closeFrom(in.Instance)
			answer = struct{}{}
			break
		}
		c.heard(from, in.Instance)
		answer = relayHello{Instance: c.instance, Draining: draining}
	case "where":
		if draining {
			http.Error(w, "draining", http.StatusServiceUnavailable)
			return
		}
		var in relayWhereIn
		if json.NewDecoder(body).Decode(&in) != nil || in.Room == "" || len(in.Room) > relayRoomIDLimit {
			http.Error(w, "malformed call", http.StatusBadRequest)
			return
		}
		answer = relayWhere{At: c.whereHere(in.Room)}
	case "register":
		if draining {
			http.Error(w, "draining", http.StatusServiceUnavailable)
			return
		}
		var in relayRegistration
		if json.NewDecoder(body).Decode(&in) != nil {
			http.Error(w, "malformed call", http.StatusBadRequest)
			return
		}
		holder, ok := relayCaller(r, in.Port)
		if !ok || !c.listedPeer(holder) || !peerOwnsInstance(r.TLS, in.Instance) {
			http.Error(w, "unverified caller", http.StatusForbidden)
			return
		}
		answer = relayRegistered{Conflicts: c.register(holder, in)}
	default:
		http.Error(w, "unknown call", http.StatusNotFound)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(answer)
}

// relayCaller is the peer address of the instance that called: the address
// it called from, on the peer port it names.
func relayCaller(r *http.Request, port int) (string, bool) {
	if port < 1 || port > 65535 {
		return "", false
	}
	ip := relayAddress(r.RemoteAddr)
	if !ip.IsValid() {
		return "", false
	}
	return netip.AddrPortFrom(ip, uint16(port)).String(), true
}

// heard notes a peer that called: one this instance does not count yet is
// resolved again now, so a new instance becomes a member soon.
func (c *relayCluster) heard(addr, instance string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if seen := c.peers[addr]; seen == nil || seen.down || seen.instance != instance {
		c.pokeRefresh()
	}
}

// drained notes a peer that drains: it is no member from now on.
func (c *relayCluster) drained(addr string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	seen := c.seenLocked(addr)
	seen.draining = true
	c.purgeLocked(addr)
	c.settleLocked(false)
}

var (
	relayRefusalMu   sync.Mutex
	relayRefusalLast time.Time
)

// relayLogRefusal logs a refused peer at most every 10 seconds: a stranger
// knocking on the peer port must not fill the log.
func relayLogRefusal(format string, args ...any) {
	relayRefusalMu.Lock()
	defer relayRefusalMu.Unlock()
	if time.Since(relayRefusalLast) < 10*time.Second {
		return
	}
	relayRefusalLast = time.Now()
	log.Printf(format, args...)
}

// ── The peer port ──

type relayPeerConnKey struct{}

// relayFromPeer says whether r came over the peer port, from an instance
// that proved itself.
func relayFromPeer(r *http.Request) bool {
	return r.Context().Value(relayPeerConnKey{}) != nil
}

// relayRouteOf is how a forwarded request is to be served: "" for one a
// client sent here itself.
func relayRouteOf(r *http.Request) string {
	if !relayFromPeer(r) {
		return ""
	}
	return r.Header.Get(relayRouteHeader)
}

// relayPathOf is the instances a forwarded request came through.
func relayPathOf(r *http.Request) []string {
	if !relayFromPeer(r) {
		return nil
	}
	var path []string
	for _, id := range strings.Split(r.Header.Get(relayPathHeader), ",") {
		if id = strings.TrimSpace(id); id != "" && len(path) < relayForwardHops {
			path = append(path, id)
		}
	}
	return path
}

// listen serves the peer port: calls, and clients forwarded to relay.
func (c *relayCluster) listen(addr string, relay http.Handler) (*http.Server, error) {
	inner, err := net.Listen("tcp", addr)
	if err != nil {
		return nil, err
	}
	if c.port == 0 {
		c.port = inner.Addr().(*net.TCPAddr).Port // tests listen on any free port
	}
	ln := &relayPeerListener{inner: inner, cluster: c, conns: make(chan net.Conn),
		from: make(map[netip.Addr]int), done: make(chan struct{})}
	go ln.accept()
	server := &http.Server{
		Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.TLS == nil || !c.listedIP(relayAddress(r.RemoteAddr)) {
				http.Error(w, "unlisted peer", http.StatusForbidden)
				return
			}
			if op := r.Header.Get(relayOpHeader); op != "" {
				c.serveCall(w, r, op)
				return
			}
			if route := r.Header.Get(relayRouteHeader); route != relayRouteHome && route != relayRouteHolder {
				http.Error(w, "a forwarded request names its route", http.StatusBadRequest)
				return
			}
			path := relayPathOf(r)
			if len(path) == 0 || !peerOwnsInstance(r.TLS, path[len(path)-1]) {
				http.Error(w, "unverified forwarding peer", http.StatusForbidden)
				return
			}
			relay.ServeHTTP(w, r)
		}),
		ReadHeaderTimeout: 10 * time.Second,
		IdleTimeout:       2 * time.Minute,
		ConnContext: func(ctx context.Context, _ net.Conn) context.Context {
			return context.WithValue(ctx, relayPeerConnKey{}, true)
		},
		ErrorLog: log.New(io.Discard, "", 0),
	}
	go func() { _ = server.Serve(ln) }()
	return server, nil
}

// relayPeerListener hands the HTTP server only connections that proved
// themselves.
type relayPeerListener struct {
	inner   net.Listener
	cluster *relayCluster
	conns   chan net.Conn

	mu      sync.Mutex
	proving int                // handshakes running
	from    map[netip.Addr]int // handshakes running, by remote address

	done      chan struct{}
	closeOnce sync.Once
}

// take reserves a handshake for a connection from addr, or says the port
// has none to give it.
func (l *relayPeerListener) take(addr netip.Addr) bool {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.proving >= relayPeerHandshakes || l.from[addr] >= relayPeerHandshakesFromAddress {
		return false
	}
	l.proving++
	l.from[addr]++
	return true
}

func (l *relayPeerListener) give(addr netip.Addr) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.proving--
	if l.from[addr]--; l.from[addr] <= 0 {
		delete(l.from, addr)
	}
}

func relayRemoteAddr(conn net.Conn) netip.Addr {
	if tcp, ok := conn.RemoteAddr().(*net.TCPAddr); ok {
		return tcp.AddrPort().Addr().Unmap()
	}
	return netip.Addr{}
}

func (l *relayPeerListener) accept() {
	for {
		conn, err := l.inner.Accept()
		if err != nil {
			select {
			case <-l.done:
				return
			default:
			}
			if errors.Is(err, net.ErrClosed) {
				return
			}
			time.Sleep(10 * time.Millisecond)
			continue
		}
		addr := relayRemoteAddr(conn)
		if !l.take(addr) {
			conn.Close()
			continue
		}
		go func() {
			defer l.give(addr)
			if !l.cluster.listedIP(addr) {
				conn.Close()
				return
			}
			secure, err := l.cluster.auth.handshake(context.Background(), conn, true)
			if err != nil {
				conn.Close()
				relayLogRefusal("relay peers: refused %s on the peer port: %v", conn.RemoteAddr(), err)
				return
			}
			select {
			case l.conns <- secure:
			case <-l.done:
				secure.Close()
			}
		}()
	}
}

func (l *relayPeerListener) Accept() (net.Conn, error) {
	select {
	case conn := <-l.conns:
		return conn, nil
	case <-l.done:
		return nil, net.ErrClosed
	}
}

func (l *relayPeerListener) Close() error {
	l.closeOnce.Do(func() { close(l.done) })
	return l.inner.Close()
}

func (l *relayPeerListener) Addr() net.Addr { return l.inner.Addr() }

// ── Forwarding ──

type relayForwardingKey struct{}

// relayForwarding is where one request goes, and what serves it when that
// instance cannot be reached: unreachable says whether it was left out of
// the members, so the next in line may be tried.
type relayForwarding struct {
	addr, route string
	client      netip.Addr
	path        []string
	fallback    func(w http.ResponseWriter, r *http.Request, unreachable bool)
	in          *http.Request // as it arrived: the fallback serves it, not the rewritten copy
}

// relayForwardsActive counts the requests and WebSockets this instance
// forwards right now; a drain waits for them too.
var relayForwardsActive atomic.Int64

// forward proxies r, byte for byte, to another instance over the peer port.
// A request that already passed through as many instances as a request
// may is served here instead.
func (c *relayCluster) forward(w http.ResponseWriter, r *http.Request, to *relayForwarding) {
	to.path = append(relayPathOf(r), c.instance)
	if len(to.path) > relayForwardHops {
		to.fallback(w, r, false)
		return
	}
	to.in = r
	relayForwardsActive.Add(1)
	defer relayForwardsActive.Add(-1)
	c.proxy.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), relayForwardingKey{}, to)))
}

func (c *relayCluster) rewrite(pr *httputil.ProxyRequest) {
	to := pr.In.Context().Value(relayForwardingKey{}).(*relayForwarding)
	pr.Out.URL.Scheme, pr.Out.URL.Host = "https", to.addr
	pr.Out.Host = pr.In.Host
	for name := range pr.Out.Header {
		if strings.HasPrefix(name, "Imprint-Relay-") || strings.HasPrefix(name, "Imprint-Peer-") {
			pr.Out.Header.Del(name)
		}
	}
	// The client as this instance counts it: the next counts the same one.
	pr.Out.Header.Set("X-Forwarded-For", to.client.String())
	pr.Out.Header.Set(relayRouteHeader, to.route)
	pr.Out.Header.Set(relayPathHeader, strings.Join(to.path, ","))
}

func (c *relayCluster) forwardFailed(w http.ResponseWriter, r *http.Request, err error) {
	to := r.Context().Value(relayForwardingKey{}).(*relayForwarding)
	if r.Context().Err() != nil {
		return // the client left
	}
	var dial *relayDialError
	unreachable := errors.As(err, &dial)
	if unreachable {
		c.markDown(to.addr)
	} else {
		log.Printf("relay peers: forwarding to %s failed (%v); serving it here", to.addr, err)
	}
	to.fallback(w, to.in, unreachable)
}
