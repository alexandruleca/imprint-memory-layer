package cmd

// Share tokens (ADR 0413). A relay serving Public links accepts a device's
// /_share connection only with a token its operator listed in the file
// --public-links-tokens names, one per person as "<label> <token>", unless
// it runs with --public-links-open. The file is read again whenever its
// modification time changes, so a person is added or removed without a
// restart, and a connection made with a token that left the file is closed
// at that reread. Only each token's SHA-256 is kept, and only labels are
// ever logged.

import (
	"crypto/sha256"
	"crypto/subtle"
	"errors"
	"fmt"
	"io"
	"log"
	"os"
	"regexp"
	"strings"
	"sync"
	"time"
	"unicode"
	"unicode/utf8"
)

const (
	// A token file larger than this is not a list of people.
	shareTokensFileLimit = 1 << 20
	shareTokenLabelLimit = 64
	shareTokenLimit      = 512
	// How often the tokens file is checked for a change between upgrades.
	shareTokensCheck = 10 * time.Second
	// A file changed more recently than this may be half written: rewriting
	// it in place empties it first. It is read at a later check.
	shareListSettle = 2 * time.Second
)

// At least 32 base64url characters: 192 bits.
var shareTokenPattern = regexp.MustCompile(`^[A-Za-z0-9_-]{32,}$`)

type shareToken struct {
	label  string
	digest [sha256.Size]byte
}

// shareAccess is the tokens file as last read. The relay keeps no token,
// only its digest, which a presented token's digest is compared with.
type shareAccess struct {
	path   string
	settle time.Duration

	mu      sync.Mutex
	read    os.FileInfo // the file as it was when last read
	tokens  []shareToken
	problem string // the last reason the file could not be read, logged once
}

// loadShareAccess reads the tokens file at the relay's start: one that
// cannot be read stops the relay rather than letting it serve no one.
func loadShareAccess(path string) (*shareAccess, error) {
	a := &shareAccess{path: path, settle: shareListSettle}
	info, data, err := readShareTokens(path)
	if err != nil {
		return nil, err
	}
	tokens, problems := parseShareTokens(data)
	for _, problem := range problems {
		log.Printf("share tokens: %s: %s (skipped)", path, problem)
	}
	a.read, a.tokens = info, tokens
	return a, nil
}

func readShareTokens(path string) (os.FileInfo, []byte, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, nil, err
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil {
		return nil, nil, err
	}
	if !info.Mode().IsRegular() {
		return nil, nil, fmt.Errorf("%s is not a file", path)
	}
	data, err := io.ReadAll(io.LimitReader(f, shareTokensFileLimit+1))
	if err != nil {
		return nil, nil, err
	}
	if len(data) > shareTokensFileLimit {
		return nil, nil, fmt.Errorf("%s is larger than %d bytes", path, shareTokensFileLimit)
	}
	return info, data, nil
}

// parseShareTokens reads "<label> <token>" lines; blank lines and lines
// starting with # are skipped. A line that is not one is skipped too, with
// a problem naming only its line number: its fields may hold a token.
func parseShareTokens(data []byte) ([]shareToken, []string) {
	var tokens []shareToken
	var problems []string
	seen := make(map[[sha256.Size]byte]string)
	for i, line := range strings.Split(string(data), "\n") {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		n := i + 1
		fields := strings.Fields(line)
		if len(fields) != 2 {
			problems = append(problems, fmt.Sprintf("line %d is not \"<label> <token>\"", n))
			continue
		}
		label, token := fields[0], fields[1]
		if !shareTokenLabel(label) {
			problems = append(problems, fmt.Sprintf(
				"line %d: a label is at most %d printable characters and does not look like a token", n, shareTokenLabelLimit))
			continue
		}
		if len(token) > shareTokenLimit || !shareTokenPattern.MatchString(token) {
			problems = append(problems, fmt.Sprintf(
				"line %d (%s): a token is 32 to %d base64url characters", n, label, shareTokenLimit))
			continue
		}
		digest := sha256.Sum256([]byte(token))
		if first, held := seen[digest]; held {
			problems = append(problems, fmt.Sprintf("line %d (%s): the same token as %s", n, label, first))
			continue
		}
		seen[digest] = label
		tokens = append(tokens, shareToken{label: label, digest: digest})
	}
	return tokens, problems
}

