package cmd

// Takedowns (ADR 0414). With --public-links-block <file>, the link ids the
// file lists, one per line, are taken down: a visitor's /bundle answers 410
// marked as a takedown, and no device is asked for the link. The relay
// still remembers which device announced it, so removing the id brings the
// link back at once, for as long as it has left.

import (
	"fmt"
	"log"
	"net/http"
	"strings"
	"sync"
)

const (
	// The header that tells the viewer a 410 is the operator's takedown, not
	// the sharer's revocation or the link's expiry.
	shareEndedHeader = "Imprint-Share-Ended"
	shareTakenDown   = "taken-down"
)

// shareBlocks is the block list as last read.
type shareBlocks struct {
	mu   sync.Mutex
	list shareList
	ids  map[string]struct{}
}

func loadShareBlocks(path string) (*shareBlocks, error) {
	b := &shareBlocks{list: shareList{path: path, settle: shareListSettle}}
	data, err := b.list.load()
	if err != nil {
		return nil, err
	}
	ids, problems := parseShareBlocks(data)
	for _, problem := range problems {
		log.Printf("share block list: %s: %s (skipped)", path, problem)
	}
	b.ids = ids
	return b, nil
}

// parseShareBlocks reads one link id per line, optionally followed by a
// "# note"; blank lines and lines starting with # are skipped. An id may be
// written as its page's label, <id>-p, as a report may quote either name.
// Anything else is skipped with a problem naming its line, never read as
// blocking more than the ids it lists.
func parseShareBlocks(data []byte) (map[string]struct{}, []string) {
	ids := make(map[string]struct{})
	var problems []string
	for i, line := range strings.Split(string(data), "\n") {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		fields := strings.Fields(line)
		id := strings.TrimSuffix(strings.ToLower(fields[0]), "-p")
		if !shareIDPattern.MatchString(id) || len(fields) > 1 && !strings.HasPrefix(fields[1], "#") {
			problems = append(problems, fmt.Sprintf(
				"line %d is not a link id: the first label of a link's address, 24 letters a-z and digits 2-7", i+1))
			continue
		}
		ids[id] = struct{}{}
	}
	return ids, problems
}

// refresh reads the list again when it changed and reports whether it did.
func (b *shareBlocks) refresh() bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	data, changed, problem := b.list.changed()
	if problem != "" {
		log.Printf("share block list: keeping the %d link(s) last read: %s", len(b.ids), problem)
	}
	if !changed {
		return false
	}
	ids, problems := parseShareBlocks(data)
	for _, problem := range problems {
		log.Printf("share block list: %s: %s (skipped)", b.list.path, problem)
	}
	b.ids = ids
	log.Printf("share block list: read %s again: %d link(s) taken down", b.list.path, len(ids))
	return true
}

func (b *shareBlocks) has(id string) bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	_, held := b.ids[id]
	return held
}

func (b *shareBlocks) count() int {
	b.mu.Lock()
	defer b.mu.Unlock()
	return len(b.ids)
}

// takenDown says whether the operator took the link down, reading the list
// again first if it changed, so a takedown applies at the next visit.
func (s *shareRelay) takenDown(id string) bool {
	if s.blocks == nil {
		return false
	}
	s.refreshBlocks()
	return s.blocks.has(id)
}

// refreshBlocks reads the block list again if it changed, and cuts the
// requests running for links it now lists.
func (s *shareRelay) refreshBlocks() {
	if s.blocks == nil || !s.blocks.refresh() {
		return
	}
	s.mu.Lock()
	var cut []*shareRequest
	for req := range s.requests {
		if s.blocks.has(req.link) {
			cut = append(cut, req)
		}
	}
	s.mu.Unlock()
	for _, req := range cut {
		log.Printf("share block list: cutting a visitor of %s, taken down", req.link)
		s.cut(req)
	}
	s.takeDownChannels()
}

// refuseTakenDown answers a taken-down link's visitor: 410, marked so the
// viewer says who ended it.
func refuseTakenDown(w http.ResponseWriter) {
	w.Header().Set(shareEndedHeader, shareTakenDown)
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	w.WriteHeader(http.StatusGone)
	_, _ = fmt.Fprintln(w, "This link was taken down by the relay's operator")
}
