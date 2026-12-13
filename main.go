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
		fmt.Fprintf(os.Stderr, "\n→ imprint setup target: %s\n\n", target)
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
		fmt.Printf("imprint %s\n", version)
	default:
		printUsage()
		os.Exit(1)
	}
}

func printUsage() {
	fmt.Fprintf(os.Stderr, `imprint — AI memory for Claude Code

Usage:
  imprint wsl list [--json]  Show WSL distributions' client profiles and which are enrolled (Windows only)
  imprint wsl setup --distribution NAME --target %[2]s
                             Connect a selected WSL profile to this Windows runtime
  imprint wsl remove --distribution NAME --target %[2]s
                             Remove that bridge while preserving memories and other clients
  imprint setup [target] [--profile cpu|gpu|auto] [--non-interactive]
                             Install deps, then connect AI clients (MCP server, hooks, instructions).
                             --profile picks llama.cpp's build, which runs embeddings and the local LLM
                               target (default all): %[1]s
  imprint bootstrap [--profile cpu|gpu|auto] [--non-interactive]
                             Provision venv + selected dependencies only (no MCP registration).
                             Intended for installer scripts; end users should run 'imprint setup'.
  imprint profile            Show active install profile (llama.cpp build)
  imprint profile set <cpu|gpu|auto>   Swap profile (cpu: CPU build; gpu/auto: GPU build when llama.cpp finds a GPU); reinstalls deps via uv
  imprint ingest <path>      Index project source files (directory or single file)
  imprint learn              Index coding-client conversations (incl. WSL profiles) + memory files
  imprint learn --repair-worktrees [--apply]  Preview or apply worktree conversation project repairs
  imprint ingest-url <url>   Fetch URL(s), extract content, and index (html/pdf/etc)
  imprint refresh <dir>      Re-index only files that changed since last index
  imprint refresh-urls       Re-check stored URLs (ETag/Last-Modified) and re-index changed
  imprint sync serve [--relay <host>] [--workspace <n>] [--send-only | --receive-only]
                             Serve a workspace for end-to-end encrypted sync; prints a share code
  imprint sync <code> [--workspace <n>] [--two-way | --send-only]
                             Receive from the serving machine; --two-way also sends (confirmed first)
  imprint sync export         Export snapshot bundle (no re-embed on import)
  imprint sync import <dir>   Import snapshot bundle from another device
  imprint sync peers          List paired devices; enable|disable <id> resumes|pauses one,
                             forget <id> unpairs on both devices, remove <id> on this one now
  imprint relay [--port N] [--ga4-id G-…] [--privacy-url URL] [--trusted-proxy CIDR,…] [--cloudflare CIDR,…|@FILE]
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
  imprint ui [--port N]      Dashboard UI foreground (FastAPI + Next.js; Ctrl+C to stop)
  imprint ui start [--port N]  Start the UI server detached in the background
  imprint ui stop            Stop the running UI server (also the desktop app's)
  imprint ui status          Show UI server pid + reachability
  imprint ui open [--port N]  Ensure server is running, then open a browser window
  imprint ui restart         Restart the running UI server with the installed code
  imprint ui log             Print the UI log file path (for tail -f)
  imprint retag [--project] [--all]  Re-tag existing memories (--all re-runs even already-tagged chunks)
  imprint retag --pending    Tag now what learn and ingest left for background LLM tagging
  imprint scrub [--workspace NAME] [--apply]
                             Count secrets stored in memories and facts (--apply redacts them and re-embeds)
  imprint restore <dir> [--to <out>] [--all] [--overwrite] [--apply]
  imprint restore --project NAME --to <out> [--apply]
                             Preview writing indexed files back from their snapshots (--apply writes)
  imprint upkeep [--dry-run] Bring stored memories up to date now, as the idle queue does (ADR 0201)
  imprint migrate --from WS1 --to WS2 --project NAME | --topic TAG | --source KEY [--copy] [--dry-run]
                             Move (or --copy) memories between workspaces (preserves vectors)
  imprint server <cmd>       Manage the local Qdrant server
                               cmd: start | stop | status | log
  imprint config             Show all settings and current values
  imprint config set <k> <v> Persist a setting (e.g. model.name, qdrant.port)
  imprint config get <key>   Show one setting
  imprint config reset <key> Remove override, revert to default
  imprint doctor [--json] [--probe-mcp]
                             Diagnose runtime, registration and MCP health without changing setup
  imprint status             Show enabled/disabled state, server pid, hook count, memory stats
  imprint disable            Disconnect managed clients and stop services (data preserved)
  imprint enable [target]    Re-wire MCP + hooks + start server (target: %[1]s)
  imprint clients [--json]   List the AI clients Imprint connects to and whether each is connected
  imprint connect [client]   Register the installed runtime with clients (MCP server, hooks, instructions);
                               installs and starts nothing (client: %[1]s)
  imprint disconnect [client]
                             Remove Imprint from clients, including their recorded WSL profiles; stops nothing
  imprint skills [list|show|add|found|adopt|enable|disable|remove|fork|reset|apply]
                             Your skills and personas, written into the connected clients and synced to paired devices;
                             fork a built-in skill to change it, reset to bring the built-in back
  imprint tasks [board|list|show|history|create|edit|append|move|tag|assign|link|block|unblock|cancel|release|delete|next|handoff|autonomy|comment|inbox|progress]
                             The workspace's Board of Tasks that agents and you track work with
  imprint artifacts [list|show|open|export|delete] [--workspace <n>]
                             What agents made for you to look at: list them, show one's Versions,
                             open one in the dashboard, export a Version's files (folder or .zip), delete one
  imprint uninstall [-y] [--keep-data]
                             Disconnect clients, stop Imprint processes, remove runtime and memories (--keep-data keeps memories)
  imprint workspace          List workspaces and show active
  imprint workspace switch <n>  Switch to workspace (create if new)
  imprint workspace delete <n>  Delete a workspace and its data
  imprint workspace use [<n>]   Make this project use a workspace: approve it, write .imprint/workspace.json
  imprint workspace roots [add|remove] <path>  Approve filesystem roots (--allow-overlap confirms sharing)
  imprint workspace map <project> <directory>  Map shared project paths to this device's checkout
  imprint device            Show this device and the current working directory
  imprint purge <path>       Preview file/directory cleanup (--apply deletes; --source matches source keys)
  imprint move <project> <target> [--source KEY]...
                             Preview moving a project, or some of its sources, to another project (--apply moves)
  imprint wipe [--force]     Wipe active workspace (--all for everything)
  imprint update [--version vX.Y.Z] [--dev] [-y] [--check]
                             Upgrade imprint in place. Preserves data/ and .venv/.
  imprint version            Print version

Examples:
  imprint setup
  imprint setup cursor
  imprint setup codex
  imprint setup copilot
  imprint setup cline
  imprint setup all
  imprint learn
  imprint ingest ~/code
  imprint sync serve --relay sync.example.com
  imprint sync sync.example.com/7f3a9c21-Ab3xY9Kq
`, cmd.ClientTargets(), cmd.WSLTargets())
}
