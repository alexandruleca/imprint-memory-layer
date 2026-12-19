package cmd

// Offline tooling. The relay process only ever needs its own key, certificate
// and the public trust bundle. Issue into a new directory for every rotation.
import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/pem"
	"errors"
	"fmt"
	"net"
	"os"
	"path/filepath"
	"time"
)

const relayPKIUsage = `  istaryo relay pki init CA-DIR
  istaryo relay pki issue CA-DIR CLUSTER-DNS MEMBER-DNS-OR-IP NEW-DIR
  istaryo relay pki rotate CA-DIR OLD-DIR NEW-DIR
`

func relayPKI(args []string) error {
	now := time.Now()
	cert := &x509.Certificate{
		NotBefore:             now.Add(-5 * time.Minute),
		BasicConstraintsValid: true,
	}
	if len(args) == 2 && args[0] == "init" {
		cert.Subject = pkix.Name{CommonName: "Istaryo relay cluster CA"}
		cert.IsCA, cert.MaxPathLenZero = true, true
		cert.KeyUsage = x509.KeyUsageCertSign
		cert.NotAfter = now.AddDate(5, 0, 0)
		return writePeerPair(args[1], "ca", cert, nil)
	}

	var cluster, member, dir string
	switch {
	case len(args) == 5 && args[0] == "issue":
		cluster, member, dir = args[2], args[3], args[4]
	case len(args) == 4 && args[0] == "rotate":
		// Rotation needs the old certificate only. Its private key can
		// remain on the relay or have been destroyed already.
		data, err := os.ReadFile(filepath.Join(args[2], "peer.crt"))
		if err != nil {
			return err
		}
		block, _ := pem.Decode(data)
		if block == nil || block.Type != "CERTIFICATE" {
			return errors.New("invalid old relay certificate")
		}
		old, err := x509.ParseCertificate(block.Bytes)
		if err != nil || len(old.DNSNames) == 0 {
			return errors.New("missing cluster DNS name in old certificate")
		}
		cluster, dir = old.DNSNames[0], args[3]
		member, err = peerMemberName(old, cluster)
		if err != nil {
			return err
		}
	default:
		return errors.New("usage:\n" + relayPKIUsage)
	}
	ca, err := readPeerPair(args[1], "ca")
	if err != nil {
		return err
	}
	if !ca.Leaf.IsCA || now.Before(ca.Leaf.NotBefore) || !now.Before(ca.Leaf.NotAfter) {
		return errors.New("the signing CA is invalid or outside its validity period")
	}
	cert.NotAfter = now.Add(90 * 24 * time.Hour)
	if cert.NotAfter.After(ca.Leaf.NotAfter) {
		return errors.New("rotate the signing CA before issuing another 90-day certificate")
	}
	cert.KeyUsage = x509.KeyUsageDigitalSignature
	cert.ExtKeyUsage = []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth, x509.ExtKeyUsageClientAuth}
	cert.DNSNames = []string{cluster}
	if ip := net.ParseIP(member); ip != nil {
		cert.IPAddresses = []net.IP{ip}
	} else {
		cert.DNSNames = append(cert.DNSNames, member)
	}
	if _, err := peerMemberName(cert, cluster); err != nil {
		return err
	}
	return writePeerPair(dir, "peer", cert, &ca)
}

func readPeerPair(dir, name string) (tls.Certificate, error) {
	base := filepath.Join(dir, name)
	return loadPeerPair(base+".crt", base+".key")
}

func writePeerPair(dir, name string, cert *x509.Certificate, ca *tls.Certificate) error {
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return err
	}
	parent, signer := cert, any(key)
	if ca != nil {
		parent, signer = ca.Leaf, ca.PrivateKey
	}
	der, err := x509.CreateCertificate(rand.Reader, cert, parent, &key.PublicKey, signer)
	if err != nil {
		return err
	}
	private, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		return err
	}
	if err := os.Mkdir(dir, 0700); err != nil {
		return fmt.Errorf("create a fresh output directory: %w", err)
	}
	base := filepath.Join(dir, name)
	if err := os.WriteFile(base+".key", pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: private}), 0600); err != nil {
		return err
	}
	return os.WriteFile(base+".crt", pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}), 0644)
}
