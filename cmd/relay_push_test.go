package cmd

import (
	"bytes"
	"crypto"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"log"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

const pushTestHost = "push.example.org"

type pushTestService struct {
	gateway     *pushGateway
	flags       []string
	auth, sends atomic.Int32
	reject      atomic.Bool
	messages    chan map[string]any
}

func newPushTest(t *testing.T) *pushTestService {
	t.Helper()
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	s := &pushTestService{messages: make(chan map[string]any, 16)}
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "POST" {
			t.Error("not a POST")
		}
		switch r.URL.Path {
		case "/token":
			s.auth.Add(1)
			fields := strings.Split(r.FormValue("assertion"), ".")
			if len(fields) != 3 || r.FormValue("grant_type") != "urn:ietf:params:oauth:grant-type:jwt-bearer" {
				t.Error("invalid token request")
				w.WriteHeader(400)
				return
			}
			decode := base64.RawURLEncoding.DecodeString
			header, _ := decode(fields[0])
			claims, _ := decode(fields[1])
			sig, _ := decode(fields[2])
			hash := sha256.Sum256([]byte(fields[0] + "." + fields[1]))
			var c struct {
				Iss, Aud, Scope string
				Iat, Exp        int64
			}
			if !bytes.Contains(header, []byte("RS256")) || json.Unmarshal(claims, &c) != nil ||
				c.Iss != "test@example.org" || c.Scope != "https://www.googleapis.com/auth/firebase.messaging" ||
				c.Aud != "https://"+r.Host+"/token" || c.Exp-c.Iat != 3600 ||
				rsa.VerifyPKCS1v15(&key.PublicKey, crypto.SHA256, hash[:], sig) != nil {
				t.Error("invalid signed assertion")
			}
			_, _ = w.Write([]byte(`{"access_token":"fake-access","expires_in":3600}`))
		case "/v1/projects/test-project/messages:send":
			s.sends.Add(1)
			if r.Header.Get("Authorization") != "Bearer fake-access" {
				t.Error("missing access token")
			}
			var envelope struct{ Message map[string]any }
			if json.NewDecoder(r.Body).Decode(&envelope) != nil {
				t.Error("invalid data message")
			}
			if s.reject.Load() {
				http.Error(w, "secret-registration", 400)
				return
			}
			s.messages <- envelope.Message
			_, _ = w.Write([]byte("{}"))
		default:
			t.Error("unexpected upstream path")
		}
	}))
	t.Cleanup(server.Close)
	dir := t.TempDir()
	path := filepath.Join(dir, "account.json")
	der, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		t.Fatal(err)
	}
	account, _ := json.Marshal(map[string]string{"project_id": "test-project", "token_uri": server.URL + "/token",
		"client_email": "test@example.org", "private_key": string(pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der}))})
	if err := os.WriteFile(path, account, 0600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("IMPRINT_PUSH_KEY", strings.Repeat("cd", 32))
	s.flags, err = relayArgs([]string{"--push-credentials=" + path, "--push-host", pushTestHost})
	if err != nil {
		t.Fatal(err)
	}
	s.gateway, err = loadRelayPush(s.flags)
	if err != nil {
		t.Fatal(err)
	}
	f := &s.gateway.fcm
	if f.sendURL != "https://fcm.googleapis.com/v1/projects/test-project/messages:send" {
		t.Fatal("wrong send URL")
	}
	f.sendURL = strings.Replace(f.sendURL, "https://fcm.googleapis.com", server.URL, 1)
	f.client.Transport = server.Client().Transport
	return s
}

func pushPost(h http.Handler, endpoint, body, urgency string) *httptest.ResponseRecorder {
	r := httptest.NewRequest(http.MethodPost, endpoint, strings.NewReader(body))
	r.Header.Set("TTL", "600")
	r.Header.Set("Content-Encoding", "aes128gcm")
	r.Header.Set("Urgency", urgency)
	r.Header.Set("Topic", "waiting")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	return w
}

