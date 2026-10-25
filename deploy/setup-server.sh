#!/usr/bin/env bash
# Deckly PPT Agent —— 服务器端一键部署脚本（Ubuntu 22.04/24.04）
# 前置：代码已上传到 /opt/deckly（见 deploy/README.md 第 2 步）
# 用法：在服务器上 sudo bash /opt/deckly/deploy/setup-server.sh
set -euo pipefail

APP_ROOT=/opt/deckly
BACKEND=$APP_ROOT/backend

echo "=== 1/6 系统依赖 ==="
apt-get update -qq
apt-get install -y -qq software-properties-common curl nginx >/dev/null
# 项目要求 Python >= 3.11；Ubuntu 22.04 自带 3.10，需要 deadsnakes 源。
if ! python3 -c 'import sys; exit(0 if sys.version_info >= (3, 11) else 1)'; then
    add-apt-repository -y ppa:deadsnakes/ppa >/dev/null
    apt-get update -qq
    apt-get install -y -qq python3.11 python3.11-venv python3.11-dev >/dev/null
    ln -sf /usr/bin/python3.11 /usr/local/bin/python3.11
fi
apt-get install -y -qq python3-venv python3-pip >/dev/null

echo "=== 2/6 后端虚拟环境与依赖 ==="
if python3 -c 'import sys; exit(0 if sys.version_info >= (3, 11) else 1)'; then
    PY=python3
else
    PY=python3.11
fi
"$PY" -m venv "$BACKEND/.venv"
"$BACKEND/.venv/bin/pip" install --quiet --upgrade pip
"$BACKEND/.venv/bin/pip" install --quiet -e "$BACKEND"

echo "=== 3/6 数据库迁移 ==="
# 生产环境只走 Alembic 管理结构；确保 .env 里 AUTO_CREATE_TABLES=false
cd "$BACKEND"
"$BACKEND/.venv/bin/alembic" upgrade head

echo "=== 4/6 权限 ==="
chown -R www-data:www-data "$APP_ROOT"

echo "=== 5/6 systemd 服务 ==="
cp "$APP_ROOT/deploy/deckly.service" /etc/systemd/system/deckly.service
systemctl daemon-reload
systemctl enable --now deckly
sleep 3
curl -fsS http://127.0.0.1:8010/healthz >/dev/null && echo "后端健康检查通过"

echo "=== 6/6 nginx 站点 ==="
cp "$APP_ROOT/deploy/nginx.conf" /etc/nginx/sites-available/deckly
ln -sf /etc/nginx/sites-available/deckly /etc/nginx/sites-enabled/deckly
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl reload nginx

cat <<'TIP'

部署完成。接下来请检查：
  1. /opt/deckly/backend/.env 里的 CORS_ORIGINS 要填你的域名（或服务器 IP）
  2. deploy/nginx.conf 里的 server_name 已改成你的域名/IP
  3. 浏览器访问 http://你的域名/ 验证；生成一份 PPT 验证流式输出
  4. 公网开放前务必阅读 deploy/README.md 的「安全」一节
TIP
