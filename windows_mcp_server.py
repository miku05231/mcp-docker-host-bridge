"""
MCP Docker Host Bridge — Windows Host MCP Server

Exposes Windows host system capabilities as MCP tools for applications
running inside Docker containers via SSE transport.

Usage:
    python windows_mcp_server.py
    # Listens on http://0.0.0.0:8919/sse
"""

import asyncio
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

import mcp.server as mcp_server
import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.sse import SseServerTransport

import starlette.applications
import starlette.responses
import starlette.routing
import uvicorn

# ── Configuration ────────────────────────────────────────────────────────────
HOST = os.environ.get("MCP_BRIDGE_HOST", "0.0.0.0")
PORT = int(os.environ.get("MCP_BRIDGE_PORT", "8919"))

# Commands blocked for safety (case-insensitive match)
BLOCKED_COMMANDS = frozenset({
    c.strip().lower()
    for c in os.environ.get("MCP_BRIDGE_BLOCKED_CMDS", "").split(",")
    if c.strip()
} or {
    "del", "rmdir", "format", "diskpart", "fdisk",
    "shutdown", "reboot", "restart-computer", "stop-computer",
    "reg delete", "regedit",
    "net user", "net localgroup",
})

BLOCKED_POWERSHELL_CMDLETS = frozenset({
    c.strip().lower()
    for c in os.environ.get("MCP_BRIDGE_BLOCKED_PS_CMDLETS", "").split(",")
    if c.strip()
} or {
    "remove-item", "ri", "rm", "del", "erase",
    "format-volume",
    "stop-computer", "restart-computer",
    "remove-vm", "remove-container",
})


# ── Helper Functions ─────────────────────────────────────────────────────────

def _is_safe_command(command: str, shell_type: str) -> tuple[bool, str]:
    """Check if a command is permitted by the blocklist."""
    cmd_lower = command.lower().strip()

    if shell_type == "powershell":
        for blocked in BLOCKED_POWERSHELL_CMDLETS:
            if cmd_lower.startswith(blocked) or f" {blocked} " in f" {cmd_lower} ":
                return False, f"Blocked PowerShell cmdlet: {blocked}"
    else:
        for blocked in BLOCKED_COMMANDS:
            if cmd_lower.startswith(blocked) or blocked in cmd_lower:
                return False, f"Blocked command: {blocked}"

    return True, ""


def _run_cmd(command: str, timeout: int = 30) -> dict:
    """Execute a cmd.exe command and return the result."""
    try:
        result = subprocess.run(
            ["cmd.exe", "/c", command],
            capture_output=True, text=True, timeout=timeout,
            cwd=str(Path.home()),
        )
        return {
            "stdout": result.stdout,
            "stderr": result.stderr,
            "exit_code": result.returncode,
        }
    except subprocess.TimeoutExpired:
        return {"stdout": "", "stderr": "Command timed out", "exit_code": -1}
    except Exception as e:
        return {"stdout": "", "stderr": str(e), "exit_code": -1}


def _run_powershell(command: str, timeout: int = 60) -> dict:
    """Execute a PowerShell command and return the result."""
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", command],
            capture_output=True, text=True, timeout=timeout,
            cwd=str(Path.home()),
        )
        return {
            "stdout": result.stdout,
            "stderr": result.stderr,
            "exit_code": result.returncode,
        }
    except subprocess.TimeoutExpired:
        return {"stdout": "", "stderr": "Command timed out", "exit_code": -1}
    except Exception as e:
        return {"stdout": "", "stderr": str(e), "exit_code": -1}


# ── MCP Server Setup ─────────────────────────────────────────────────────────

app = Server("windows-host")


@app.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="execute_command",
            description="Execute a command on the Windows host via cmd.exe or PowerShell.",
            inputSchema={
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "The command to execute",
                    },
                    "shell": {
                        "type": "string",
                        "description": "Shell to use: 'cmd' (default) or 'powershell'",
                        "enum": ["cmd", "powershell"],
                        "default": "cmd",
                    },
                    "timeout": {
                        "type": "integer",
                        "description": "Timeout in seconds (default 30, max 300)",
                        "default": 30,
                    },
                },
                "required": ["command"],
            },
        ),
        types.Tool(
            name="get_system_info",
            description="Get information about the Windows host system: OS version, CPU, memory, disk usage",
            inputSchema={
                "type": "object",
                "properties": {},
            },
        ),
        types.Tool(
            name="read_file",
            description="Read the contents of a file on the Windows host",
            inputSchema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Absolute path to the file",
                    },
                },
                "required": ["path"],
            },
        ),
        types.Tool(
            name="write_file",
            description="Write content to a file on the Windows host",
            inputSchema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Absolute path to the file",
                    },
                    "content": {
                        "type": "string",
                        "description": "Content to write",
                    },
                    "append": {
                        "type": "boolean",
                        "description": "If true, append instead of overwrite",
                        "default": False,
                    },
                },
                "required": ["path", "content"],
            },
        ),
        types.Tool(
            name="list_processes",
            description="List running processes on the Windows host, sorted by CPU usage",
            inputSchema={
                "type": "object",
                "properties": {
                    "count": {
                        "type": "integer",
                        "description": "Number of processes to return (default 20)",
                        "default": 20,
                    },
                },
            },
        ),
        types.Tool(
            name="open_application",
            description="Open an application or file on the Windows host using the default program",
            inputSchema={
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "Path to executable, file, or URI to open",
                    },
                },
                "required": ["target"],
            },
        ),
    ]


