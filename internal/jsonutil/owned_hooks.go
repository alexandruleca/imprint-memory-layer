package jsonutil

import (
	"os"
	"strings"
)

// IsImprintCommand reports whether a hook command is one Imprint wrote, in
// today's forms (hook_entry.py, the WSL launcher, prompt_notices.sh) or a
// historical one.
func IsImprintCommand(command string) bool {
	for _, marker := range []string{"imprint/hook_entry.py", `imprint\hook_entry.py`, "imprint-wsl' hook ", "prompt_notices.sh", "imprint-prompt", "imprint.cli_", "Imprint MCP available", "Imprint MCP gate:", "COMPACTION IMMINENT", "Imprint MCP: compaction"} {
		if strings.Contains(command, marker) {
			return true
		}
	}
	return false
}

// IsImprintHook reports whether a hook handler is Imprint's: one of its
// commands, or a call of its own server (Codex on Windows, ADR 0464).
func IsImprintHook(handler map[string]any) bool {
	command, _ := handler["command"].(string)
	input, _ := handler["input"].(map[string]any)
	return IsImprintCommand(command) ||
		handler["type"] == "mcp_tool" && handler["server"] == "imprint" && input["action"] == "hook"
}

// SetOwnedHookWithMatcher retains unrelated handlers even on the same matcher.
func SetOwnedHookWithMatcher(path, event, matcher, command string, timeout int, asynchronous bool) error {
	hook := map[string]any{"type": "command", "command": command}
	if asynchronous {
		hook["async"] = true
	}
	return SetOwnedHook(path, event, matcher, hook, timeout)
}

// SetOwnedHook puts Imprint's handler for one event and matcher in place of
// the one it wrote before.
func SetOwnedHook(path, event, matcher string, hook map[string]any, timeout int) error {
	data, err := ReadJSON(path)
	if err != nil {
		if !os.IsNotExist(err) {
			return err
		}
		data = map[string]any{}
	}
	hooks, ok := data["hooks"].(map[string]any)
	if !ok {
		hooks = map[string]any{}
		data["hooks"] = hooks
	}
	groups, _ := hooks[event].([]any)
	if timeout > 0 {
		hook["timeout"] = timeout
	}
	command, _ := hook["command"].(string)
	inserted := false
	for _, value := range groups {
		group, ok := value.(map[string]any)
		if !ok || group["matcher"] != matcher && !(matcher == "" && group["matcher"] == nil) {
			continue
		}
		previous, _ := group["hooks"].([]any)
		keep := make([]any, 0, len(previous)+1)
		for _, value := range previous {
			current, ok := value.(map[string]any)
			cmd, _ := current["command"].(string)
			if !ok || !IsImprintHook(current) && (cmd == "" || cmd != command) {
				keep = append(keep, value)
			}
		}
		if !inserted {
			keep = append(keep, hook)
			inserted = true
		}
		group["hooks"] = keep
	}
	if !inserted {
		group := map[string]any{"hooks": []any{hook}}
		if matcher != "" {
			group["matcher"] = matcher
		}
		groups = append(groups, group)
	}
	hooks[event] = groups
	return WriteJSON(path, data)
}

// SetOwnedCursorHook replaces Imprint's entry for one event and matcher,
// keeping other handlers and Imprint's entries for other matchers. A timeout
// above zero is the seconds Cursor gives the hook before it stops it.
func SetOwnedCursorHook(path, event, matcher, command string, timeout int) error {
	data, err := ReadJSON(path)
	if err != nil {
		if !os.IsNotExist(err) {
			return err
		}
		data = map[string]any{}
	}
	hooks, ok := data["hooks"].(map[string]any)
	if !ok {
		hooks = map[string]any{}
		data["hooks"] = hooks
	}
	entries, _ := hooks[event].([]any)
	keep := make([]any, 0, len(entries)+1)
	for _, value := range entries {
		entry, ok := value.(map[string]any)
		cmd, _ := entry["command"].(string)
		existing, _ := entry["matcher"].(string)
		if !ok || cmd != command && (!IsImprintCommand(cmd) || existing != matcher) {
			keep = append(keep, value)
		}
	}
	entry := map[string]any{"command": command}
	if matcher != "" {
		entry["matcher"] = matcher
	}
	if timeout > 0 {
		entry["timeout"] = timeout
	}
	hooks[event] = append(keep, entry)
	if _, ok := data["version"]; !ok {
		data["version"] = 1
	}
	return WriteJSON(path, data)
}

// RemoveOwnedCursorHooks drops Imprint's entries for one event, keeping other
// handlers and Imprint's own current command; it reports how many it removed.
func RemoveOwnedCursorHooks(path, event, current string) (int, error) {
	data, err := ReadJSON(path)
	if err != nil {
		if os.IsNotExist(err) {
			return 0, nil
		}
		return 0, err
	}
	hooks, ok := data["hooks"].(map[string]any)
	if !ok {
		return 0, nil
	}
	entries, _ := hooks[event].([]any)
	keep := make([]any, 0, len(entries))
	for _, value := range entries {
		entry, ok := value.(map[string]any)
		cmd, _ := entry["command"].(string)
		if !ok || !IsImprintCommand(cmd) || cmd == current {
			keep = append(keep, value)
		}
	}
	removed := len(entries) - len(keep)
	if removed == 0 {
		return 0, nil
	}
	if len(keep) == 0 {
		delete(hooks, event)
	} else {
		hooks[event] = keep
	}
	return removed, WriteJSON(path, data)
}
