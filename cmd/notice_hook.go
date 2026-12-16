package cmd

import (
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
)

// noticeSession is the conversation in a hook's input: Codex puts it first.
var noticeSession = regexp.MustCompile(`"session_id"\s*:\s*"([A-Za-z0-9_-]{8,128})"`)

// NoticeHook does what imprint/prompt_notices.sh does after a tool call or on
// a prompt, for a client without a shell to run that in: Codex on Windows
// (ADR 0462). args are the data folder and the event. It leaves a stamp that
// this hook runs and prints, once, what the conversation's Istaryo server
// prepared. A hook must never fail a tool call, so whatever goes wrong only
// means that it prints nothing.
func NoticeHook(args []string, in io.Reader, out io.Writer) {
	if len(args) != 2 || args[1] != "PostToolUse" && args[1] != "UserPromptSubmit" {
		return
	}
	folder, event := filepath.Join(args[0], "prompt-notices"), args[1]
	start, _ := io.ReadAll(io.LimitReader(in, 2048))
	found := noticeSession.FindSubmatch(start)
	if found == nil {
		return
	}
	session := filepath.Join(folder, string(found[1]))
	if os.WriteFile(session+".hook", fmt.Appendf(nil, "%s %d", event, os.Getpid()), 0o644) != nil {
		return
	}
	notice := session + ".notice"
	if _, err := os.Stat(notice); err != nil {
		return
	}
	// Which hook told it, before the notice is gone, as the script does.
	_ = os.WriteFile(session+".notice-by", []byte(event), 0o644)
	taken := fmt.Sprintf("%s.%d.taken", notice, os.Getpid())
	if os.Rename(notice, taken) != nil {
		return
	}
	defer os.Remove(taken)
	text, err := os.ReadFile(taken)
	if err != nil {
		return
	}
	fmt.Fprintf(out, `{"hookSpecificOutput":{"hookEventName":"%s","additionalContext":%s}}`+"\n", event, text)
}