@app.call_tool()
async def call_tool(
    name: str, arguments: dict
) -> list[types.TextContent]:
    try:
        if name == "execute_command":
            command = arguments["command"]
            shell = arguments.get("shell", "cmd")
            timeout = min(arguments.get("timeout", 30), 300)

            safe, reason = _is_safe_command(command, shell)
            if not safe:
                return [types.TextContent(type="text", text=f"Blocked: {reason}")]

            if shell == "powershell":
                result = _run_powershell(command, timeout)
            else:
                result = _run_cmd(command, timeout)

            output_parts = []
            if result["stdout"]:
                output_parts.append(result["stdout"])
            if result["stderr"]:
                output_parts.append(f"[stderr]\n{result['stderr']}")
            output_parts.append(f"\nExit code: {result['exit_code']}")

            return [types.TextContent(type="text", text="\n".join(output_parts))]

        elif name == "get_system_info":
            uname = platform.uname()
            cpu_count = os.cpu_count() or 0

            mem_result = _run_powershell(
                "Get-CimInstance Win32_OperatingSystem | "
                "Select TotalVisibleMemorySize,FreePhysicalMemory | "
                "Format-Table -HideTableHeader"
            )
            disk_result = _run_powershell(
                "Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | "
                "Select DeviceID,Size,FreeSpace | "
                "Format-Table -HideTableHeader"
            )

            info = (
                f"Host: {uname.node}\n"
                f"OS: {uname.system} {uname.version}\n"
                f"Release: {uname.release}\n"
                f"Processor: {uname.processor}\n"
                f"CPU Cores: {cpu_count}\n"
                f"Machine: {uname.machine}\n"
                f"Python: {sys.version}\n"
                f"\n--- Memory ---\n{mem_result['stdout']}"
                f"{mem_result['stderr']}"
                f"\n--- Disks ---\n{disk_result['stdout']}"
                f"{disk_result['stderr']}"
            )
            return [types.TextContent(type="text", text=info)]

        elif name == "read_file":
            path = arguments["path"]
            try:
                with open(path, "r", encoding="utf-8") as f:
                    content = f.read()
                return [types.TextContent(type="text", text=content)]
            except UnicodeDecodeError:
                try:
                    with open(path, "r", encoding="gbk") as f:
                        content = f.read()
                    return [types.TextContent(type="text", text=content)]
                except Exception as e:
                    return [types.TextContent(type="text", text=f"Cannot read file (possibly binary): {e}")]
            except FileNotFoundError:
                return [types.TextContent(type="text", text=f"File not found: {path}")]
            except Exception as e:
                return [types.TextContent(type="text", text=f"Error reading file: {e}")]

        elif name == "write_file":
            path = arguments["path"]
            content = arguments["content"]
            append = arguments.get("append", False)
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "a" if append else "w", encoding="utf-8") as f:
                    f.write(content)
                action = "Appended to" if append else "Wrote"
                return [types.TextContent(type="text", text=f"{action}: {path}")]
            except Exception as e:
                return [types.TextContent(type="text", text=f"Error writing file: {e}")]

        elif name == "list_processes":
            count = arguments.get("count", 20)
            result = _run_powershell(
                f"Get-Process | Sort-Object CPU -Descending | "
                f"Select-Object -First {count} Name,Id,CPU,WorkingSet64 | "
                f"Format-Table -AutoSize"
            )
            output = result["stdout"] or result["stderr"] or "No process data available."
            return [types.TextContent(type="text", text=output)]

        elif name == "open_application":
            target = arguments["target"]
            try:
                os.startfile(target)
                return [types.TextContent(type="text", text=f"Opened: {target}")]
            except Exception as e:
                return [types.TextContent(type="text", text=f"Error opening: {e}")]

        else:
            return [types.TextContent(type="text", text=f"Unknown tool: {name}")]

    except Exception as e:
        return [types.TextContent(type="text", text=f"Error: {e!s}")]


# ── HTTP/SSE Server ──────────────────────────────────────────────────────────

def create_starlette_app() -> starlette.applications.Starlette:
    sse = SseServerTransport("/messages/")

    async def handle_sse(request):
        async with sse.connect_sse(
            request.scope, request.receive, request._send
        ) as streams:
            await app.run(streams[0], streams[1], app.create_initialization_options())

    return starlette.applications.Starlette(
        debug=False,
        routes=[
            starlette.routing.Route("/sse", endpoint=handle_sse),
            starlette.routing.Mount("/messages/", app=sse.handle_post_message),
            starlette.routing.Route("/health", endpoint=lambda r: starlette.responses.Response("ok")),
        ],
    )


def main():
    starlette_app = create_starlette_app()
    print(f"MCP Docker Host Bridge starting on http://{HOST}:{PORT}/sse")
    print(f"   Health:    http://{HOST}:{PORT}/health")
    print(f"   PID:       {os.getpid()}")
    sys.stdout.flush()

    config = uvicorn.Config(
        starlette_app,
        host=HOST,
        port=PORT,
        log_level="info",
        access_log=True,
    )
    server = uvicorn.Server(config)
    server.run()


if __name__ == "__main__":
    main()
