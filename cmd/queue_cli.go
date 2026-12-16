package cmd

import (
	"fmt"
	"os"
	"slices"
	"strconv"
	"strings"
)

// These commands can hand their arguments to a different process. Check them
// before looking for a runtime, pinning a workspace or touching the queue.
type queueSyntax struct {
	usage    string
	switches []string
	values   []string
	paths    int // maximum positional arguments, -1 for any number of URLs
}

var queuedCommands = map[string]queueSyntax{
	"learn":        {"Usage: istaryo learn [--desktop] [--watch] [--interval N] [--path DIR]...\n       istaryo learn --repair-worktrees [--apply]", []string{"--desktop", "--watch", "--repair-worktrees", "--apply"}, []string{"--path", "--interval"}, 0},
	"ingest":       {"Usage: istaryo ingest <path> [--force] [--batch-size N]", []string{"--force"}, []string{"--batch-size"}, 1},
	"refresh":      {"Usage: istaryo refresh <directory> [--force] [--batch-size N]", []string{"--force"}, []string{"--batch-size"}, 1},
	"ingest-url":   {"Usage: istaryo ingest-url [URL...] [--from-file FILE] [--project NAME] [--force] [--follow | --no-follow] [--follow-depth N]", []string{"--force", "--follow", "--no-follow"}, []string{"--from-file", "--project", "--follow-depth"}, -1},
	"refresh-urls": {"Usage: istaryo refresh-urls [--project NAME]", nil, []string{"--project"}, 0},
	"retag":        {"Usage: istaryo retag [--project NAME] [--workspace NAME] [--batch-size N] [--dry-run] [--all | --pending]", []string{"--dry-run", "--all", "--pending"}, []string{"--project", "--workspace", "--batch-size"}, 0},
	"scrub":        {"Usage: istaryo scrub [--workspace NAME] [--apply]", []string{"--apply"}, []string{"--workspace"}, 0},
	"upkeep":       {upkeepUsage, []string{"--dry-run"}, nil, 0},
}

func (s queueSyntax) parse(args []string) ([]string, error) {
	var out []string
	positional := 0
	for i := 0; i < len(args); i++ {
		arg := args[i]
		flag, value, inline := strings.Cut(arg, "=")
		switch {
		case slices.Contains(s.switches, arg):
			out = append(out, arg)
		case slices.Contains(s.values, flag):
			if !inline {
				i++
				if i >= len(args) {
					return nil, fmt.Errorf("%s requires a value", flag)
				}
				value = args[i]
			}
			if value == "" || strings.HasPrefix(value, "--") {
				return nil, fmt.Errorf("%s requires a value, got %q", flag, value)
			}
			if flag == "--interval" || flag == "--batch-size" || flag == "--follow-depth" {
				n, err := strconv.Atoi(value)
				if err != nil || (flag == "--batch-size" && n < 1) {
					return nil, fmt.Errorf("invalid %s: %q", flag, value)
				}
			}
			out = append(out, flag, value)
		case strings.HasPrefix(arg, "-"):
			return nil, fmt.Errorf("unknown option %q", arg)
		default:
			positional++
			if s.paths >= 0 && positional > s.paths {
				return nil, fmt.Errorf("unexpected argument %q", arg)
			}
			out = append(out, arg)
		}
	}
	return out, nil
}

func queueOptions(command string, args []string) ([]string, bool) {
	syntax := queuedCommands[command]
	if slices.Contains(args, "--help") || slices.Contains(args, "-h") {
		fmt.Println(strings.TrimSpace(syntax.usage))
		return nil, false
	}
	checked, err := syntax.parse(args)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		fmt.Fprintln(os.Stderr, syntax.usage)
		os.Exit(2)
	}
	return checked, true
}