func TestRelayPushSealedAcrossInstances(t *testing.T) {
	s := newPushTest(t)
	var logs bytes.Buffer
	prev := log.Writer()
	log.SetOutput(&logs)
	defer log.SetOutput(prev)
	// A separate gateway issues the endpoint without sharing a registration table.
	issuer, err := loadRelayPush(s.flags)
	if err != nil {
		t.Fatal(err)
	}
	registered := pushPost(issuer, "https://"+pushTestHost+"/v1/register", `{"token":"secret-registration"}`, "")
	var result struct{ Endpoint string }
	if registered.Code != 201 || json.Unmarshal(registered.Body.Bytes(), &result) != nil ||
		!strings.HasPrefix(result.Endpoint, "https://"+pushTestHost+"/v1/") || strings.Contains(result.Endpoint, "=") ||
		strings.Contains(registered.Body.String(), "secret-registration") || registered.Header().Get("Cache-Control") != "no-store" {
		t.Fatal("expected a sealed endpoint only")
	}
	if len(issuer.endpoints.table.buckets) != 0 || issuer.endpoint("secret-registration") == result.Endpoint {
		t.Fatal("registration retained state or reused a nonce")
	}
	ciphertext := "\x00\xffopaque-ciphertext"
	for _, urgency := range []string{"high", "normal", "low"} {
		if w := pushPost(s.gateway, result.Endpoint, ciphertext, urgency); w.Code != 201 {
			t.Fatalf("send: %d", w.Code)
		}
		message := <-s.messages
		data := message["data"].(map[string]any)
		android := message["android"].(map[string]any)
		priority := "NORMAL"
		if urgency == "high" {
			priority = "HIGH"
		}
		if len(message) != 3 || len(data) != 1 || data["ciphertext"] != base64.StdEncoding.EncodeToString([]byte(ciphertext)) ||
			message["token"] != "secret-registration" || android["priority"] != priority ||
			android["ttl"] != "600s" || android["collapse_key"] != "waiting" {
			t.Fatal("unexpected data message")
		}
	}
	if s.auth.Load() != 1 {
		t.Fatal("OAuth token was not reused")
	}
	// The one entry retained for the destination is a digest and a rate
	// allowance. A fresh registration of that token uses the same allowance.
	digest := sha256.Sum256([]byte("secret-registration"))
	limits := s.gateway.endpoints.table.buckets
	if len(limits) != 1 || limits[netip.AddrFrom16([16]byte(digest[:16]))] == nil {
		t.Fatal("only the token digest should identify an endpoint")
	}
	s.gateway.fcm.refresh = time.Now().Add(-time.Second)
	s.reject.Store(true)
	w := pushPost(s.gateway, result.Endpoint, ciphertext, "")
	if w.Code != 502 || w.Body.Len() != 0 || s.auth.Load() != 2 {
		t.Fatal("refresh or upstream error handling")
	}
	for _, secret := range []string{"secret-registration", result.Endpoint, "opaque-ciphertext", "fake-access",
		base64.StdEncoding.EncodeToString([]byte(ciphertext))} {
		if strings.Contains(logs.String(), secret) {
			t.Error("push secret logged")
		}
	}
}

func TestRelayPushBodyAndTTLLimits(t *testing.T) {
	s := newPushTest(t)
	body := strings.Repeat("x", 4096)
	r := httptest.NewRequest("POST", s.gateway.endpoint("one"), strings.NewReader(body))
	r.Header.Set("TTL", "3000000")
	r.Header.Set("Content-Encoding", "aes128gcm")
	w := httptest.NewRecorder()
	s.gateway.ServeHTTP(w, r)
	if w.Code != 201 {
		t.Fatal("maximum Web Push body rejected")
	}
	message := <-s.messages
	android := message["android"].(map[string]any)
	if android["priority"] != "NORMAL" || android["ttl"] != "2419200s" || android["collapse_key"] != nil {
		t.Fatal("wrong defaults or TTL limit")
	}
}

func TestRelayPushRejectsTamperAndBadRequests(t *testing.T) {
	s := newPushTest(t)
	g := s.gateway
	endpoint := g.endpoint("private")
	prefix := "https://" + pushTestHost + "/v1/"
	data, _ := base64.RawURLEncoding.DecodeString(strings.TrimPrefix(endpoint, prefix))
	for _, i := range []int{0, 1, len(data) - 1} {
		data[i] ^= 1
		w := pushPost(g, prefix+base64.RawURLEncoding.EncodeToString(data), "opaque", "")
		if w.Code != 404 || w.Body.Len() != 0 {
			t.Fatal("modified seal accepted")
		}
		data[i] ^= 1
	}
	for _, bad := range []string{prefix + "private", endpoint[:len(endpoint)-3], prefix + "!!!",
		strings.Replace(endpoint, pushTestHost, "sync.example.org", 1)} {
		if w := pushPost(g, bad, "opaque", ""); w.Code != 404 {
			t.Fatal("invalid endpoint accepted")
		}
	}
	if w := pushPost(g, endpoint, strings.Repeat("x", 4097), ""); w.Code != 413 {
		t.Fatal("oversized body")
	}
	for _, ttl := range []string{"-1", "bad", "", "12"} {
		r := httptest.NewRequest("POST", endpoint, strings.NewReader("body"))
		r.Header.Set("TTL", ttl)
		if ttl != "12" {
			r.Header.Set("Content-Encoding", "aes128gcm")
		}
		w := httptest.NewRecorder()
		g.ServeHTTP(w, r)
		if w.Code != 400 {
			t.Fatal("missing encoding or invalid TTL")
		}
	}
	if s.auth.Load() != 0 || s.sends.Load() != 0 {
		t.Fatal("bad request reached upstream")
	}
}

