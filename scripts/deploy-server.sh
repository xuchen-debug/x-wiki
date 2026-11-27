#!/usr/bin/env bash
# 把当前 git HEAD 同步到服务器并重启服务。
#
# 用法：
#   SERVER=root@1.2.3.4 ./scripts/deploy-server.sh
#   SERVER=root@1.2.3.4 REMOTE_DIR=/opt/x-wiki ./scripts/deploy-server.sh
#
# 只会发送 git 已跟踪的文件；.env、80-Experiments/、00-Inbox/、.obsidian/
# 都不会上传。先 commit，再执行。
set -euo pipefail

SERVER="${SERVER:?用法: SERVER=root@your-host ./scripts/deploy-server.sh}"
REMOTE_DIR="${REMOTE_DIR:-/opt/x-wiki}"
SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=20)

ROOT="$(git rev-parse --show-toplevel)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

git -C "$ROOT" archive HEAD | tar -x -C "$TMP"

if command -v rsync >/dev/null 2>&1; then
  rsync -az --delete -e "ssh ${SSH_OPTS[*]}" "$TMP/" "$SERVER:$REMOTE_DIR/"
else
  tar -C "$TMP" -czf "$TMP.tar.gz" .
  scp "${SSH_OPTS[@]}" "$TMP.tar.gz" "$SERVER:/tmp/xwiki-update.tar.gz"
  ssh "${SSH_OPTS[@]}" "$SERVER" "tar -xzf /tmp/xwiki-update.tar.gz -C '$REMOTE_DIR' && rm -f /tmp/xwiki-update.tar.gz"
fi

ssh "${SSH_OPTS[@]}" "$SERVER" \
  "chown -R xwiki:xwiki '$REMOTE_DIR' && systemctl restart xwiki && sleep 2 && curl -fsS http://127.0.0.1:8080/api/health"
echo
echo "已更新：$(git -C "$ROOT" log -1 --format='%h %s')"
