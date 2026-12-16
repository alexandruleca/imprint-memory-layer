# Istaryo's own sandbox for a client that has none, or one that leaves ways out (ADR 0448).
# imprint/sandbox.py passes this text to `sh -c`, where the client runs: natively on Linux, or inside a WSL
# distribution. Its comments are taken out first.
#
#   sh -c SANDBOX istaryo-sandbox CWD TMP WRITABLE SHOWN HIDE OVER SERVER COMMAND...
#
# CWD       the folder the command starts in and may write: a git worktree, or a plain folder
# TMP       the run's temp folder, writable, its TMPDIR
# WRITABLE  more folders it may write, one per line
# SHOWN     names under the home folder that stay visible although HIDDEN lists them or a folder they are in,
#           one per line; the latter read-only
# HIDE      more folders it sees empty, one path per line: Istaryo's data
# OVER      what is shown in place of something else, each line THIS<tab>THE PATH IT REPLACES: a file is read-only;
#           a folder must lie in TMP and is writable, for a client that keeps its own files beside its settings
# SERVER    the shell command of Istaryo's MCP server; empty for none. It runs outside, and TMP/.tools/connect
#           joins the client's own MCP entry to it through two named pipes. COMMAND starts once it answers
#
# bubblewrap applies its mounts in order, so a later one covers an earlier one. Each `set --` below puts its
# arguments in front of what is already there: read them from the last to the first.
set -f
mask=$(umask)
umask 077
fail() { printf 'istaryo-sandbox: %s\n' "$1" >&2; exit 78; }
cwd=$1 tmp=$2 writable=$3 shown=$4 hide=$5 over=$6 server=$7
shift 7
[ $# -gt 0 ] || fail 'no command was given'
command -v bwrap >/dev/null 2>&1 || fail 'bubblewrap (bwrap) is not installed'
home=$(readlink -f -- "$HOME") && [ -d "$home" ] || fail 'the home folder was not found'
cwd=$(readlink -f -- "$cwd") && [ -d "$cwd" ] || fail 'the folder to start in was not found'
tmp=$(readlink -f -- "$tmp") && [ -d "$tmp" ] || fail 'the temp folder was not found'
tab=$(printf '\t')
lines='
'
keeper='' held=''
ended() {
	if [ -n "$keeper" ]; then
		# A server that answers after this opens no pipe. What waits at one already goes on, finds nobody there, and
		# ends with its server; what was about to wait does after a moment.
		true >"$tools/over"
		kill "$keeper"
		for pause in .1 0; do
			true <>"$tools/in" 3<>"$tools/out"
			sleep $pause
		done
	fi 2>/dev/null
	IFS=$lines
	for file in $held; do rm -f -- "$file"; done
}
trap ended EXIT
trap 'exit 143' TERM INT HUP

# Istaryo's server outside, the client inside. The pipes' folder is read-only inside, where a pipe can still be
# written to: a session that could replace `out` with a link would choose what the server outside writes to.
tools=$tmp/.tools
if [ -n "$server" ]; then
	rm -rf -- "$tools" && mkdir -- "$tools" && mkfifo -- "$tools/in" "$tools/out" || fail 'the pipes to its tools could not be made'
	printf '%s\n' '#!/bin/sh' 'dir=${0%/*}; exec 3<&0; cat <&3 >"$dir/in" & exec 3<&-; exec cat <"$dir/out"' >"$tools/connect"
	chmod 700 "$tools/connect"
fi
umask "$mask"
within() { for outer in $2; do case $1/ in "$outer"/*) return 0 ;; esac; done; return 1; }

set -- --chdir "$cwd" -- "$@"
[ -z "$server" ] || set -- --ro-bind "$tools" "$tools" "$@"

# What is shown in place of something else.
IFS=$lines
for pair in $over; do
	this=${pair%%"$tab"*} replaced=${pair#*"$tab"} how=--ro-bind
	if [ -d "$this" ]; then
		this=$(readlink -f -- "$this") && within "$this" "$tmp" || fail "a folder shown in place of another is not the run's own"
		mkdir -p -- "$replaced" && replaced=$(readlink -f -- "$replaced") || fail "$replaced could not be made"
		how=--bind
	fi
	set -- "$how" "$this" "$replaced" "$@"
done

# A worktree's commits write the repository's objects, the folder its branch is in (refs/heads/task) with that
# folder's logs, and the worktree's own folder. Nothing else of the repository's git folder is writable: not its
# other branches and tags, nor its config and hooks, which are what git runs outside the sandbox. Those are
# not held read-only inside a writable folder, because a read-only mount over one file ends when someone outside
# replaces that file, as `git config` does. The links that say where the repository is are never replaced from
# outside, so they are held that way.
if own=$(git -C "$cwd" rev-parse --path-format=absolute --git-dir 2>/dev/null) && own=$(readlink -f -- "$own"); then
	common=$(git -C "$cwd" rev-parse --path-format=absolute --git-common-dir) && common=$(readlink -f -- "$common") ||
		fail "the repository's git folder was not found"
	if [ "$own" = "$common" ]; then
		case $common/ in "$cwd"/*) set -- --ro-bind "$common" "$common" "$@" ;; esac
	else
		[ -f "$own/commondir" ] && [ -f "$own/gitdir" ] && [ -f "$cwd/.git" ] || fail 'the git worktree is not whole'
		# Read by git only where the repository turned on per-worktree settings; there it must not come from inside.
		[ -e "$own/config.worktree" ] || : >"$own/config.worktree" || fail 'the git worktree could not be prepared'
		for link in "$own/gitdir" "$own/config.worktree" "$cwd/.git"; do
			set -- --ro-bind "$link" "$link" "$@"
		done
		# Git makes packed-refs.lock in the repository's git folder whenever it ends a commit, a merge or a rebase,
		# and leaves them half done when it cannot. So the worktree inside names a folder of the run's own, which
		# links to everything there. Git follows five links from packed-refs before it puts the lock beside the last
		# one: five more lead there, and the real file is still the one that is read. Packing the refs would put the
		# run's branch into a file that goes with the run and delete it from the repository, so a folder has the
		# name of the file git would write.
		stand_in=$tmp/.git-common packing=$tmp/.git-common/packed-refs-5.new
		rm -rf -- "$stand_in" && mkdir -p -- "$packing" || fail 'the folder for git could not be made'
		set -- --ro-bind "$packing" "$packing" --ro-bind "$stand_in.path" "$own/commondir" "$@"
		set -- --bind "$own" "$own" "$@"
		for part in objects reftable lfs; do
			[ ! -d "$common/$part" ] || set -- --bind "$common/$part" "$common/$part" "$@"
		done
		# On no branch, a commit moves the worktree's own HEAD alone.
		if branch=$(git -C "$cwd" symbolic-ref -q HEAD) && [ ! -d "$common/reftable" ]; then
			for part in "$common/${branch%/*}" "$common/logs/${branch%/*}"; do
				# Git outside deletes such a folder once it is empty, packing the refs, and the mount goes with it.
				# A file there keeps it; git takes no name that ends in .lock for a ref.
				mkdir -p -- "$part" && : >"$part/istaryo-$$.lock" || fail "the branch's folder could not be prepared"
				held="$held$part/istaryo-$$.lock$lines"
				set -- --bind "$part" "$part" "$@"
			done
		fi
		for entry in $(ls -A -- "$common"); do
			case $entry in packed-refs* | *.lock) ;; *) ln -s -- "$common/$entry" "$stand_in/$entry" ;; esac
		done
		for step in '' -1 -2 -3 -4; do ln -s -- "packed-refs$((step - 1))" "$stand_in/packed-refs$step"; done
		ln -s -- "$common/packed-refs" "$stand_in/packed-refs-5"
		printf '%s\n' "$stand_in" >"$stand_in.path" || fail 'the folder for git could not be made'
	fi
fi

hide=$(for folder in $hide; do readlink -f -- "$folder"; done)
for folder in $hide; do
	[ ! -d "$folder" ] || ! within "$folder" "$cwd" || set -- --tmpfs "$folder" "$@"
done
for folder in $writable "$tmp" "$cwd"; do
	set -- --bind "$folder" "$folder" "$@"
done

# Keys, sign-ins and other clients' folders under the home folder, and the files in which services on this
# computer keep the password that lets a program on the same network have commands run: OpenCode's, Jupyter's.
hidden='.ssh
.gnupg
.aws
.azure
.kube
.docker
.oci
.config/gh
.config/glab-cli
.config/hub
.config/gcloud
.config/doctl
.config/hcloud
.config/rclone
.config/op
.config/containers
.config/composer
.config/huggingface
.config/configstore
.config/netlify
.config/.wrangler
.config/cursor
.config/Cursor
.config/imprint-ui
.config/opencode
.config/github-copilot
.config/Code
.config/google-chrome
.config/chromium
.config/BraveSoftware
.mozilla
.netrc
.pgpass
.my.cnf
.s3cfg
.boto
.vault-token
.terraform.d
.databrickscfg
.git-credentials
.npmrc
.yarnrc.yml
.pypirc
.cargo/credentials
.cargo/credentials.toml
.gem/credentials
.composer/auth.json
.m2/settings.xml
.gradle/gradle.properties
.cache/huggingface/token
.android
.emulator_console_auth_token
.keychain
.profile
.bash_profile
.bash_login
.bashrc
.zshenv
.zprofile
.zshrc
.config/fish
.bash_history
.zsh_history
.python_history
.psql_history
.mysql_history
.node_repl_history
.anthropic
.gemini
.qwen
.continue
.codeium
.config/goose
.claude
.claude.json
.codex
.copilot
.cline
.cursor
.grok
.vscode-server
.cursor-server
.local/share/opencode
.local/state/opencode
.local/share/jupyter/runtime
.local/share/keyrings
.password-store
.local/share/imprint/data
.imprint/git-settings
.imprint/tmp'
# The Windows drives a WSL distribution mounts, one per line.
drives=$(while IFS=' ' read -r source target kind rest; do
	case $source in [A-Za-z]:*) ;; *) continue ;; esac
	case $kind in 9p | drvfs | virtiofs) printf '%b\n' "$(printf %s "$target" | sed 's/\\/\\0/g')" ;; esac
done </proc/mounts)
for name in $shown; do
	case $name in */*) inside=$home/${name%/*} ;; *) continue ;; esac
	case "$lines$hidden$lines" in *"$lines$name$lines"*) continue ;; esac
	# Where the folder it is in is a link, the mounts below hide another place.
	[ -e "$home/$name" ] && [ "$(readlink -f -- "$inside")" = "$inside" ] || continue
	set -- --ro-bind "$(readlink -f -- "$home/$name")" "$home/$name" "$@"
done
for name in $hidden $hide; do
	case "$lines$shown$lines" in *"$lines$name$lines"*) continue ;; esac
	case $name in /*) path=$name ;; *) path=$(readlink -f -- "$home/$name") || continue ;; esac
	# A link to the Windows home: the whole drive is hidden below.
	! within "$path" "$drives" || continue
	case $cwd/ in "$path"/*) continue ;; esac
	if [ -d "$path" ]; then
		set -- --tmpfs "$path" "$@"
	elif [ -e "$path" ]; then
		set -- --ro-bind /dev/null "$path" "$@"
	fi
done

# In WSL: the Windows drives, and what the distributions share but the name servers. With WSL's sockets in /run
# hidden below, no Windows program starts, so none runs outside the sandbox.
set -- --ro-bind-try /mnt/wsl/resolv.conf /mnt/wsl/resolv.conf "$@"
[ ! -d /mnt/wsl ] || set -- --tmpfs /mnt/wsl "$@"
[ ! -d /mnt/wslg ] || set -- --tmpfs /mnt/wslg "$@"
for drive in $drives; do set -- --tmpfs "$drive" "$@"; done

# /run holds sockets that run commands for whoever reaches them: Docker, the person's systemd and D-Bus, WSL.
set -- --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run \
	--ro-bind-try /run/systemd/resolve /run/systemd/resolve --ro-bind-try /run/current-system /run/current-system "$@"
set -- --die-with-parent --new-session --unshare-pid --unshare-ipc --ro-bind / / "$@"

# Variables that lead to such a socket, or hold a credential. A client's own *_API_KEY stays.
for name in $(awk 'BEGIN { for (name in ENVIRON) print name }'); do
	case $name in
	WSL_INTEROP | SSH_AUTH_SOCK | DBUS_SESSION_BUS_ADDRESS | DISPLAY | WAYLAND_DISPLAY | XDG_RUNTIME_DIR | DOCKER_HOST | \
		*TOKEN* | *SECRET* | *PASSWORD* | *CREDENTIAL* | VSCODE_* | GIT_ASKPASS | SSH_ASKPASS) unset "$name" 2>/dev/null ;;
	esac
done
unset IFS
# wsl.exe starts no login shell, so the person's PATH is asked for here, before ~/.profile is hidden.
if [ -n "${WSL_DISTRO_NAME:-}" ]; then
	path=$(sh -lc 'printf "\n@path %s\n" "$PATH"' </dev/null 2>/dev/null | sed -n 's/^@path //p' | tail -n 1)
	[ -z "$path" ] || PATH=$path
fi
# Git's own upkeep packs refs, which needs the part of the git folder that stays read-only.
GIT_CONFIG_PARAMETERS="${GIT_CONFIG_PARAMETERS:+$GIT_CONFIG_PARAMETERS }'maintenance.auto=false' 'gc.auto=0'"
TMPDIR=$tmp TMP=$tmp TEMP=$tmp
export PATH TMPDIR TMP TEMP GIT_CONFIG_PARAMETERS

if [ -n "$server" ]; then
	# One server per connection: a client that reconnects gets a new one. Each is started before the client connects and
	# answers a ping, which MCP allows before anything else: clients wait seconds for a server that still starts, then
	# work without its tools.
	(while :; do
		{
			printf '%s\n' '{"jsonrpc":"2.0","id":"istaryo-ready","method":"ping"}'
			[ -e "$tools/over" ] || exec cat <"$tools/in"
		} | sh -c "$server" 2>>"$tools/server.log" | {
			read -r first
			[ ! -e "$tools/over" ] || exit 0
			case $first in
			*istaryo-ready*) true >"$tools/up" && exec cat >"$tools/out" ;;
			*) true >"$tools/down" && true >"$tools/out" ;;
			esac
		}
		sleep 1
	done) &
	keeper=$! waited=0
	until [ -e "$tools/up" ]; do
		if [ -e "$tools/down" ] || [ $waited -ge 600 ]; then
			said=$(tail -n 1 -- "$tools/server.log" 2>/dev/null | cut -c1-200)
			fail "Istaryo's tools did not start: ${said:-their server did not answer}"
		fi
		sleep .1
		waited=$((waited + 1))
	done
fi
bwrap "$@"
