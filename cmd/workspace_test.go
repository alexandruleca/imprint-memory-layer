package cmd

import (
	"bytes"
	"strings"
	"testing"
)

func TestSwitchTargetCreatesOnlyWhenAskedTo(t *testing.T) {
	known := []string{"default", "work"}
	for _, args := range [][]string{{"work"}, {"switch", "work"}} {
		if name, err := switchTarget(args, known); err != nil || name != "work" {
			t.Errorf("%q = %q %v, want work", args, name, err)
		}
	}
	if name, err := switchTarget([]string{"switch", "research"}, known); err != nil || name != "research" {
		t.Errorf("switch to a new workspace = %q %v, want research", name, err)
	}
	for _, args := range [][]string{{"maps"}, {"resolve", "/p"}, {"help"}, {"--help"}} {
		_, err := switchTarget(args, known)
		if err == nil {
			t.Errorf("%q was taken as a workspace", args)
			continue
		}
		for _, want := range []string{args[0], "nothing changed", "list, use, switch, delete", "istaryo workspace switch <name>"} {
			if !strings.Contains(err.Error(), want) {
				t.Errorf("%q: error lacks %q: %v", args, want, err)
			}
		}
	}
	for _, args := range [][]string{{"switch"}, {"switch", "work", "now"}, {"work", "now"}} {
		if _, err := switchTarget(args, known); err == nil || !strings.Contains(err.Error(), "usage: istaryo workspace switch <name>") {
			t.Errorf("%q = %v, want the usage", args, err)
		}
	}
}

func TestWorkspaceUseNeedsANameOrATerminal(t *testing.T) {
	if _, _, err := parseWorkspaceUse(nil, false); err == nil || !strings.Contains(err.Error(), "usage: istaryo workspace use") {
		t.Fatalf("no name without a terminal = %v, want the usage", err)
	}
	if name, overlap, err := parseWorkspaceUse(nil, true); err != nil || name != "" || overlap {
		t.Fatalf("no name on a terminal = %q %v %v, want the picker", name, overlap, err)
	}
	name, overlap, err := parseWorkspaceUse([]string{"--allow-overlap", "client-x"}, false)
	if err != nil || name != "client-x" || !overlap {
		t.Fatalf("named = %q %v %v", name, overlap, err)
	}
	for _, args := range [][]string{{"Bad Name"}, {"a", "b"}, {"--force", "a"}} {
		if _, _, err := parseWorkspaceUse(args, true); err == nil {
			t.Errorf("%q was accepted", args)
		}
	}
}

func TestPickWorkspaceOffersKnownProposedAndNew(t *testing.T) {
	here := directoryWorkspace{Workspace: "default", Why: "the active workspace; nothing assigns this directory",
		Proposal: "client-x", File: "/p/.imprint/workspace.json"}
	known := []string{"default", "work"}
	pick := func(input string) (string, string, error) {
		var out bytes.Buffer
		name, err := pickWorkspace(known, here, "/p", strings.NewReader(input), &out)
		return name, out.String(), err
	}

	name, shown, err := pick("2\n")
	if err != nil || name != "work" {
		t.Fatalf("2 = %q %v", name, err)
	}
	for _, line := range []string{"Which workspace should /p use?", "1) default (now: the active workspace",
		"3) client-x (asked for by /p/.imprint/workspace.json; new)", "n) a new workspace"} {
		if !strings.Contains(shown, line) {
			t.Errorf("menu lacks %q:\n%s", line, shown)
		}
	}
	if name, _, _ := pick("3\n"); name != "client-x" {
		t.Errorf("the proposal = %q", name)
	}
	// A wrong choice or invalid name asks again; a new name is validated.
	name, shown, err = pick("9\nn\nBad Name\nresearch\n")
	if err != nil || name != "research" {
		t.Fatalf("new = %q %v", name, err)
	}
	if !strings.Contains(shown, "Enter a number from the list, or n.") || !strings.Contains(shown, "lowercase") {
		t.Errorf("no correction shown:\n%s", shown)
	}
	if _, _, err := pick(""); err == nil {
		t.Error("end of input chose a workspace")
	}
}
