package cmd

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"io"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

const testClusterName = "tasks.stack_relay"

// Each simulated process gets a fresh key under the same ephemeral CA.
var testPeerCA = sync.OnceValues(func() (tls.Certificate, error) {
	temp, err := os.MkdirTemp("", "relay-ca")
	if err != nil {
		return tls.Certificate{}, err
	}
	defer os.RemoveAll(temp)
	dir := filepath.Join(temp, "ca")
	if err := relayPKI([]string{"init", dir}); err != nil {
		return tls.Certificate{}, err
	}
	return readPeerPair(dir, "ca")
})

func testPeerFiles(t *testing.T, edit func(*x509.Certificate)) peerFiles {
	t.Helper()
	ca, err := testPeerCA()
	if err != nil {
		t.Fatal(err)
	}
	template := &x509.Certificate{
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour),
		KeyUsage:    x509.KeyUsageDigitalSignature,
		ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth, x509.ExtKeyUsageServerAuth},
		DNSNames:    []string{testClusterName}, IPAddresses: []net.IP{net.IPv4(127, 0, 0, 1)},
	}
	if edit != nil {
		edit(template)
	}
	dir := filepath.Join(t.TempDir(), "node")
	if err := writePeerPair(dir, "peer", template, &ca); err != nil {
		t.Fatal(err)
	}
	files := peerFiles{cert: filepath.Join(dir, "peer.crt"), key: filepath.Join(dir, "peer.key"), ca: filepath.Join(dir, "ca.crt")}
	if err := os.WriteFile(files.ca, pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: ca.Certificate[0]}), 0600); err != nil {
		t.Fatal(err)
	}
	return files
}

func testPeerAuth(t *testing.T, secret []byte) *relayPeerAuth {
	t.Helper()
	auth, err := testPeerFiles(t, nil).load(testClusterName)
	if err != nil {
		t.Fatal(err)
	}
	auth.secret = secret
	return auth
}

func TestRelayPeerTLSRefusesInvalidCredentials(t *testing.T) {
	for name, edit := range map[string]func(*x509.Certificate){
		"expired":          func(c *x509.Certificate) { c.NotAfter = time.Now().Add(-time.Minute) },
		"not yet valid":    func(c *x509.Certificate) { c.NotBefore = time.Now().Add(time.Minute) },
		"another cluster":  func(c *x509.Certificate) { c.DNSNames[0] = "tasks.somewhere_else" },
		"wildcard cluster": func(c *x509.Certificate) { c.DNSNames[0] = "*.stack_relay" },
		"no member":        func(c *x509.Certificate) { c.IPAddresses = nil },
		"wrong member":     func(c *x509.Certificate) { c.IPAddresses[0] = net.IPv4(127, 0, 0, 2) },
		"wrong purpose":    func(c *x509.Certificate) { c.ExtKeyUsage = []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth} },
	} {
		t.Run(name, func(t *testing.T) {
			files := testPeerFiles(t, edit)
			if _, err := files.load(testClusterName); err == nil && name != "wrong member" {
				t.Fatal("relay would start with invalid credentials")
			}
			// A misconfigured remote may still present the invalid leaf. Test
			// both directions independently of our own startup checks.
			bad, err := loadPeerPair(files.cert, files.key)
			if err != nil {
				t.Fatal(err)
			}
			auth := testPeerAuth(t, nil)
			auth.config.Certificates = []tls.Certificate{bad}
			testPeerRefusedBothWays(t, testPeerAuth(t, nil), auth)
		})
	}
	t.Run("different root", func(t *testing.T) {
		old, new := issueTestPeer(t), issueTestPeer(t)
		testPeerRefusedBothWays(t, loadTestPeer(t, old), loadTestPeer(t, new))
	})
	t.Run("same key", func(t *testing.T) {
		auth := testPeerAuth(t, nil)
		testPeerRefusedBothWays(t, auth, auth)
	})
	t.Run("TLS 1.2", func(t *testing.T) {
		old := testPeerAuth(t, nil)
		old.config.MinVersion, old.config.MaxVersion = tls.VersionTLS12, tls.VersionTLS12
		testPeerRefusedBothWays(t, testPeerAuth(t, nil), old)
	})
}

func testPeerRefusedBothWays(t *testing.T, left, right *relayPeerAuth) {
	t.Helper()
	a, b := testInstanceWithAuth(t, left, nil), testInstanceWithAuth(t, right, nil)
	discoverAll(a, b)
	if _, err := a.hello(b.addr); err == nil {
		t.Error("accepted a refused peer as a server")
	}
	if _, err := b.hello(a.addr); err == nil {
		t.Error("accepted a refused peer as a client")
	}
}

