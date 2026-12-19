package cmd

import (
	"bytes"
	"context"
	"crypto"
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"errors"
	"io"
	"net/http"
	"net/netip"
	"net/url"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

// ADR 0511. Set once at startup. The registration itself lives only on the phone.
var relayPush *pushGateway

const (
	pushVersion    = 1
	pushBodyLimit  = 4096
	pushTokenLimit = 2048
	pushScope      = "https://www.googleapis.com/auth/firebase.messaging"
)

type pushGateway struct {
	host                 string
	seal                 cipher.AEAD
	addresses, endpoints pushLimits
	fcm                  pushFCM
}

// Reuse the visitor token bucket, with a hard ceiling even while every
// bucket is still busy. Only this wrapper accesses its table.
type pushLimits struct {
	mu    sync.Mutex
	table shareComments
}

func (l *pushLimits) allow(key netip.Addr) bool {
	l.mu.Lock()
	defer l.mu.Unlock()
	now := time.Now()
	c := &l.table
	if len(c.buckets) >= shareCommentAddresses && c.buckets[key] == nil {
		_, burst, refill := c.limits()
		if now.Sub(c.pruned) >= refill {
			c.pruneLocked(now, burst, refill)
		}
		if len(c.buckets) >= shareCommentAddresses {
			return false
		}
	}
	return c.allow(key, now)
}

func loadRelayPush(args []string) (*pushGateway, error) {
	host, credentials, keyFile := "push.quentistaryo.com", "", ""
	for i := 0; i < len(args); i++ {
		flag := args[i]
		if !relayValueFlags[flag] {
			continue
		}
		i++ // relayArgs has expanded --flag=value and checked for missing values.
		if i >= len(args) {
			return nil, errors.New("missing relay flag value")
		}
		switch flag {
		case "--push-host":
			host = args[i]
		case "--push-credentials":
			credentials = args[i]
		case "--push-key":
			keyFile = args[i]
		}
	}
	if credentials == "" {
		return nil, nil
	}
	host, err := parseShareHost(host)
	if err != nil {
		return nil, errors.New("--push-host takes a DNS name")
	}
	raw := os.Getenv("IMPRINT_PUSH_KEY")
	if keyFile != "" {
		data, err := os.ReadFile(keyFile)
		if err != nil {
			return nil, errors.New("cannot read --push-key file")
		}
		raw = strings.TrimSpace(string(data))
	}
	key, err := hex.DecodeString(raw)
	if err != nil || len(key) != 32 {
		return nil, errors.New("--push-key file or IMPRINT_PUSH_KEY must hold 32 bytes in hex")
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	seal, err := cipher.NewGCMWithRandomNonce(block)
	if err != nil {
		return nil, err
	}
	g := &pushGateway{host: host, seal: seal}
	g.addresses.table.burst, g.addresses.table.refill = 60, time.Second
	g.endpoints.table.burst, g.endpoints.table.refill = 10, 3*time.Second
	data, err := os.ReadFile(credentials)
	if err != nil || !g.fcm.configure(data) {
		return nil, errors.New("--push-credentials needs a Firebase service account JSON file with an RSA private key")
	}
	return g, nil
}

func (g *pushGateway) endpoint(token string) string {
	version := []byte{pushVersion}
	sealed := g.seal.Seal(version, nil, []byte(token), version)
	return "https://" + g.host + "/v1/" + base64.RawURLEncoding.EncodeToString(sealed)
}

func (g *pushGateway) open(encoded string) []byte {
	encoding := base64.RawURLEncoding.Strict()
	if len(encoded) > encoding.EncodedLen(1+g.seal.Overhead()+pushTokenLimit) || strings.ContainsAny(encoded, "\r\n") {
		return nil
	}
	data, err := encoding.DecodeString(encoded)
	if err != nil || len(data) <= 1+g.seal.Overhead() || data[0] != pushVersion {
		return nil
	}
	token, err := g.seal.Open(nil, nil, data[1:], data[:1])
	if err != nil {
		return nil
	}
	return token
}

var pushTopic = regexp.MustCompile(`^[A-Za-z0-9_-]{1,32}$`)

func (g *pushGateway) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	if g == nil || !strings.EqualFold(r.Host, g.host) || r.Method != http.MethodPost || r.URL.RawPath != "" {
		w.WriteHeader(http.StatusNotFound)
		return
	}
	ip := relayClientAddress(r)
	if !g.addresses.allow(ip) || !reserveRelayConnection(ip) {
		w.WriteHeader(http.StatusTooManyRequests)
		return
	}
	defer releaseRelayConnection(ip)
	controller := http.NewResponseController(w)
	_ = controller.SetReadDeadline(time.Now().Add(10 * time.Second))
	defer controller.SetReadDeadline(time.Time{})
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, pushBodyLimit))
	if err != nil {
		w.WriteHeader(http.StatusRequestEntityTooLarge)
		return
	}
	if r.URL.Path == "/v1/register" {
		var registration struct {
			Token string `json:"token"`
		}
		if json.Unmarshal(body, &registration) != nil || len(registration.Token) == 0 ||
			len(registration.Token) > pushTokenLimit || strings.ContainsAny(registration.Token, " \t\r\n") {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusCreated)
		_ = json.NewEncoder(w).Encode(map[string]string{"endpoint": g.endpoint(registration.Token)})
		return
	}
	token := g.open(strings.TrimPrefix(r.URL.Path, "/v1/"))
	if token == nil {
		w.WriteHeader(http.StatusNotFound)
		return
	}
	ttl, err := strconv.ParseUint(r.Header.Get("TTL"), 10, 32)
	topic := r.Header.Get("Topic")
	if err != nil || len(body) == 0 || r.Header.Get("Content-Encoding") != "aes128gcm" ||
		(topic != "" && !pushTopic.MatchString(topic)) {
		w.WriteHeader(http.StatusBadRequest)
		return
	}
	// The separate endpoint table uses 128-bit keys too. Count the opened
	// token by digest so re-registering it cannot renew the allowance.
	digest := sha256.Sum256(token)
	if !g.endpoints.allow(netip.AddrFrom16([16]byte(digest[:16]))) {
		w.WriteHeader(http.StatusTooManyRequests)
		return
	}
	android := map[string]string{
		"priority": "NORMAL",
		"ttl":      strconv.FormatUint(min(ttl, 28*86400), 10) + "s",
	}
	if r.Header.Get("Urgency") == "high" {
		android["priority"] = "HIGH"
	}
	if topic != "" {
		android["collapse_key"] = topic
	}
	if !g.fcm.send(r.Context(), token, body, android) {
		// Neither upstream bodies nor request errors may reach a log or a caller.
		w.WriteHeader(http.StatusBadGateway)
		return
	}
	w.WriteHeader(http.StatusCreated)
}

