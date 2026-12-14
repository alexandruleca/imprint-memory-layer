package main

import (
	"fmt"
	"os"
	"strings"

	"github.com/hunter/imprint/cmd"
)

var version = "dev"

func main() {
	if len(os.Args) < 2 {
		printUsage()
		os.Exit(1)
	}

	switch os.Args[1] {
	case "setup":
		// `imprint setup`              → all (try every detected host)
		// `imprint setup <target>`     → dispatch to a single handler
		// `imprint setup all`          → run every handler; each self-skips
		//                                  if its host tool isn't installed.
		// Flags:
		//   --profile <cpu|gpu|auto>   llama.cpp build: cpu, or GPU when available (persists)
		//   --non-interactive     never prompt; fail fast on ambiguity
		target := "all"
		rest := os.Args[2:]
		for i := 0; i < len(rest); i++ {
			a := rest[i]
			switch {
			case a == "--non-interactive":
				cmd.SetNonInteractive(true)
			case a == "--profile" && i+1 < len(rest):
				cmd.SetInstallProfile(rest[i+1])
				i++
			case strings.HasPrefix(a, "--profile="):
				cmd.SetInstallProfile(strings.TrimPrefix(a, "--profile="))
			default:
				target = a
			}
		}
		fmt.Fprintf(os.Stderr, "\n→ istaryo setup target: %s\n\n", target)
		if !cmd.Setup(target) {
			fmt.Fprintf(os.Stderr, "unknown setup target %q (expected: %s)\n", target, cmd.ClientTargets())
			os.Exit(1)
		}
	case "bootstrap":
		cmd.Bootstrap(os.Args[2:])
	case "wsl":
		cmd.WSL(os.Args[2:])
	case "profile":
		cmd.Profile(os.Args[2:])
	case "ingest":
		cmd.Ingest(os.Args[2:])
	case "learn":
		cmd.Learn(os.Args[2:])
	case "ingest-url":
		cmd.IngestURL(os.Args[2:])
	case "refresh":
		cmd.Refresh(os.Args[2:])
	case "refresh-urls":
		cmd.RefreshURLs(os.Args[2:])
	case "sync":
		cmd.Sync(os.Args[2:])
	case "relay":
		cmd.Relay(os.Args[2:], version)
	case "ui":
		cmd.UI(os.Args[2:])
	case "retag":
		cmd.Retag(os.Args[2:])
	case "scrub":
		cmd.Scrub(os.Args[2:])
	case "restore":
		cmd.Restore(os.Args[2:])
	case "upkeep":
		cmd.Upkeep(os.Args[2:])
	case "migrate":
		cmd.Migrate(os.Args[2:])
	case "server":
		cmd.Server(os.Args[2:])
	case "enable":
		cmd.Enable(os.Args[2:])
	case "disable":
		cmd.Disable(os.Args[2:])
	case "connect":
		cmd.Connect(os.Args[2:])
	case "disconnect":
		cmd.Disconnect(os.Args[2:])
	case "clients":
		cmd.Clients(os.Args[2:])
	case "skills":
		cmd.Skills(os.Args[2:])
	case "tasks":
		cmd.Tasks(os.Args[2:])
	case "artifacts":
		cmd.Artifacts(os.Args[2:])
	case "uninstall":
		cmd.Uninstall(os.Args[2:])
	case "status":
		cmd.Status(os.Args[2:])
	case "doctor":
		cmd.Doctor(os.Args[2:])
	case "config":
		cmd.Config(os.Args[2:])
	case "workspace":
		cmd.Workspace(os.Args[2:])
	case "purge":
		cmd.Purge(os.Args[2:])
	case "move":
		cmd.Move(os.Args[2:])
	case "device":
		cmd.Device(os.Args[2:])
	case "wipe":
		cmd.Wipe(os.Args[2:])
	case "update":
		cmd.Update(os.Args[2:], version)
	case "version", "--version":
		// The line names the command run: an older release's update reads
		// "imprint <tag>" from bin/imprint once it has installed a new one.
		fmt.Printf("%s %s\n", cmd.InvokedName(os.Args[0]), version)
	default:
		printUsage()
		os.Exit(1)
	}
}