func TestRelayPeerTLSRejectsPlaintextAndMissingClientCertificate(t *testing.T) {
	a, b := newTestInstance(t, nil, nil), newTestInstance(t, nil, nil)
	listAll(a, b)
	if a.peerCount() != 1 || b.peerCount() != 1 {
		t.Fatal("control connection failed")
	}
	for _, request := range []string{"GET / HTTP/1.1\r\nHost: relay\r\n\r\n", relayPeerMagic + strings.Repeat("x", relayPeerChallenge)} {
		conn, err := net.DialTimeout("tcp", b.addr, relayPeerDialTimeout)
		if err != nil {
			t.Fatal(err)
		}
		defer conn.Close()
		conn.SetDeadline(time.Now().Add(relayPeerAuthTimeout))
		_, _ = io.WriteString(conn, request)
		if n, err := conn.Read(make([]byte, 1)); n > 0 || err == nil || os.IsTimeout(err) {
			t.Fatalf("plaintext peer received an answer or hung: %d bytes, %v", n, err)
		}
	}
	noCert := a.auth.config.Clone()
	noCert.Certificates = nil
	dialer := &tls.Dialer{Config: noCert}
	ctx, cancel := context.WithTimeout(t.Context(), relayPeerAuthTimeout)
	defer cancel()
	conn, err := dialer.DialContext(ctx, "tcp", b.addr)
	// TLS 1.3 may deliver the server's rejection on the first read.
	if err == nil {
		defer conn.Close()
		conn.SetDeadline(time.Now().Add(relayPeerAuthTimeout))
		if n, err := conn.Read(make([]byte, 1)); n > 0 || err == nil || os.IsTimeout(err) {
			t.Fatalf("peer without client certificate received data or hung: %d bytes, %v", n, err)
		}
	}
	req, _ := http.NewRequest("GET", "http://"+b.addr+"/", nil)
	if _, err := a.transport.RoundTrip(req); err == nil {
		t.Fatal("transport attempted plaintext")
	}
}

func TestRelayPeerTLSRejectsForgedIdentityAndRemovedMembers(t *testing.T) {
	a, b := newTestInstance(t, nil, nil), newTestInstance(t, nil, nil)
	listAll(a, b)
	if _, err := a.hello(b.addr); err != nil {
		t.Fatal(err)
	}
	for _, op := range []string{"hello", "register", "draining"} {
		if err := a.call(t.Context(), b.addr, op, relayRegistration{Port: a.port, Instance: b.instance, Rooms: []string{"forged"}}, &struct{}{}); err == nil {
			t.Fatalf("a peer claimed another's identity in %s", op)
		}
	}
	if b.whereHere("forged") != "" || b.peerCount() != 1 {
		t.Fatal("forged call changed routing")
	}
	// Keep the connections pooled. Withdrawing the source excludes it even
	// with a valid certificate and a previously verified connection.
	*b.listed = nil
	b.refresh()
	if _, err := a.hello(b.addr); err == nil {
		t.Fatal("removed caller still admitted")
	}
	if _, err := b.hello(a.addr); err == nil {
		t.Fatal("removed destination still admitted")
	}
	listAll(a, b)
	if a.peerCount() != 1 || b.peerCount() != 1 {
		t.Fatal("relisted member could not reconnect")
	}
}

func TestRelayPeerTLSRollingRetirementOfHMAC(t *testing.T) {
	required := testPeerAuth(t, testPeerSecret)
	bridge := testPeerAuth(t, testPeerSecret)
	bridge.optional = true
	onlyTLS := testPeerAuth(t, nil)
	for _, pair := range [][2]*relayPeerAuth{{required, bridge}, {bridge, onlyTLS}} {
		a, b := testInstanceWithAuth(t, pair[0], nil), testInstanceWithAuth(t, pair[1], nil)
		listAll(a, b)
		if a.peerCount() != 1 || b.peerCount() != 1 {
			t.Fatal("HMAC rollout partitioned the cluster")
		}
	}
	testPeerRefusedBothWays(t, required, onlyTLS)
	wrong := testPeerAuth(t, []byte("this is a different secret"))
	wrong.optional = true
	testPeerRefusedBothWays(t, bridge, wrong)
}

func issueTestPeer(t *testing.T) peerFiles {
	t.Helper()
	dir := t.TempDir()
	ca, member := filepath.Join(dir, "ca"), filepath.Join(dir, "node")
	if err := relayPKI([]string{"init", ca}); err != nil {
		t.Fatal(err)
	}
	if err := relayPKI([]string{"issue", ca, testClusterName, "localhost", member}); err != nil {
		t.Fatal(err)
	}
	return peerFiles{ca: filepath.Join(ca, "ca.crt"), cert: filepath.Join(member, "peer.crt"), key: filepath.Join(member, "peer.key")}
}

func loadTestPeer(t *testing.T, files peerFiles) *relayPeerAuth {
	t.Helper()
	auth, err := files.load(testClusterName)
	if err != nil {
		t.Fatal(err)
	}
	return auth
}

