package cmd

import (
	"fmt"
	"html"
	"net/http"
	"regexp"
	"strings"
	"unicode/utf8"
)

const visitorPrefix = "/api/public-links/v2/"

var (
	visitorLabel = regexp.MustCompile(`^v-([a-z2-7]{24})-[a-z2-7]{26}$`)
	publicTLD    = regexp.MustCompile(`^[a-z]{2,63}$`)
)

// publicAuthority uses DNS syntax only. A name cannot establish where DNS
// resolves it. The relay never fetches a viewer or dials a visitor locator.
func publicAuthority(input string, max int) (string, error) {
	host, err := parseShareHost(input)
	name, _, _ := strings.Cut(host, ":")
	labels := strings.Split(name, ".")
	tld := labels[len(labels)-1]
	if err != nil || len(labels) < 2 || len(name) > max || !publicTLD.MatchString(tld) || strings.HasSuffix(name, ".home.arpa") {
		return "", fmt.Errorf("expected a public DNS name with optional port")
	}
	for _, label := range labels {
		if strings.HasPrefix(label, "xn--") {
			return "", fmt.Errorf("expected ASCII DNS labels")
		}
	}
	switch tld {
	case "localhost", "local", "internal", "home", "lan", "corp", "private", "invalid", "onion", "alt":
		return "", fmt.Errorf("expected a public DNS name")
	}
	return strings.TrimSuffix(host, ":443"), nil
}

func (s *shareRelay) configureViewer(origin string, hosts []string, embedded bool) error {
	s.embedded = embedded
	if origin == "" {
		if len(hosts) > 0 {
			return fmt.Errorf("--public-links-viewer-host requires --public-links-api-origin")
		}
		s.embedded = true // compatibility for existing deployments
		return nil
	}
	authority, ok := strings.CutPrefix(strings.TrimSuffix(strings.ToLower(origin), "/"), "https://")
	host, err := publicAuthority(authority, 226)
	if !ok || err != nil {
		return fmt.Errorf("--public-links-api-origin takes a public HTTPS origin")
	}
	s.apiHost = host
	if len(hosts) == 0 {
		hosts = []string{"quentistaryo.com"}
	}
	for _, candidate := range hosts {
		suffix, err := publicAuthority(candidate, 197)
		if err != nil {
			return fmt.Errorf("--public-links-viewer-host: %w", err)
		}
		s.viewerHosts = append(s.viewerHosts, suffix)
	}
	return nil
}

// An origin is mandatory even for native v2 consumers. This is a browser
// isolation check, never proof that the visitor holds a link key.
func (s *shareRelay) authorizedViewer(r *http.Request, id string) string {
	if len(r.Header.Values("Origin")) != 1 {
		return ""
	}
	host, ok := strings.CutPrefix(r.Header.Get("Origin"), "https://")
	label, suffix, _ := strings.Cut(host, ".")
	match := visitorLabel.FindStringSubmatch(label)
	if !ok || match == nil || match[1] != id {
		return ""
	}
	for _, allowed := range s.viewerHosts {
		if suffix == allowed {
			return host
		}
	}
	return ""
}

