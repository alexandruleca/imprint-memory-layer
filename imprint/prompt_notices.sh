#!/bin/sh
# Istaryo's notice hook for Claude Code, Codex, Cursor and Grok (ADRs 0212,
# 0240, 0275, 0464), in shell so that no Python starts:
# - after a tool call (PostToolUse, PostToolUseFailure) or before a prompt
#   (UserPromptSubmit) it prints, once, what this conversation's Istaryo
#   server prepared for it;
# - before one of Istaryo's tools (PreToolUse), in Cursor and Grok, it tells
#   the client's Istaryo server which conversation is about to call.
# Claude Code, Cursor and Grok source it in the hook's own shell
# (IMPRINT_PROMPT_DATA=DATA_DIR IMPRINT_NOTICE_EVENT=EVENT . prompt_notices.sh);
# Codex setup and the WSL bridge run it (sh prompt_notices.sh DATA_DIR EVENT
# [DISTRIBUTION]). The event defaults to UserPromptSubmit, as the hook of
# earlier releases registered it. Of a call that succeeded only the start is
# read, in Cursor the end too, and in bash 5 (Git Bash on Windows, where each
# process costs tens of milliseconds) nothing else starts unless a notice waits.
data=${IMPRINT_PROMPT_DATA:-$1}
event=${IMPRINT_NOTICE_EVENT:-${2:-UserPromptSubmit}}
distribution=$3
case "$event" in UserPromptSubmit | PostToolUse | PostToolUseFailure | PreToolUse) ;; *) exit 0 ;; esac
folder="$data/prompt-notices"
[ -d "$folder" ] || exit 0
newline='
'
most=2048
[ "$event" != PostToolUseFailure ] || most=1000000 # whether the person stopped it comes last
transcript=
if [ -n "$CURSOR_VERSION" ] && [ "$event" != PostToolUseFailure ]; then
	# Cursor names the transcript at the end: awk prints it before the start.
	input=$(LC_ALL=C awk '{ all = all $0 }
		END {
			end = length(all) > 2048 ? substr(all, length(all) - 2047) : all
			if (match(end, /"transcript_path":"[^"]*"[^{}]*[}]$/)) {
				path = substr(end, RSTART + 19)
				sub(/".*/, "", path)
			}
			print path
			print substr(all, 1, 2048)
		}')
	transcript=${input%%"$newline"*}
	input=${input#*"$newline"}
else
	case "${BASH_VERSION:-}" in
	[5-9].* | [1-9][0-9].*) IFS= read -r -N "$most" input ;; # -N reads in blocks
	*) input=$(head -c "$most") ;;
	esac
fi
# The first key tells the client: each puts its conversation first, under a
# name of its own, and a tool's input further on may hold any of these names.
first=${input#*\"}
case "${first%%\"*}" in
conversation_id) client=cursor key=conversation_id ;;
hookEventName) client=grok key=sessionId ;;
*) client='' key=session_id ;;
esac
id=${input#*\"$key\"}
[ "$id" != "$input" ] || exit 0
id=${id#*\"}
id=${id%%\"*}
case "$id" in '' | *[!A-Za-z0-9_-]*) exit 0 ;; esac

# In Cursor and Grok a subagent has a conversation of its own, whose transcript
# lies in its main conversation's folder. It acts as that one.
own=$id
if [ "$client" = grok ]; then
	transcript=${input#*\"transcriptPath\":\"}
	transcript=${transcript%%\"*}
fi
case "$transcript" in
*/agent-transcripts/*/subagents/*)
	id=${transcript##*/agent-transcripts/}
	id=${id%%/*}
	case "$id" in '' | *[!A-Za-z0-9_-]*) exit 0 ;; esac
	;;
esac

if [ "$event" = PreToolUse ]; then
	case "$client" in
	cursor)
		case "$input" in *'"mcp_server_name":"imprint"'*) ;; *) exit 0 ;; esac
		# Before a subagent's first call there is no transcript yet. Unnamed,
		# the call is the last named conversation's: the one that started it.
		[ -n "$transcript" ] || [ -z "$CURSOR_VERSION" ] || [ -f "$folder/$id.hook" ] || exit 0
		tool=${input#*\"tool_name\":\"MCP:}
		;;
	grok) tool=${input#*\"toolName\":\"imprint__} ;;
	*) exit 0 ;;
	esac
	[ "$tool" != "$input" ] || exit 0
	tool=${tool%%\"*}
	case "$tool" in '' | *[!a-z_]*) exit 0 ;; esac
	# The client started both this hook and its Istaryo server, which left a
	# file named after the client's process: look for it among the ancestors.
	pid=$PPID
	for hop in 1 2 3 4 5 6; do
		case "$pid" in '' | 0 | 1 | *[!0-9]*) exit 0 ;; esac
		server="$folder/client-${distribution:+$distribution-}$pid"
		if [ -f "$server" ]; then
			printf '%s' "$tool" >"$server.$id"
			exit 0
		fi
		if [ -r "/proc/$pid/stat" ]; then
			IFS= read -r parent <"/proc/$pid/stat"
			parent=${parent##*) } # the name may hold spaces and brackets
			parent=${parent#* }
			pid=${parent%% *}
		else
			pid=$(ps -o ppid= -p "$pid" 2>/dev/null)
			pid=${pid##* }
		fi
	done
	exit 0
fi

# Cursor and Grok run Claude Code's hooks too. Both drop what a prompt's hook
# prints, and Cursor what one prints after a call it refused, which it reports
# as any failed call: there the notice waits for the next call or reply.
case "$client-$event" in cursor-UserPromptSubmit | grok-UserPromptSubmit | cursor-PostToolUseFailure) exit 0 ;; esac
# A call the person stopped ends the turn, and its hook with it: the same.
if [ "$event" = PostToolUseFailure ]; then
	case "$input" in *'"is_interrupt":true'* | *'"isInterrupt":true'*) exit 0 ;; esac
fi
# That this hook runs: the server then leaves what waits to it.
printf '%s %s' "$event" "$$" >"$folder/$id.hook"
# What the person wrote is for the main conversation, which may not learn what
# only its subagent heard: it hears it after its own next call.
[ "$id" = "$own" ] || exit 0
file="$folder/$id.notice"
[ -f "$file" ] || exit 0
# Which hook told it, for the server to record; written before the file is
# taken, so the server never finds the notice gone without it.
printf '%s' "$event" >"$folder/$id.notice-by" 2>/dev/null
taken="$file.$$.taken"
mv "$file" "$taken" 2>/dev/null || exit 0
if [ "$client" = cursor ]; then
	printf '{"additional_context":'
	cat "$taken"
	printf '}\n'
else
	printf '{"hookSpecificOutput":{"hookEventName":"%s","additionalContext":' "$event"
	cat "$taken"
	printf '}}\n'
fi
rm -f "$taken"
exit 0