type pushFCM struct {
	email, tokenURL, sendURL string
	key                      *rsa.PrivateKey
	client                   *http.Client

	mu      sync.Mutex
	access  string
	refresh time.Time
}

func (f *pushFCM) configure(data []byte) bool {
	var account struct {
		Project string `json:"project_id"`
		Email   string `json:"client_email"`
		Key     string `json:"private_key"`
		URI     string `json:"token_uri"`
	}
	if json.Unmarshal(data, &account) != nil || account.Project == "" || account.Email == "" {
		return false
	}
	uri, err := url.Parse(account.URI)
	if err != nil || uri.Scheme != "https" || uri.Hostname() == "" || uri.User != nil {
		return false
	}
	block, _ := pem.Decode([]byte(account.Key))
	if block == nil {
		return false
	}
	key, err := x509.ParsePKCS8PrivateKey(block.Bytes)
	rsaKey, ok := key.(*rsa.PrivateKey)
	if err != nil || !ok {
		return false
	}
	f.email, f.tokenURL, f.key = account.Email, account.URI, rsaKey
	f.sendURL = "https://fcm.googleapis.com/v1/projects/" + url.PathEscape(account.Project) + "/messages:send"
	f.client = &http.Client{Timeout: 10 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error {
		return http.ErrUseLastResponse
	}}
	return true
}

// Serialize refreshes. The only cached token is the relay's own OAuth credential.
func (f *pushFCM) bearer(ctx context.Context) string {
	f.mu.Lock()
	defer f.mu.Unlock()
	now := time.Now()
	if now.Before(f.refresh) {
		return f.access
	}
	encode := base64.RawURLEncoding.EncodeToString
	claims, _ := json.Marshal(map[string]any{"iss": f.email, "scope": pushScope, "aud": f.tokenURL,
		"iat": now.Unix(), "exp": now.Add(time.Hour).Unix()})
	input := encode([]byte(`{"alg":"RS256","typ":"JWT"}`)) + "." + encode(claims)
	hash := sha256.Sum256([]byte(input))
	signature, err := rsa.SignPKCS1v15(rand.Reader, f.key, crypto.SHA256, hash[:])
	if err != nil {
		return ""
	}
	form := url.Values{"grant_type": {"urn:ietf:params:oauth:grant-type:jwt-bearer"},
		"assertion": {input + "." + encode(signature)}}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, f.tokenURL, strings.NewReader(form.Encode()))
	if err != nil {
		return ""
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	resp, err := f.client.Do(req)
	if err != nil {
		return ""
	}
	defer resp.Body.Close()
	var result struct {
		Token   string `json:"access_token"`
		Seconds int    `json:"expires_in"`
	}
	if resp.StatusCode != http.StatusOK || json.NewDecoder(io.LimitReader(resp.Body, 16<<10)).Decode(&result) != nil ||
		result.Token == "" || result.Seconds <= 0 {
		return ""
	}
	f.access = result.Token
	f.refresh = now.Add(time.Duration(result.Seconds)*time.Second - time.Minute)
	return f.access
}

func (f *pushFCM) send(ctx context.Context, token, body []byte, android map[string]string) bool {
	ctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	access := f.bearer(ctx)
	if access == "" {
		return false
	}
	data, _ := json.Marshal(map[string]any{"message": map[string]any{
		"token": string(token), "android": android,
		"data": map[string]string{"ciphertext": base64.StdEncoding.EncodeToString(body)},
	}})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, f.sendURL, bytes.NewReader(data))
	if err != nil {
		return false
	}
	req.Header.Set("Authorization", "Bearer "+access)
	req.Header.Set("Content-Type", "application/json")
	resp, err := f.client.Do(req)
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 16<<10))
	return resp.StatusCode == http.StatusOK
}
