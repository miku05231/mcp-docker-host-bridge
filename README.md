# MCP Docker Host Bridge

通过 [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) 桥接 Docker 容器与 Windows 宿主机。

在 Windows 宿主机上运行 MCP 服务器，将系统能力（命令执行、文件访问、进程管理）暴露给 Docker 容器内任何兼容 MCP 的应用程序。

## 架构

```
Docker 容器                              Windows 宿主机
  ┌─────────────────────┐                ┌─────────────────────┐
  │ 你的应用            │                │ python              │
  │ (MCP 客户端) ───────┼─ host.docker   │   windows_mcp_      │
  │                     │   .internal:   │   server.py         │
  │ Claude Code         │   8919/sse     │                     │
  │ Cline / Roo Code    │                │ 工具:               │
  │ AstrBot             │                │  • execute_command  │
  │ 任何 MCP 客户端     │                │  • get_system_info  │
  └─────────────────────┘                │  • read_file        │
                                         │  • write_file       │
                                         │  • list_processes   │
                                         │  • open_application │
                                         └─────────────────────┘
```

## 特性

- **6 个内置工具**：命令执行、系统信息、文件读写、进程列表、启动应用
- **SSE 传输**：标准 MCP 协议基于 HTTP，无需特殊驱动
- **安全优先**：内置危险命令黑名单（关机、格式化等）
- **容器原生**：使用 `host.docker.internal` 零配置连接
- **可配置**：通过环境变量设置主机、端口和黑名单
- **无需代理或插件**：与任何原生支持 MCP 的应用配合使用

## 工具

| 工具 | 描述 | 使用 Shell |
|------|------|------------|
| `execute_command` | 运行 cmd.exe 或 PowerShell 命令 | cmd / powershell |
| `get_system_info` | 操作系统版本、CPU、内存、磁盘使用情况 | powershell |
| `read_file` | 读取文本文件（UTF-8 / GBK） | — |
| `write_file` | 写入或追加文件内容 | — |
| `list_processes` | 按 CPU 排序列出进程 | powershell |
| `open_application` | 通过默认程序打开 exe/文件/URI | — |

## 快速开始

### 1. 安装依赖（Windows 宿主机）

```powershell
pip install "mcp[cli]" uvicorn starlette
```

### 2. 启动 MCP 服务器

```powershell
python windows_mcp_server.py
```

你应该看到：
```
MCP Docker Host Bridge starting on http://0.0.0.0:8919/sse
   Health:    http://0.0.0.0:8919/health
   PID:       8412
```

### 3. 配置你的 Docker 应用

将 MCP 客户端配置文件挂载到容器中：

**客户端配置**（`mcp_client_config.json`）：
```json
{
  "mcpServers": {
    "windows_host": {
      "url": "http://host.docker.internal:8919/sse",
      "transport": "sse",
      "timeout": 30,
      "sse_read_timeout": 300
    }
  }
}
```

**docker-compose.yml**：
```yaml
services:
  your-app:
    image: your-app:latest
    volumes:
      - ./mcp_client_config.json:/path/in/container/mcp_config.json:ro
    extra_hosts:
      - "host.docker.internal:host-gateway"
    # 使用 Docker Desktop for Windows 时，extra_hosts 可能不需要
```

### 4. 使用工具

应用连接后，你可以使用暴露的工具：

- "在宿主机上运行 `ipconfig`"
- "查看宿主机系统信息"
- "读取宿主机上的 `C:\logs\app.log`"
- "列出宿主机上正在运行的进程"

## 后台运行

```powershell
# 静默启动（无窗口）
python windows_mcp_server.py > mcp_bridge.log 2>&1

# 或使用 Start-Process（PowerShell）
Start-Process -NoNewWindow -FilePath "python" -ArgumentList "windows_mcp_server.py"
```

停止服务器：
```powershell
# 通过脚本名查找进程
tasklist /FI "IMAGENAME eq python*" /V | findstr "windows_mcp_server"

# 或使用健康检查端点作为存活检测
curl http://localhost:8919/health
```

## 安全

服务器内置**黑名单**，在执行前拒绝危险命令：

- **系统命令**：`shutdown`、`reboot`、`format`、`diskpart`、`fdisk`
- **文件破坏**：`del`、`rmdir`、`reg delete`、`regedit`
- **用户管理**：`net user`、`net localgroup`
- **PowerShell cmdlet**：`Remove-Item`、`Format-Volume`、`Stop-Computer`、`Remove-VM`

### 自定义黑名单

通过环境变量覆盖默认值：

```powershell
# 添加额外被屏蔽的命令
$env:MCP_BRIDGE_BLOCKED_CMDS = "taskkill,sc,reg"
python windows_mcp_server.py
```

要允许某个默认被屏蔽的命令，将对应类别设为空值：
```powershell
$env:MCP_BRIDGE_BLOCKED_CMDS = "none"
```

## 环境变量配置

| 变量 | 默认值 | 描述 |
|------|--------|------|
| `MCP_BRIDGE_HOST` | `0.0.0.0` | 绑定地址 |
| `MCP_BRIDGE_PORT` | `8919` | 监听端口 |
| `MCP_BRIDGE_BLOCKED_CMDS` | _(内置列表)_ | 逗号分隔的屏蔽 cmd 命令 |
| `MCP_BRIDGE_BLOCKED_PS_CMDLETS` | _(内置列表)_ | 逗号分隔的屏蔽 PowerShell cmdlet |

## 使用场景

- **运行在 Docker 中的 AI 助手**（Claude Code、Cline、Roo Code、AstrBot）控制 Windows 宿主机
- **开发工具链**桥接容器化构建与原生 Windows 工具
- **监控容器**检查宿主机进程/资源状态
- **自动化工作流**协调容器与宿主机操作

## 环境要求

- **宿主机**：Windows 10/11，Python 3.10+
- **容器**：Docker Desktop（Linux 容器）支持 `host.docker.internal`
- **Python 包**：`mcp>=1.0.0`

## 工作原理

[MCP（模型上下文协议）](https://modelcontextprotocol.io/)定义了应用向 AI 模型暴露工具和数据的标准化方式。本项目使用 **SSE**（服务器发送事件）传输实现了一个 MCP **服务器**：

1. 服务器在 `http://0.0.0.0:8919/sse` 启动 HTTP 端点
2. Docker 容器中的 MCP 客户端通过 `http://host.docker.internal:8919/sse` 连接
3. 客户端发送 `initialize` 请求，服务器回复协议版本和能力
4. 客户端发送 `tools/list` 请求，服务器返回 6 个可用工具
5. 客户端通过 `tools/call` 调用任意工具

`host.docker.internal` DNS 名称由 Docker Desktop 提供，从容器内解析到宿主机 IP——无需任何网络配置。

## 许可证

MIT