func TestRelayPeerTLSRollingRootRotation(t *testing.T) {
	old, next := issueTestPeer(t), issueTestPeer(t)
	bundle := filepath.Join(t.TempDir(), "overlap.pem")
	var roots []byte
	for _, path := range []string{old.ca, next.ca} {
		root, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		roots = append(roots, root...)
	}
	if err := os.WriteFile(bundle, roots, 0600); err != nil {
		t.Fatal(err)
	}
	// The servers present different generations and resolve their individual
	// DNS names to the loopback address. Both must accept both roots.
	overlapOld, overlapNew := old, next
	overlapOld.ca, overlapNew.ca = bundle, bundle
	a, b := testInstanceWithAuth(t, loadTestPeer(t, overlapOld), nil), testInstanceWithAuth(t, loadTestPeer(t, overlapNew), nil)
	listAll(a, b)
	if a.peerCount() != 1 || b.peerCount() != 1 {
		t.Fatal("different leaf generations did not interoperate")
	}
	// Once the last old leaf has been replaced, removing the old root must
	// reject old credentials even when their holder trusts the new CA.
	testPeerRefusedBothWays(t, loadTestPeer(t, next), loadTestPeer(t, overlapOld))
}

func TestRelayPeerTLSLocalFiles(t *testing.T) {
	files := issueTestPeer(t)
	malformed := filepath.Join(t.TempDir(), "bad.pem")
	if err := os.WriteFile(malformed, []byte("not a certificate"), 0600); err != nil {
		t.Fatal(err)
	}
	for _, bad := range []peerFiles{
		{secret: files.key}, {cert: files.cert, key: files.key},
		{cert: files.cert, key: files.key, ca: files.cert},
		{cert: files.cert, key: files.key, ca: malformed},
		{cert: files.cert, key: issueTestPeer(t).key, ca: files.ca},
		{cert: malformed, key: files.key, ca: files.ca},
		{cert: files.cert, key: files.key, ca: files.ca, optional: true},
	} {
		if _, err := bad.load(testClusterName); err == nil {
			t.Fatal("started with incomplete or invalid peer configuration")
		}
	}
}

func TestRelayPeerTLSForwardBindsBothEnds(t *testing.T) {
	entry := newTestInstance(t, nil, nil)
	holder := newTestInstance(t, nil, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.TLS == nil || r.TLS.Version != tls.VersionTLS13 || len(r.TLS.VerifiedChains) == 0 ||
			!r.TLS.PeerCertificates[0].Equal(entry.auth.config.Certificates[0].Leaf) {
			t.Error("forward arrived without the authenticated entry certificate over TLS 1.3")
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	listAll(entry, holder)
	for _, test := range []struct {
		path string
		want int
	}{
		{entry.instance, http.StatusNoContent},
		{holder.instance, http.StatusForbidden},
	} {
		req, err := http.NewRequestWithContext(t.Context(), http.MethodGet, "https://"+holder.addr+"/", nil)
		if err != nil {
			t.Fatal(err)
		}
		req.Header.Set(relayRouteHeader, relayRouteHolder)
		req.Header.Set(relayPathHeader, test.path)
		resp, err := entry.transport.RoundTrip(req)
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		if resp.StatusCode != test.want {
			t.Fatalf("forward got %d, want %d", resp.StatusCode, test.want)
		}
		if resp.TLS == nil || resp.TLS.Version != tls.VersionTLS13 || len(resp.TLS.VerifiedChains) == 0 ||
			!resp.TLS.PeerCertificates[0].Equal(holder.auth.config.Certificates[0].Leaf) {
			t.Fatal("forwarder did not verify the holder's certificate over TLS 1.3")
		}
	}
}

func TestRelayPeerPKIRotatesFromThePublicCertificate(t *testing.T) {
	files := issueTestPeer(t)
	original := loadTestPeer(t, files)
	if err := os.Remove(files.key); err != nil {
		t.Fatal(err)
	}
	out := filepath.Join(t.TempDir(), "next")
	args := []string{"rotate", filepath.Dir(files.ca), filepath.Dir(files.cert), out}
	if err := relayPKI(args); err != nil {
		t.Fatal(err)
	}
	if err := relayPKI(args); err == nil {
		t.Fatal("overwrote a previous key directory")
	}
	rotated := loadTestPeer(t, peerFiles{ca: files.ca, cert: filepath.Join(out, "peer.crt"), key: filepath.Join(out, "peer.key")})
	leaf := rotated.config.Certificates[0].Leaf
	if peerKeyID(leaf) == peerKeyID(original.config.Certificates[0].Leaf) {
		t.Fatal("rotation reused a private key")
	}
	if name, err := peerMemberName(leaf, testClusterName); err != nil || name != "localhost" {
		t.Fatalf("rotation changed the member identity to %q: %v", name, err)
	}
}
