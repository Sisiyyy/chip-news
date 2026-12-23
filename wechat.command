#!/bin/bash
# 芯闻速递：接入微信公众号（可选，默认不启用）。
# 用法：在访达里双击，用微信扫一次码，然后让窗口开着。关掉窗口就停止同步，随时可以再开。
set -euo pipefail
cd "$(dirname "$0")"

APP="$HOME/.chip-news/wechrss"
REPO="https://github.com/johamwon/wechrss.git"
COMMIT="d6e428ab41daba7230ec58abda2430e8abee6902"      # WechRss 4.3.0。固定在这个版本，它以后的改动不会自动进来
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
die() { printf '\n没有完成：%s\n' "$*" >&2; exit 1; }
ask() { local a=""; read -r -p "$1" a || true; printf '%s' "$a"; }

# ---------- 1. 说明并确认
say "把微信公众号接进芯闻速递（可选）"
cat <<'EOF'
做法：在这台电脑上另外运行一个开源工具 WechRss。你用微信扫码登录微信读书，
它取回公众号的文章目录，本站再从里面挑出芯片新闻。

请先看清楚再决定：
  · 这不是微信的官方接口，有账号风险。WechRss 以墨水屏阅读器的身份登录微信读书；
    2026 年 12 月 3 日起，微信读书对一批“通过非官方软件登录或使用”的账号限制登录 3 天。
    建议用不常用的微信号扫码，不要用主力号。
  · 腾讯起诉过抓取公众号内容、放到自己网站上展示的公司，并且胜诉。
    本站的网页上只有文章标题、自己写的中文摘要和原文链接，风险较低，但不是没有。
  · 网站上线后，这些内容会上传到你的公开仓库：公众号名称、芯片文章的标题、
    200 字以内的摘要、时间和链接。登录凭证只留在这台电脑的 ~/.chip-news 里。
EOF
[ "$(ask '输入 y 继续：')" = y ] || { echo "已取消，什么都没有改动。"; exit 0; }
if pgrep -f "web_app.py --host 127.0.0.1" >/dev/null; then die "已经有一个窗口在同步了，不用再开一个"; fi

# ---------- 2. Python
PY=""
for p in python3.13 python3.12 python3.14 python3.11 python3.10 python3; do
  if command -v "$p" >/dev/null && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then PY="$(command -v "$p")"; break; fi
done
[ -n "$PY" ] || die "需要 Python 3.10 或更高版本，请从 https://www.python.org/downloads/ 安装"

# ---------- 3. 安装 WechRss（只在第一次）
if [ "$(cat "$APP/ready" 2>/dev/null || true)" != "$COMMIT" ]; then
  say "第一次使用，正在下载并安装 WechRss"
  # 终端程序不会自动走系统代理。系统开着代理时沿用它，只用于下载
  PROXY="$(scutil --proxy | awk '$1=="HTTPSEnable"{on=$3} $1=="HTTPSProxy"{h=$3} $1=="HTTPSPort"{p=$3} END{if (on==1 && h!="") print "http://" h ":" p}')"
  export HTTPS_PROXY="${HTTPS_PROXY:-$PROXY}"
  mkdir -p "$APP/data"
  chmod 700 "$APP" "$APP/data"
  rm -rf "$APP/app" "$APP/venv"
  git init -q -b main "$APP/app"
  git -C "$APP/app" fetch -q --depth=1 "$REPO" "$COMMIT"
  git -C "$APP/app" checkout -q FETCH_HEAD
  "$PY" -m venv "$APP/venv"
  grep -v '^playwright' "$APP/app/requirements.txt" >"$APP/requirements.txt"      # 不装它附带的浏览器，只有识别个别链接时才用得到
  # 官网下载的 Python 没装证书时，pip 默认的证书校验会失败，改用 pip 自带的证书包
  CERT="$("$APP/venv/bin/python" -c 'from pip._vendor import certifi; print(certifi.where())' 2>/dev/null || true)"
  "$APP/venv/bin/python" -m pip install -q --disable-pip-version-check --only-binary :all: ${CERT:+--cert "$CERT"} -r "$APP/requirements.txt"
  echo "$COMMIT" >"$APP/ready"
fi

# ---------- 4. 启动。只监听本机，窗口关掉就一起退出
PORT="$("$PY" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
URL="http://127.0.0.1:$PORT"
WECHAT_MP_CSRF_TOKEN="$("$PY" -c 'import secrets; print(secrets.token_urlsafe(32))')"
export WECHAT_MP_CSRF_TOKEN WECHAT_MP_DATA="$APP/data" WECHAT_MP_QUIET=1
# 去掉代理变量，让它和浏览器一样按系统设置联网
(cd "$APP/app" && exec env -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY -u http_proxy -u https_proxy -u all_proxy "$APP/venv/bin/python" web_app.py --host 127.0.0.1 --port "$PORT") >"$APP/log.txt" 2>&1 &
PID=$!
trap 'kill "$PID" 2>/dev/null || true' EXIT
READY=""
for _ in $(seq 60); do
  if curl -fs --noproxy '*' -o /dev/null "$URL/api/sources"; then READY=1; break; fi
  kill -0 "$PID" 2>/dev/null || break
  sleep 0.5
done
[ -n "$READY" ] || die "WechRss 没有启动成功，日志在 $APP/log.txt"
"$PY" -m agent.wechat seed "$URL"
say "已打开 $URL"
cat <<'EOF'
  · 页面显示未登录时，点“微信扫码登录”，用手机微信扫码。
  · 已经放进一批芯片和科技类公众号。要增加，点“添加公众号”，粘贴该号任意一篇文章的链接。
  · 让这个窗口开着。电脑睡眠或关掉窗口时不同步，网站会注明公众号可能有遗漏。
EOF
open "$URL/settings#login"

# ---------- 5. 每分钟看一次有没有新文章；每个公众号每 6 小时才向微信读书取一次
LAST=""
while kill -0 "$PID" 2>/dev/null; do
  NOW="$("$PY" -m agent.wechat export "$APP/data" 2>>"$APP/log.txt" || echo "读取失败，稍后再试，详情在 $APP/log.txt")"
  if [ "$NOW" != "$LAST" ]; then printf '%s  %s\n' "$(date +%H:%M)" "$NOW"; LAST="$NOW"; fi
  if [ -s state/wechat.json ] && [ -d .git ] && git remote get-url origin >/dev/null 2>&1; then
    bash tools/state.sh wechat || { echo "上传没有成功，10 分钟后再试"; sleep 600; }
  fi
  sleep 60
done
die "WechRss 已退出，日志在 $APP/log.txt"
