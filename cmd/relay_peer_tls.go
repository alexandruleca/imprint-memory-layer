package cmd

import (
	"bytes"
	"context"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/hex"
	"encoding/pem"
	"errors"
	"fmt"
	"net"
	"net/netip"
	"os"
	"regexp"
	"slices"
	"strings"
	"time"
)

type peerFiles struct {
	cert, key, ca, secret string
	optional              bool
}

type relayPeerAuth struct {
	config   *tls.Config
	secret   []byte
	optional bool
}

func loadPeerPair(certPath, keyPath string) (tls.Certificate, error) {
	pair, err := tls.LoadX509KeyPair(certPath, keyPath)
	if err == nil && pair.Leaf == nil { // Go 1.25 with GODEBUG=x509keypairleaf=0
		pair.Leaf, err = x509.ParseCertificate(pair.Certificate[0])
	}
	return pair, err
}

// Load one immutable generation before either listener opens. A trust bundle
// can contain both private roots while the cluster rolls to a new CA.
func (f peerFiles) load(cluster string) (*relayPeerAuth, error) {
	if f.cert == "" || f.key == "" || f.ca == "" {
		return nil, errors.New("--peers requires --peer-tls-cert, --peer-tls-key and --peer-tls-ca")
	}
	cert, err := loadPeerPair(f.cert, f.key)
	if err != nil {
		return nil, fmt.Errorf("--peer-tls-cert/--peer-tls-key: %w", err)
	}
	data, err := os.ReadFile(f.ca)
	if err != nil {
		return nil, fmt.Errorf("--peer-tls-ca: %w", err)
	}
	roots := x509.NewCertPool()
	for {
		data = bytes.TrimSpace(data)
		block, rest := pem.Decode(data)
		if block == nil || block.Type != "CERTIFICATE" || !bytes.HasPrefix(data, []byte("-----BEGIN CERTIFICATE-----")) {
			return nil, errors.New("--peer-tls-ca requires a PEM bundle of cluster CA certificates")
		}
		ca, err := x509.ParseCertificate(block.Bytes)
		if err != nil || !ca.IsCA || !ca.BasicConstraintsValid {
			return nil, errors.New("--peer-tls-ca contains an invalid CA")
		}
		roots.AddCert(ca)
		data = bytes.TrimSpace(rest)
		if len(data) == 0 {
			break
		}
	}
	if _, err := peerMemberName(cert.Leaf, cluster); err != nil {
		return nil, fmt.Errorf("--peer-tls-cert: %w", err)
	}
	chain := x509.NewCertPool()
	for _, der := range cert.Certificate[1:] {
		issuer, err := x509.ParseCertificate(der)
		if err != nil {
			return nil, fmt.Errorf("--peer-tls-cert: %w", err)
		}
		chain.AddCert(issuer)
	}
	// VerifyOptions.KeyUsages is an OR. Check each direction separately.
	for _, usage := range []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth, x509.ExtKeyUsageServerAuth} {
		if _, err := cert.Leaf.Verify(x509.VerifyOptions{Roots: roots, Intermediates: chain,
			DNSName: cluster, KeyUsages: []x509.ExtKeyUsage{usage}}); err != nil {
			return nil, fmt.Errorf("--peer-tls-cert: %w", err)
		}
	}

	auth := &relayPeerAuth{config: &tls.Config{
		MinVersion:             tls.VersionTLS13,
		MaxVersion:             tls.VersionTLS13,
		Certificates:           []tls.Certificate{cert},
		RootCAs:                roots,
		ClientCAs:              roots,
		ClientAuth:             tls.RequireAndVerifyClientCert,
		ServerName:             cluster,
		SessionTicketsDisabled: true,
	}}
	if f.secret != "" {
		auth.secret, err = loadPeerSecret(f.secret)
		if err != nil {
			return nil, fmt.Errorf("--peer-secret: %w", err)
		}
		auth.optional = f.optional
	} else if f.optional {
		return nil, errors.New("--peer-secret-optional requires --peer-secret during migration")
	}
	return auth, nil
}

// Allow underscores in Swarm stack/service names. No wildcards or Common
// Name fallback: one exact cluster DNS SAN and one member DNS or IP SAN.
var peerDNSName = regexp.MustCompile(`^[a-zA-Z0-9_-]+(\.[a-zA-Z0-9_-]+)*$`)