func visitorHeaders(w http.ResponseWriter, viewer string) {
	h := w.Header()
	h.Set("Vary", "Origin")
	h.Set("Cache-Control", "no-store, no-transform")
	h.Set("X-Content-Type-Options", "nosniff")
	h.Set("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
	h.Set("Referrer-Policy", "no-referrer")
	if viewer != "" {
		h.Set("Cross-Origin-Resource-Policy", "cross-origin")
		h.Set("Access-Control-Allow-Origin", "https://"+viewer)
		h.Set("Access-Control-Expose-Headers", "Date, "+shareEndedHeader)
	}
}

func (s *shareRelay) visitorAPI(w http.ResponseWriter, r *http.Request) {
	id, action, _ := strings.Cut(strings.TrimPrefix(r.URL.Path, visitorPrefix), "/")
	method := map[string]string{"bundle": "GET", "comment": "POST", "present": "GET"}[action]
	if s.apiHost == "" || strings.TrimSuffix(strings.ToLower(r.Host), ":443") != s.apiHost ||
		!shareIDPattern.MatchString(id) || method == "" || r.URL.RawPath != "" || r.URL.RawQuery != "" || r.URL.ForceQuery {
		visitorHeaders(w, "")
		shareRefuse(w, http.StatusNotFound)
		return
	}
	viewer := s.authorizedViewer(r, id)
	if viewer == "" {
		visitorHeaders(w, "")
		shareRefuse(w, http.StatusForbidden)
		return
	}
	if relayDraining.Load() {
		visitorHeaders(w, viewer)
		w.Header().Set("Retry-After", "1")
		shareRefuse(w, http.StatusServiceUnavailable)
		return
	}
	if r.Method == http.MethodOptions && action != "present" {
		visitorHeaders(w, viewer)
		h := w.Header()
		h.Set("Vary", "Origin, Access-Control-Request-Method, Access-Control-Request-Headers")
		headers := strings.Join(r.Header.Values("Access-Control-Request-Headers"), ",")
		if strings.Join(r.Header.Values("Access-Control-Request-Method"), ",") != method ||
			(headers != "" && (method != "POST" || !strings.EqualFold(headers, "content-type"))) {
			shareRefuse(w, http.StatusForbidden)
			return
		}
		h.Set("Access-Control-Allow-Methods", method)
		if method == "POST" {
			h.Set("Access-Control-Allow-Headers", "Content-Type")
		}
		w.WriteHeader(http.StatusNoContent)
		return
	}
	if r.Method != method {
		visitorHeaders(w, viewer)
		shareRefuse(w, http.StatusMethodNotAllowed)
		return
	}
	if method == "POST" && !strings.EqualFold(strings.Join(r.Header.Values("Content-Type"), ","), "application/octet-stream") {
		visitorHeaders(w, viewer)
		shareRefuse(w, http.StatusUnsupportedMediaType)
		return
	}
	if method == "GET" && r.ContentLength != 0 {
		visitorHeaders(w, viewer)
		shareRefuse(w, http.StatusBadRequest)
		return
	}
	name := shareName{id: id, action: action, viewer: viewer}
	if s.cluster != nil && s.routeElsewhere(w, r, s.cluster, name) {
		return
	}
	s.serveVisitor(w, r, name)
}

// The same dispatch is used when a cluster peer disappears. Set CORS
// headers only where the response is written, never twice through a proxy.
func (s *shareRelay) serveVisitor(w http.ResponseWriter, r *http.Request, name shareName) {
	if name.viewer == "" {
		s.serveName(w, r, name, true)
		return
	}
	visitorHeaders(w, name.viewer)
	switch name.action {
	case "bundle":
		s.serveBundle(w, r, name.id, true)
	case "comment":
		s.serveComment(w, r, name.id, true)
	case "present":
		s.servePresent(w, r, name.id, name.viewer)
	default:
		shareRefuse(w, http.StatusNotFound)
	}
}

// Embedded links can also carry a public preview. Leave old addresses
// byte-for-byte unchanged. Never interpret preview text as template syntax.
func embeddedPreview(r *http.Request) []byte {
	values := r.URL.Query()
	title, description := values.Get("title"), values.Get("description")
	if len(values) != 2 || len(values["title"]) != 1 || len(values["description"]) != 1 ||
		title == "" || description == "" || utf8.RuneCountInString(title) > 100 || utf8.RuneCountInString(description) > 200 ||
		strings.ContainsAny(title+description, "\r\n\x00") {
		return shareViewerPage
	}
	return []byte(strings.NewReplacer("Shared with Istaryo", html.EscapeString(title),
		"Open a shared Artifact in your browser with Istaryo.", html.EscapeString(description)).Replace(string(shareViewerPage)))
}
