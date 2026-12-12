package cmd

// The operator's lists for Public links: the share tokens (ADR 0413) and the
// links taken down (ADR 0414). Each is a file the relay reads again whenever
// it changes, so the operator edits it without a restart.

import (
	"fmt"
	"io"
	"os"
	"time"
)

const (
	// A list larger than this is not one an operator keeps by hand.
	shareListLimit = 1 << 20
	// How often the lists are checked for a change between the requests
	// that check them.
	shareListsCheck = 10 * time.Second
	// A file changed more recently than this may be half written: rewriting
	// it in place empties it first. It is read at a later check.
	shareListSettle = 2 * time.Second
)

// shareList is one of the operator's files as last read. Its owner holds
// its own lock around it.
type shareList struct {
	path    string
	settle  time.Duration // how long a change must stand before it is read
	read    os.FileInfo   // the file as it was when last read
	problem string        // the last reason it could not be read, logged once
}

// load reads the file at the relay's start: one that cannot be read stops
// the relay rather than letting it start without the operator's list.
func (l *shareList) load() ([]byte, error) {
	info, data, err := readShareList(l.path)
	if err != nil {
		return nil, err
	}
	l.read = info
	return data, nil
}

// changed reads the file again when it changed since it was last read: its
// contents and true. A file that cannot be read now keeps what was last
// read, since an editor rewriting it must not drop the list; why is
// returned once, for the owner to log, and not again until it changes. Nor
// is a file read in the moments after it changed, when it may be half
// written: a later check reads it.
func (l *shareList) changed() (data []byte, changed bool, problem string) {
	info, err := os.Stat(l.path)
	if err == nil && l.read != nil && os.SameFile(info, l.read) &&
		info.ModTime().Equal(l.read.ModTime()) && info.Size() == l.read.Size() {
		return nil, false, ""
	}
	if err == nil && settling(info.ModTime(), l.settle) {
		return nil, false, ""
	}
	if err == nil {
		info, data, err = readShareList(l.path)
	}
	if err != nil {
		if err.Error() == l.problem {
			return nil, false, ""
		}
		l.problem = err.Error()
		return nil, false, l.problem
	}
	l.read, l.problem = info, ""
	return data, true, ""
}

// settling says whether a file changed at modified may still be being
// written. A modification time far ahead of the clock never settles by
// waiting, so it is read at once.
func settling(modified time.Time, settle time.Duration) bool {
	age := time.Since(modified)
	return age < settle && age > -settle
}

func readShareList(path string) (os.FileInfo, []byte, error) {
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
	data, err := io.ReadAll(io.LimitReader(f, shareListLimit+1))
	if err != nil {
		return nil, nil, err
	}
	if len(data) > shareListLimit {
		return nil, nil, fmt.Errorf("%s is larger than %d bytes", path, shareListLimit)
	}
	return info, data, nil
}

// watchLists checks the operator's lists every interval until done closes,
// so a token removed or a link taken down while nobody connects or visits
// still takes effect.
func (s *shareRelay) watchLists(every time.Duration, done <-chan struct{}) {
	if s.access == nil && s.blocks == nil {
		return
	}
	tick := time.NewTicker(every)
	defer tick.Stop()
	for {
		select {
		case <-done:
			return
		case <-tick.C:
			s.refreshTokens()
			s.refreshBlocks()
		}
	}
}
