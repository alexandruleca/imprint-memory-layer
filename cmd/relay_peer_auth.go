package cmd

// Relay instances prove to each other that they hold the operator's peer
// secret before either says anything else on the peer port (ADR 0415). Each
// side sends a random challenge and answers the other's with an HMAC-SHA256
// of both challenges under the secret, so the secret never crosses the
// network and an answer cannot be replayed on another connection or
// reflected back as the other side's.
//
//	dialer   → listener  magic, the dialer's challenge
//	listener → dialer    magic, the listener's challenge, HMAC("listener", dialer's, listener's)
//	dialer   → listener  HMAC("dialer", listener's, dialer's)
//
// Every read has a fixed size and the whole exchange a deadline. After it,
// the connection carries HTTP between the two instances.

import (
	"bytes"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"net"
	"time"
)

const (
	relayPeerMagic       = "imprint-relay-peer/1\n"
	relayPeerChallenge   = 32
	relayPeerAuthTimeout = 5 * time.Second
	// A connection to the peer port whose first bytes are later than this
	// is no instance: an instance writes them as soon as it connects.
	relayPeerFirstBytes = 2 * time.Second
	// A secret shorter than this is not one an operator drew at random.
	relayPeerSecretMin = 16
)

var errRelayPeerRefused = errors.New("the other side did not prove it holds the peer secret")

func relayPeerMAC(secret []byte, label string, first, second []byte) []byte {
	mac := hmac.New(sha256.New, secret)
	mac.Write([]byte(label))
	mac.Write([]byte{0})
	mac.Write(first)
	mac.Write(second)
	return mac.Sum(nil)
}

func relayPeerNonce() ([]byte, error) {
	nonce := make([]byte, relayPeerChallenge)
	if _, err := rand.Read(nonce); err != nil {
		return nil, err
	}
	return nonce, nil
}

// relayPeerDial authenticates conn as the instance that opened it, and the
// instance it reached.
func relayPeerDial(conn net.Conn, secret []byte) error {
	_ = conn.SetDeadline(time.Now().Add(relayPeerAuthTimeout))
	defer conn.SetDeadline(time.Time{})
	mine, err := relayPeerNonce()
	if err != nil {
		return err
	}
	if _, err := conn.Write(append([]byte(relayPeerMagic), mine...)); err != nil {
		return err
	}
	reply := make([]byte, len(relayPeerMagic)+relayPeerChallenge+sha256.Size)
	if _, err := io.ReadFull(conn, reply); err != nil {
		return err
	}
	if string(reply[:len(relayPeerMagic)]) != relayPeerMagic {
		return errRelayPeerRefused
	}
	theirs := reply[len(relayPeerMagic) : len(relayPeerMagic)+relayPeerChallenge]
	if !hmac.Equal(reply[len(relayPeerMagic)+relayPeerChallenge:], relayPeerMAC(secret, "listener", mine, theirs)) {
		return errRelayPeerRefused
	}
	_, err = conn.Write(relayPeerMAC(secret, "dialer", theirs, mine))
	return err
}

// relayPeerAccept authenticates conn as the instance that accepted it, and
// the instance that opened it. The connection carries nothing else unless
// it returns nil.
func relayPeerAccept(conn net.Conn, secret []byte) error {
	began := time.Now()
	_ = conn.SetDeadline(began.Add(relayPeerFirstBytes))
	defer conn.SetDeadline(time.Time{})
	first := make([]byte, len(relayPeerMagic)+relayPeerChallenge)
	if _, err := io.ReadFull(conn, first); err != nil {
		return err
	}
	_ = conn.SetDeadline(began.Add(relayPeerAuthTimeout))
	if string(first[:len(relayPeerMagic)]) != relayPeerMagic {
		return errRelayPeerRefused
	}
	theirs := first[len(relayPeerMagic):]
	mine, err := relayPeerNonce()
	if err != nil {
		return err
	}
	reply := append(append([]byte(relayPeerMagic), mine...), relayPeerMAC(secret, "listener", theirs, mine)...)
	if _, err := conn.Write(reply); err != nil {
		return err
	}
	answer := make([]byte, sha256.Size)
	if _, err := io.ReadFull(conn, answer); err != nil {
		return err
	}
	if !hmac.Equal(answer, relayPeerMAC(secret, "dialer", mine, theirs)) {
		return errRelayPeerRefused
	}
	return nil
}

// loadPeerSecret reads --peer-secret: the file's contents without the
// whitespace around them, so a secret written with a trailing newline on
// one instance and without on another is the same secret.
func loadPeerSecret(path string) ([]byte, error) {
	_, data, err := readShareList(path)
	if err != nil {
		return nil, err
	}
	secret := bytes.TrimSpace(data)
	if len(secret) < relayPeerSecretMin {
		return nil, fmt.Errorf("%s holds %d bytes; a peer secret is at least %d random bytes, "+
			"such as the output of `openssl rand -hex 32`", path, len(secret), relayPeerSecretMin)
	}
	return secret, nil
}