// shareTokenLabel: printable, short, and not shaped like a token, so a line
// written as "<token> <label>" never puts its token in the relay's log.
func shareTokenLabel(label string) bool {
	if !utf8.ValidString(label) || utf8.RuneCountInString(label) > shareTokenLabelLimit {
		return false
	}
	for _, r := range label {
		if !unicode.IsPrint(r) {
			return false
		}
	}
	return !shareTokenPattern.MatchString(label)
}

// refresh reads the file again when it changed since it was last read and
// reports whether it did. A file that cannot be read now keeps the tokens
// last read: an operator's editor rewriting it must not end every device's
// connection; the reason is logged once. Nor is a file read in the moments
// after it changed, when it may be half written: a later check reads it.
func (a *shareAccess) refresh() bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	info, err := os.Stat(a.path)
	if err == nil && a.read != nil && os.SameFile(info, a.read) &&
		info.ModTime().Equal(a.read.ModTime()) && info.Size() == a.read.Size() {
		return false
	}
	if err == nil && settling(info.ModTime(), a.settle) {
		return false
	}
	var data []byte
	if err == nil {
		info, data, err = readShareTokens(a.path)
	}
	if err != nil {
		if problem := err.Error(); problem != a.problem {
			a.problem = problem
			log.Printf("share tokens: keeping the %d token(s) last read: %v", len(a.tokens), err)
		}
		return false
	}
	a.problem = ""
	tokens, problems := parseShareTokens(data)
	for _, problem := range problems {
		log.Printf("share tokens: %s: %s (skipped)", a.path, problem)
	}
	a.read, a.tokens = info, tokens
	log.Printf("share tokens: read %s again: %s", a.path, shareTokenLabels(tokens))
	return true
}

// settling says whether a file changed at modified may still be being
// written. A modification time far ahead of the clock never settles by
// waiting, so it is read at once.
func settling(modified time.Time, settle time.Duration) bool {
	age := time.Since(modified)
	return age < settle && age > -settle
}

func shareTokenLabels(tokens []shareToken) string {
	if len(tokens) == 0 {
		return "no tokens"
	}
	labels := make([]string, len(tokens))
	for i, t := range tokens {
		labels[i] = t.label
	}
	return fmt.Sprintf("%d token(s), for %s", len(tokens), strings.Join(labels, ", "))
}

// admit finds the listed token an Authorization header presents. Every
// listed digest is compared, in constant time, whichever matches.
func (a *shareAccess) admit(header string) (shareToken, error) {
	scheme, token, _ := strings.Cut(header, " ")
	token = strings.TrimLeft(token, " ")
	if !strings.EqualFold(scheme, "Bearer") || token == "" {
		return shareToken{}, errShareTokenMissing
	}
	digest := sha256.Sum256([]byte(token))
	a.mu.Lock()
	defer a.mu.Unlock()
	found, match := shareToken{}, 0
	for _, t := range a.tokens {
		if subtle.ConstantTimeCompare(digest[:], t.digest[:]) == 1 {
			found, match = t, 1
		}
	}
	if match == 0 {
		return shareToken{}, errShareTokenRefused
	}
	return found, nil
}

// holds says whether a token is still listed.
func (a *shareAccess) holds(digest [sha256.Size]byte) bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	held := 0
	for _, t := range a.tokens {
		held |= subtle.ConstantTimeCompare(digest[:], t.digest[:])
	}
	return held == 1
}

var (
	errShareTokenMissing = errors.New("missing")
	errShareTokenRefused = errors.New("refused")
)

// checkPublicLinksAccess is the rule the relay starts by: a relay serving
// Public links says who may share through it, a tokens file or everyone,
// and the access flags mean nothing without --public-links.
func checkPublicLinksAccess(publicLinks, tokens string, open bool) error {
	switch {
	case publicLinks == "" && (tokens != "" || open):
		return errors.New("--public-links-tokens and --public-links-open apply only with --public-links <share host>")
	case tokens != "" && open:
		return errors.New("--public-links-tokens and --public-links-open exclude each other: " +
			"a tokens file lets only the people it lists share, --public-links-open lets every device share")
	case publicLinks != "" && tokens == "" && !open:
		return errors.New("--public-links needs to know who may share through this relay: " +
			"--public-links-tokens <file> lists a token per person (docs/docker.md#public-links-on-your-relay), " +
			"or --public-links-open lets every device that syncs through it share")
	}
	return nil
}
