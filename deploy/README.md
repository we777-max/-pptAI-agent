# Deckly PPT Agent 部署手册

## Windows 局域网部署

在项目根目录双击 `start-lan.cmd`（或执行 `powershell -ExecutionPolicy Bypass -File .\start-lan.ps1`）。脚本构建前端并在后台启动单端口服务，默认端口 3000；页面、API、SSE、上传和下载共用同一地址，其他设备无需安装依赖。复用 `backend/.env`、现有数据库、模型配置及产物目录。

同一 Wi-Fi 的设备在浏览器打开 `http://本机Wi-Fi的IPv4地址:3000`。启动脚本会打印地址，也可通过 `ipconfig` 查看。电脑需保持开机并连接该网络；关闭终端不影响服务，重启电脑后需要重新运行脚本。

首次使用，在管理员 PowerShell 中运行 `powershell -ExecutionPolicy Bypass -File .\deploy\allow-lan.ps1`。只允许 WLAN 本地子网访问 TCP 3000，不更改整个防火墙；有线网络可用 `-InterfaceAlias '以太网'` 指定实际网卡名。自定义端口时启动和防火墙脚本均需传 `-Port`。删除规则可执行 `Remove-NetFirewallRule -Name Deckly-LAN-3000`。

停止：`powershell -ExecutionPolicy Bypass -File .\stop-lan.ps1`。重新构建并启动：再次运行 `start-lan.cmd`；仅重启现有构建可传 `-SkipBuild`。日志位于 `.lan/server.log` 和 `.lan/server-error.log`。

这是共享工作区，访问者共用项目数据和模型额度。若页面在本机可访问、其他同网设备打不开，请检查 Wi-Fi 是否启用了客户端隔离或访客网络隔离。

以下为 Linux 服务器部署说明。

目标形态：**一台 Linux 服务器（Ubuntu 22.04+）+ nginx 同源部署**——前端静态文件和后端 API 走同一个域名，无跨域问题，SSE 流式输出就绪。

```
用户浏览器 ──HTTP(S)──► nginx(:80)
                        ├── /            → web/dist 前端静态文件
                        ├── /api/、/docs → uvicorn(127.0.0.1:8010, systemd 托管)
                        └── SQLite + data/ 在 /opt/deckly/backend 下，定时备份
```

---

## 第 1 步：准备服务器

一台 Ubuntu 22.04/24.04 的云主机（2 核 4G 起步够用），有 sudo 权限。开放安全组的 80/443 端口。

## 第 2 步：把代码传上去

本地仓库还没有远程，两种方式任选：

```bash
# 方式 A（推荐）：推到 GitHub/Gitee 私有仓库，服务器上 clone
git remote add origin <你的仓库地址> && git push -u origin feat/agent-pipeline-plan-review

# 方式 B：直接打包上传（在项目根目录执行）
tar --exclude='.venv*' --exclude='node_modules' --exclude='.cache' --exclude='.zcode' \
    --exclude='backend/data' --exclude='backend/.pytest*' -czf deckly.tar.gz .
scp deckly.tar.gz user@服务器IP:/tmp/
# 服务器上：sudo mkdir -p /opt/deckly && sudo tar -xzf /tmp/deckly.tar.gz -C /opt/deckly
```

> 首次部署建议**不带**本地的 `backend/ppt_agent.db` 和 `backend/data/`（从干净库开始）。
> 如果想把本机已做的演示文稿带过去：额外 `scp backend/ppt_agent.db backend/data -r` 覆盖即可。

## 第 3 步：配置 `.env`

```bash
cd /opt/deckly/backend
cp .env.example .env
nano .env
```

必须检查的项：

```ini
AGENT_PROVIDER=deepseek              # 锁定模型，失效时报错而不是静默降级
DEEPSEEK_API_KEY=你的Key              # 服务器上需要自己的 Key（界面上配的 Key 存在数据库里，会跟着数据库走）
CORS_ORIGINS=http://你的域名          # 没有域名就填 http://服务器IP
MCP_ALLOW_PRIVATE_NETWORKS=false     # 服务器上必须关（SSRF 防线）
AUTO_CREATE_TABLES=false             # 生产只用 Alembic 管理结构
PPTAGENT_MODE=auto                   # 可选：配了 Sidecar 才是高保真（见第 7 步）
```

## 第 4 步：跑一键脚本

```bash
sudo bash /opt/deckly/deploy/setup-server.sh
```

它会自动完成：系统依赖 → Python 虚拟环境 → 数据库迁移 → systemd 服务（开机自启、崩溃自拉起）→ nginx 站点。

## 第 5 步：构建并上传前端

**在你本地**（不用给服务器装 Node）：

```bash
cd web
set VITE_API_BASE_URL=              # Windows PowerShell；Linux/macOS 用 export VITE_API_BASE_URL=
npm run build
scp -r dist/* user@服务器IP:/opt/deckly/web/dist/
```

> `VITE_API_BASE_URL` 留空 = 前端用相对路径请求同域 API（nginx 已转发），这是推荐做法。
> **改了这行必须重新 build**——Vite 是打包时写死，不是运行时读取。

## 第 6 步：验证清单

| 检查 | 命令/操作 | 预期 |
|---|---|---|
| 后端存活 | `curl http://域名/healthz` | `{"status":"ok"}` |
| 页面打开 | 浏览器访问 `http://域名/` | 看到 Deckly 界面 |
| 模型连通 | 页面生成一份 PPT | 流式方案输出（不是瞬间出结果） |
| SSE | 对话时观察右侧状态卡 | 有实时进度、逐字回复 |
| 附件 | 上传一个 txt | 成功解析 |
| 导出 | 点「导出 PPTX」 | 下载到带转场的文件 |

故障排查：`journalctl -u deckly -f`（后端日志）、`tail -f /var/log/nginx/error.log`。

## 第 7 步（可选）：高保真排版 Sidecar

服务器装 Docker 后：`docker compose -f docker-compose.pptagent.yml up -d`（首次构建较慢，需下载 Chromium/LibreOffice，并确认容器内有中文字体）。不装也不影响使用——`auto` 模式自动回退内置布局。

## 第 8 步（可选）：HTTPS

```bash
apt install certbot python3-certbot-nginx
certbot --nginx -d 你的域名
```

然后记得把 `.env` 的 `CORS_ORIGINS` 更新为 `https://你的域名` 并 `systemctl restart deckly`。

## 定期维护

```bash
# crontab -e 加两行：每晚 3 点备份数据库与素材，清理 7 天前的渲染产物
0 3 * * * sqlite3 /opt/deckly/backend/ppt_agent.db ".backup /opt/backup/ppt_agent_$(date +\%F).db"
0 3 * * * find /opt/deckly/backend/data -name '*.pptx' -mtime +7 -delete
```

## ⚠️ 安全（公网开放前必读）

当前系统**没有任何认证**：知道地址的人可以读写全部数据、无限消耗你的模型额度。公网上线前必须二选一：

1. **加认证中间件**（API Key 或简单登录，1-2 天工作量，可以让我来做）；
2. 临时缓解：nginx 层加 IP 白名单或 Basic Auth：

```nginx
location / {
    allow 你的IP; deny all;              # 或：
    # auth_basic "Deckly"; auth_basic_user_file /etc/nginx/.htpasswd;
}
```

同时保持 `MCP_ALLOW_PRIVATE_NETWORKS=false`（脚本部署的 .env.example 已默认给出）。
