---
title: MCP server
nav_order: 6
---

# Drive Nitpick from an MCP client

Nitpick includes a [Model Context Protocol](https://modelcontextprotocol.io) server, so an MCP-capable assistant can run a calibration with you. It starts the session, runs each step, reads you the exact TV moves, records what you changed and re-tests.

The server is a small bridge, `Nitpick --mcp`, that drives the Nitpick app you already have open. So the window, the meter, the TV pattern and the session stay shared, and the window switches over when the assistant starts a session. Keep Nitpick open while you use it.

## Set it up

Register it in your MCP client as a stdio server. In the common JSON configuration format:

```json
"mcpServers": {
  "nitpick": { "command": "/Applications/Nitpick.app/Contents/MacOS/Nitpick", "args": ["--mcp"] }
}
```

Use the path where Nitpick.app actually is. From the source folder, the command is `.venv/bin/python -m nitpick --mcp`.

## Tools

| Tool | What it does |
|---|---|
| `nitpick_info` | TV profiles, panel types and the correction each would use per model year, screens, saved sessions, Demo Mode |
| `nitpick_start_session` | Starts a session (TV and its name, mode, panel type, accuracy, room, target brightness), or resumes a saved one; returns the TV setup checklist |
| `nitpick_status` | The session, results so far, and what is running or waiting for you |
| `nitpick_run_step` | Measures a step (`metercheck`, `baseline`, `wb2`, `wbmp` + point, `cms` + color, `verify`, …) and returns the moves |
| `nitpick_continue` | Carries on after you moved the meter or started a pattern file |
| `nitpick_wait` | Waits for a long sweep to finish |
| `nitpick_apply_suggestion` | Records that you made the suggested changes (all, or some) – or, with `on_tv`, sets them on a connected LG TV |
| `nitpick_set_values` | Tells Nitpick what the TV's controls actually show |
| `nitpick_stop` | Stops the running step; nothing half-measured is kept |
| `nitpick_save_report` | Saves the HTML report and returns its path |
| `nitpick_my_tvs` | Your named TVs, every saved calibration per mode with all settings, and when each is due for a re-check |
| `nitpick_tv_connect` / `nitpick_tv_restore` | LG: connect over the network; put back the TV's original values |
| `nitpick_log` | The recent log (or only warnings and errors) – for finding out what went wrong |
| `nitpick_set_verbose` | Turns verbose logging on or off |
| `nitpick_save_diagnostics` | Saves the diagnostics file and returns its path |

## Security

When the app starts, it writes its local address and a per-launch secret to `~/Library/Application Support/Nitpick/connection.json`, readable only by your user account. The bridge uses them to talk to the app on `127.0.0.1`; nothing listens on the network.
