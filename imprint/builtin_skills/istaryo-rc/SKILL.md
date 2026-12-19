---
name: istaryo-rc
description: Use when the person asks to turn on remote control, turn it off, or check its status for this Istaryo agent session, including /istaryo-rc on, off or status.
---

# Remote control for this session

Use Istaryo's MCP tool for the current session only.
Claude Code calls it `mcp__imprint__remote_control` and OpenCode calls it `imprint_remote_control`.

- For “turn on remote control” or `/istaryo-rc on`, call `remote_control(action="on")`.
- For “turn off remote control” or `/istaryo-rc off`, call `remote_control(action="off")`.
- For a status check or `/istaryo-rc` without an action, call `remote_control(action="status")`.

Tell the person the reported state or the reason the call failed.
The switch ends with this session and pairs no device.
Never ask for pairing details, try another session or use the dashboard or shell to bypass a refusal.