func peerMemberName(cert *x509.Certificate, cluster string) (string, error) {
	if cert.IsCA || !slices.Contains(cert.ExtKeyUsage, x509.ExtKeyUsageClientAuth) ||
		!slices.Contains(cert.ExtKeyUsage, x509.ExtKeyUsageServerAuth) {
		return "", errors.New("need a relay leaf with both clientAuth and serverAuth")
	}
	if !peerDNSName.MatchString(cluster) || net.ParseIP(cluster) != nil ||
		len(cert.DNSNames)+len(cert.IPAddresses) != 2 || !slices.Contains(cert.DNSNames, cluster) {
		return "", fmt.Errorf("need exact cluster DNS SAN %q and one member DNS or IP SAN", cluster)
	}
	if len(cert.IPAddresses) == 1 {
		return cert.IPAddresses[0].String(), nil
	}
	for _, name := range cert.DNSNames {
		if !strings.EqualFold(name, cluster) && peerDNSName.MatchString(name) && net.ParseIP(name) == nil {
			return name, nil
		}
	}
	return "", errors.New("need a distinct member DNS name or IP address")
}

// Keep the random process suffix so restarting with the same key still
// invalidates registrations. A peer can only claim its own key's prefix.
func peerKeyID(cert *x509.Certificate) string {
	sum := sha256.Sum256(cert.RawSubjectPublicKeyInfo)
	return hex.EncodeToString(sum[:16]) + "."
}

func peerOwnsInstance(state *tls.ConnectionState, instance string) bool {
	if state == nil || len(state.VerifiedChains) == 0 {
		return false
	}
	suffix, ok := strings.CutPrefix(instance, peerKeyID(state.PeerCertificates[0]))
	if !ok || len(suffix) != 16 {
		return false
	}
	_, err := hex.DecodeString(suffix)
	return err == nil
}

// Go checks the chain, usage, time and (on the dialer) server name first.
// Check the same cluster and the socket's individual identity on BOTH ends.
// A per-member DNS record lets an instance move without reissuing its key.
func (a *relayPeerAuth) verify(ctx context.Context, remote netip.Addr, state tls.ConnectionState) error {
	leaf := state.PeerCertificates[0]
	if peerKeyID(leaf) == peerKeyID(a.config.Certificates[0].Leaf) {
		return errors.New("peer presented this relay's own key")
	}
	name, err := peerMemberName(leaf, a.config.ServerName)
	if err != nil {
		return err
	}
	addrs, err := net.DefaultResolver.LookupNetIP(ctx, "ip", name)
	if err != nil {
		return fmt.Errorf("lookup of relay %q: %w", name, err)
	}
	for _, addr := range addrs {
		if addr.Unmap() == remote {
			return nil
		}
	}
	return fmt.Errorf("relay %q does not match peer address %s", name, remote)
}

// Expire even a continuously reused HTTP connection or upgraded WebSocket
// when either end's credentials expire. HTTP can reset socket deadlines.
type expiringPeerConn struct {
	net.Conn
	expiry *time.Timer
}

func (c *expiringPeerConn) Close() error {
	if c.expiry != nil {
		c.expiry.Stop()
	}
	return c.Conn.Close()
}

func (a *relayPeerAuth) handshake(ctx context.Context, raw net.Conn, server bool) (*tls.Conn, error) {
	ctx, cancel := context.WithTimeout(ctx, relayPeerAuthTimeout)
	defer cancel()
	// TLS and the migration challenge share one absolute deadline.
	deadline, _ := ctx.Deadline()
	if err := raw.SetDeadline(deadline); err != nil {
		return nil, err
	}
	config := a.config.Clone()
	config.VerifyConnection = func(state tls.ConnectionState) error {
		return a.verify(ctx, relayRemoteAddr(raw), state)
	}
	socket := &expiringPeerConn{Conn: raw}
	var conn *tls.Conn
	if server {
		if err := raw.SetReadDeadline(time.Now().Add(relayPeerFirstBytes)); err != nil {
			return nil, err
		}
		config.GetConfigForClient = func(*tls.ClientHelloInfo) (*tls.Config, error) {
			return nil, raw.SetReadDeadline(deadline)
		}
		conn = tls.Server(socket, config)
	} else {
		conn = tls.Client(socket, config)
	}
	if err := conn.HandshakeContext(ctx); err != nil {
		return nil, err
	}
	until := config.Certificates[0].Leaf.NotAfter
	for _, cert := range conn.ConnectionState().VerifiedChains[0] {
		if cert.NotAfter.Before(until) {
			until = cert.NotAfter
		}
	}
	if err := a.checkPeerSecret(conn, server); err != nil {
		return nil, err
	}
	if err := raw.SetDeadline(time.Time{}); err != nil {
		return nil, err
	}
	if !time.Now().Before(until) {
		return nil, errors.New("relay credential expired during authentication")
	}
	socket.expiry = time.AfterFunc(time.Until(until), func() { raw.Close() })
	return conn, nil
}