func printUsage() {
	fmt.Fprintf(os.Stderr, `istaryo — AI memory for Claude Code
imprint is a permanent alias of this command and runs the same program.

Usage:
  istaryo wsl list [--json]  Show WSL distributions' client profiles and which are enrolled (Windows only)
  istaryo wsl setup --distribution NAME --target %[2]s
                             Connect a selected WSL profile to this Windows runtime
  istaryo wsl remove --distribution NAME --target %[2]s
                             Remove that bridge while preserving memories and other clients
  istaryo setup [target] [--profile cpu|gpu|auto] [--non-interactive]
                             Install deps, then connect AI clients (MCP server, hooks, instructions).
                             --profile picks llama.cpp's build, which runs embeddings and the local LLM
                               target (default all): %[1]s
  istaryo bootstrap [--profile cpu|gpu|auto] [--non-interactive]
                             Provision venv + selected dependencies only (no MCP registration).
                             Intended for installer scripts; end users should run 'istaryo setup'.
  istaryo profile            Show active install profile (llama.cpp build)
  istaryo profile set <cpu|gpu|auto>   Swap profile (cpu: CPU build; gpu/auto: GPU build when llama.cpp finds a GPU); reinstalls deps via uv
  istaryo ingest <path>      Index project source files (directory or single file)
  istaryo learn              Index coding-client conversations (incl. WSL profiles) + memory files
  istaryo learn --repair-worktrees [--apply]  Preview or apply worktree conversation project repairs
  istaryo ingest-url <url>   Fetch URL(s), extract content, and index (html/pdf/etc)
  istaryo refresh <dir>      Re-index only files that changed since last index
  istaryo refresh-urls       Re-check stored URLs (ETag/Last-Modified) and re-index changed
  istaryo sync serve [--relay <host>] [--workspace <n>] [--send-only | --receive-only]
                             Serve a workspace for end-to-end encrypted sync; prints a share code
  istaryo sync <code> [--workspace <n>] [--two-way | --send-only]
                             Receive from the serving machine; --two-way also sends (confirmed first)
  istaryo sync export         Export snapshot bundle (no re-embed on import)
  istaryo sync import <dir>   Import snapshot bundle from another device
  istaryo sync peers          List paired devices; enable|disable <id> resumes|pauses one,
                             forget <id> unpairs on both devices, remove <id> on this one now
  istaryo relay [--port N] [--ga4-id G-…] [--privacy-url URL] [--trusted-proxy CIDR,…] [--cloudflare CIDR,…|@FILE]
                [--public-links HOST (--public-links-tokens FILE | --public-links-open) [--public-links-block FILE]
                 [--presentation-visitors N]]
                [--peers DNS-NAME --peer-secret FILE [--peer-port N]]
                             Run the sync relay server; --ga4-id adds Google Analytics, behind a consent
                             banner, to its browser page; --privacy-url is the policy the banner links;
                             --trusted-proxy counts the clients behind those proxies by X-Forwarded-For;
                             --cloudflare counts a client at one of Cloudflare's ranges by CF-Connecting-IP;
                             --public-links serves Public links at https://<id>.HOST/ (wildcard DNS + TLS);
                             HOST is a domain of its own, such as examplelinks.net, on the Public Suffix List;
                             --public-links-tokens lets only devices with a token from FILE ("<label> <token>"
                             lines, reread when it changes) share, --public-links-open lets every device share;
                             --public-links-block takes down the link ids FILE lists, one per line;
                             --presentation-visitors lets N visitors follow one Presentation (50 by default);
                             --peers makes the instances DNS-NAME lists (such as tasks.<service>) act as one,
                             proving themselves with the secret in FILE on the peer port (8431 by default)
  istaryo ui [--port N]      Dashboard UI foreground (FastAPI + Next.js; Ctrl+C to stop)
  istaryo ui start [--port N]  Start the UI server detached in the background
  istaryo ui stop            Stop the running UI server (also the desktop app's)
  istaryo ui status          Show UI server pid + reachability
  istaryo ui open [--port N]  Ensure server is running, then open a browser window
  istaryo ui restart         Restart the running UI server with the installed code
  istaryo ui log             Print the UI log file path (for tail -f)
  istaryo retag [--project] [--all]  Re-tag existing memories (--all re-runs even already-tagged chunks)
  istaryo retag --pending    Tag now what learn and ingest left for background LLM tagging
  istaryo scrub [--workspace NAME] [--apply]
                             Count secrets stored in memories and facts (--apply redacts them and re-embeds)
  istaryo restore <dir> [--to <out>] [--all] [--overwrite] [--apply]
  istaryo restore --project NAME --to <out> [--apply]
                             Preview writing indexed files back from their snapshots (--apply writes)
  istaryo upkeep [--dry-run] Bring stored memories up to date now, as the idle queue does (ADR 0201)
  istaryo migrate --from WS1 --to WS2 --project NAME | --topic TAG | --source KEY [--copy] [--dry-run]
                             Move (or --copy) memories between workspaces (preserves vectors)
  istaryo server <cmd>       Manage the local Qdrant server
                               cmd: start | stop | status | log
  istaryo config             Show all settings and current values
  istaryo config set <k> <v> Persist a setting (e.g. model.name, qdrant.port)
  istaryo config get <key>   Show one setting
  istaryo config reset <key> Remove override, revert to default
  istaryo doctor [--json] [--probe-mcp]
                             Diagnose runtime, registration and MCP health without changing setup
  istaryo status             Show enabled/disabled state, server pid, hook count, memory stats
  istaryo disable            Disconnect managed clients and stop services (data preserved)
  istaryo enable [target]    Re-wire MCP + hooks + start server (target: %[1]s)
  istaryo clients [--json]   List the AI clients Istaryo connects to and whether each is connected
  istaryo connect [client]   Register the installed runtime with clients (MCP server, hooks, instructions);
                               installs and starts nothing (client: %[1]s)
  istaryo disconnect [client]
                             Remove Istaryo from clients, including their recorded WSL profiles; stops nothing
  istaryo skills [list|show|add|found|adopt|enable|disable|remove|fork|reset|apply]
                             Your skills and personas, written into the connected clients and synced to paired devices;
                             fork a built-in skill to change it, reset to bring the built-in back
  istaryo tasks [board|list|show|history|create|edit|append|move|tag|assign|link|block|unblock|cancel|release|delete|next|handoff|autonomy|comment|inbox|progress]
                             The workspace's Board of Tasks that agents and you track work with
  istaryo artifacts [list|show|open|export|delete] [--workspace <n>]
                             What agents made for you to look at: list them, show one's Versions,
                             open one in the dashboard, export a Version's files (folder or .zip), delete one
  istaryo uninstall [-y] [--keep-data]
                             Disconnect clients, stop Istaryo processes, remove runtime and memories (--keep-data keeps memories)
  istaryo workspace          List workspaces and show active
  istaryo workspace switch <n>  Switch to workspace (create if new)
  istaryo workspace delete <n>  Delete a workspace and its data
  istaryo workspace use [<n>]   Make this project use a workspace: approve it, write .imprint/workspace.json
  istaryo workspace roots [add|remove] <path>  Approve filesystem roots (--allow-overlap confirms sharing)
  istaryo workspace map <project> <directory>  Map shared project paths to this device's checkout
  istaryo device            Show this device and the current working directory
  istaryo purge <path>       Preview file/directory cleanup (--apply deletes; --source matches source keys)
  istaryo move <project> <target> [--source KEY]...
                             Preview moving a project, or some of its sources, to another project (--apply moves)
  istaryo wipe [--force]     Wipe active workspace (--all for everything)
  istaryo update [--version vX.Y.Z] [--dev] [-y] [--check]
                             Upgrade in place. Preserves data/ and .venv/.
  istaryo version            Print version

Examples:
  istaryo setup
  istaryo setup cursor
  istaryo setup codex
  istaryo setup copilot
  istaryo setup cline
  istaryo setup all
  istaryo learn
  istaryo ingest ~/code
  istaryo sync serve --relay sync.example.com
  istaryo sync sync.example.com/7f3a9c21-Ab3xY9Kq
`, cmd.ClientTargets(), cmd.WSLTargets())
}