func TestRelayPushLimits(t *testing.T) {
	s := newPushTest(t)
	g := s.gateway
	g.endpoints.table.burst, g.endpoints.table.refill = 1, time.Hour
	g.addresses.table.burst, g.addresses.table.refill = 2, time.Hour
	proxies, cf := relayTrustedProxies, relayCloudflare
	defer func() { relayTrustedProxies, relayCloudflare = proxies, cf }()
	relayTrustedProxies, _ = parseTrustedProxies("10.0.0.1")
	relayCloudflare, _ = parseCloudflareRanges("192.0.2.0/24")
	post := func(visitor, endpoint string, want int) {
		t.Helper()
		r := httptest.NewRequest("POST", endpoint, strings.NewReader("ciphertext"))
		r.RemoteAddr = "10.0.0.1:1234"
		r.Header.Set("X-Forwarded-For", "192.0.2.1")
		r.Header.Set("CF-Connecting-IP", visitor)
		r.Header.Set("TTL", "10")
		r.Header.Set("Content-Encoding", "aes128gcm")
		w := httptest.NewRecorder()
		g.ServeHTTP(w, r)
		if w.Code != want {
			t.Fatalf("got %d, want %d", w.Code, want)
		}
	}
	first, second := g.endpoint("one"), g.endpoint("two")
	post("198.51.100.1", first, 201)
	post("198.51.100.2", first, 429)
	post("198.51.100.1", g.endpoint("one"), 429)
	post("198.51.100.1", second, 429)
	post("198.51.100.2", second, 201)
	if s.sends.Load() != 2 {
		t.Fatal("limited send reached upstream")
	}
	var limits pushLimits
	for i := 0; i <= shareCommentAddresses; i++ {
		ok := limits.allow(netip.AddrFrom4([4]byte{10, 0, byte(i >> 8), byte(i)}))
		if ok != (i < shareCommentAddresses) {
			t.Fatal("unbounded table")
		}
	}
}

func TestRelayPushConfigurationAndHealth(t *testing.T) {
	s := newPushTest(t)
	old := relayPush
	defer func() { relayPush = old }()
	for _, gateway := range []*pushGateway{nil, s.gateway} {
		relayPush = gateway
		h := relayServer("v1", relayPage, nil)
		w := httptest.NewRecorder()
		h.ServeHTTP(w, httptest.NewRequest("GET", "/health", nil))
		var health map[string]any
		if json.Unmarshal(w.Body.Bytes(), &health) != nil || health["push"] != (gateway != nil) ||
			strings.Contains(w.Body.String(), pushTestHost) {
			t.Fatal("health must only disclose a boolean")
		}
		w = pushPost(h, "https://"+pushTestHost+"/v1/register", `{"token":"abc"}`, "")
		if gateway == nil && w.Code != 404 || gateway != nil && w.Code != 201 {
			t.Fatal("gateway mounting")
		}
	}
	if g, err := loadRelayPush(nil); g != nil || err != nil {
		t.Fatal("enabled without credentials")
	}
	t.Setenv("IMPRINT_PUSH_KEY", "too-short")
	if _, err := loadRelayPush(s.flags); err == nil {
		t.Fatal("invalid key accepted")
	}
	file := filepath.Join(t.TempDir(), "key")
	if err := os.WriteFile(file, []byte(strings.Repeat("ab", 32)+"\n"), 0600); err != nil {
		t.Fatal(err)
	}
	other, err := loadRelayPush(append(s.flags, "--push-key", file))
	if err != nil || other.open(strings.TrimPrefix(s.gateway.endpoint("old"), "https://"+pushTestHost+"/v1/")) != nil {
		t.Fatal("key rotation")
	}
}
