---
title: Troubleshooting
nav_order: 8
---

# Troubleshooting

## When something goes wrong

If a step fails – the meter stops answering, a pattern doesn't show, the TV refuses a setting – Nitpick **stops at that point** and automatically saves a diagnostics file. The error box says where. It contains:

- the recent log, including the full error and where in the code it happened;
- the session (settings, measurements so far, results);
- the meter's recent raw output;
- your screens, the meter correction in use and the installed corrections.

Your home-folder path and account name are replaced in it, so it can be shared.

**Help › Save Diagnostics…** (or **Save diagnostics** in the Help panel) makes one at any time.

## Verbose logging

**Help › Verbose Logging** (or the switch in the Help panel) logs every measurement with its raw readings, every exchange with the meter, every request and every setting sent to the TV. Turn it on before a session you want to troubleshoot; it stays on until you turn it off. The log is `~/Library/Logs/Nitpick.log`.

## With an assistant over MCP

An assistant connected through the [MCP server](mcp.md) can follow the same trail: `nitpick_status` reports the failure and the diagnostics file, `nitpick_log` returns the recent log (or only the warnings and errors), and `nitpick_set_verbose` turns verbose logging on before re-running the step. That gives it what it needs to find the cause – and to fix it in the code for the next version.

## Common problems

| Problem | What to check |
|---|---|
| "No TV screen found" | Connect the TV as an **extended** display, not mirrored (System Settings › Displays). |
| "No meter found" | `spotread -?` in Terminal should list the meter as a USB device. Avoid unpowered USB hubs. |
| The meter check says it barely sees light | The meter must be flat on the middle of the screen, facing it, with the test patch under it. |
| Readings jump | Tape the cable so the meter can't move; keep the room light steady. |
| LG connection fails ("No route to host") | macOS blocks the app from your home network until you allow it: choose **Allow** when macOS asks, or turn Nitpick on in System Settings › Privacy & Security › Local Network. Also check the TV and Mac are on the same network, the TV's IP address is right, and choose Allow on the TV the first time. |
