package cmd

import (
	"strings"
	"testing"
)

func TestParseRCAcceptsListOnOffAndStart(t *testing.T) {
	ok := [][]string{
		nil,
		{},
		{"-h"},
		{"--help"},
		{"on"},
		{"on", "f2ac"},
		{"off"},
		{"off", "abc"},
		{"start", "cursor"},
		{"start", "grok", "/work/app"},
		{"start", "opencode", "."},
	}
	for _, args := range ok {
		if err := parseRC(args); err != nil {
			t.Errorf("parseRC(%q) = %v, want nil", args, err)
		}
	}
}

func TestParseRCRefusesUnknownAndExtraArguments(t *testing.T) {
	bad := [][]string{
		{"pair"},
		{"on", "a", "b"},
		{"off", "a", "b"},
		{"start"},
		{"start", "cursor", "/tmp", "extra"},
		{"list"},
		{"--help", "now"},
	}
	for _, args := range bad {
		err := parseRC(args)
		if err == nil {
			t.Errorf("parseRC(%q) = nil, want a usage error", args)
			continue
		}
		if !strings.Contains(err.Error(), "istaryo rc") {
			t.Errorf("parseRC(%q) error %q does not name the command", args, err)
		}
	}
}
