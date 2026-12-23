#!/bin/bash
# 芯闻速递：把网站放到 GitHub Pages，并开启自动更新。
# 用法：在访达里双击，或在终端运行 bash deploy.command [仓库名]。可以重复运行，已完成的步骤会跳过。
set -euo pipefail
cd "$(dirname "$0")"

NAME="${1:-chip-news}"
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
die() { printf '\n没有完成：%s\n' "$*" >&2; exit 1; }
ask() { local a=""; read -r -p "$1" a || true; printf '%s' "$a"; }

[[ "$NAME" =~ ^[A-Za-z0-9._-]+$ ]] || die "仓库名只能用英文字母、数字、点、横线和下划线"

# 终端程序不会自动走系统代理。系统开着代理时沿用它，只对本脚本有效
if [ -z "${HTTPS_PROXY:-}${https_proxy:-}" ] && command -v scutil >/dev/null; then
  PROXY="$(scutil --proxy | awk '$1=="HTTPSEnable"{on=$3} $1=="HTTPSProxy"{h=$3} $1=="HTTPSPort"{p=$3} END{if (on==1 && h!="") print "http://" h ":" p}')"
  if [ -n "$PROXY" ]; then export HTTP_PROXY="$PROXY" HTTPS_PROXY="$PROXY" http_proxy="$PROXY" https_proxy="$PROXY"; fi
fi

# ---------- 1. GitHub 命令行工具
GH="$(command -v gh || true)"
if [ -z "$GH" ]; then
  command -v brew >/dev/null || die "请先从 https://cli.github.com 安装 gh，再运行本脚本"
  [ "$(ask '需要用 Homebrew 安装 GitHub 官方命令行工具 gh，输入 y 同意：')" = y ] || die "没有安装 gh"
  brew install gh
  GH="$(command -v gh)"
fi

# ---------- 2. 登录
if ! "$GH" auth status --hostname github.com >/dev/null 2>&1; then
  say "登录 GitHub：浏览器会自动打开，把下面显示的代码填进去"
  "$GH" auth login --hostname github.com --git-protocol https --web --scopes workflow
elif ! "$GH" auth status --hostname github.com 2>&1 | grep -q "workflow"; then
  say "需要补一项权限，才能上传定时任务"
  "$GH" auth refresh --hostname github.com --scopes workflow
fi
LOGIN="$("$GH" api user --jq .login)"
ID="$("$GH" api user --jq .id)"
REPO="$LOGIN/$NAME"

# ---------- 3. 说明并确认
say "接下来会做这些事"
cat <<EOF
  · 在 GitHub 账号 $LOGIN 下建立公开仓库 ${NAME}（免费账号的 Pages 只支持公开仓库）
  · 上传代码，以及现有的新闻库（标题、链接、200 字以内的原文摘录和中文稿，不含密钥）
  · 开通网站，并每 2 小时自动更新一次
  提交记录使用 GitHub 的匿名邮箱，不会显示你的真实邮箱。
EOF
[ "$(ask '输入 y 开始：')" = y ] || { echo "已取消，什么都没有改动。"; exit 0; }

# ---------- 4. 本地提交（身份和登录方式只写在本项目里，不改全局 git 配置）
[ -d .git ] || git init -q -b main
git config user.name "$LOGIN"
git config user.email "$ID+$LOGIN@users.noreply.github.com"
git config --replace-all credential.https://github.com.helper ""
git config --add credential.https://github.com.helper "!\"$GH\" auth git-credential"
git add -A
git diff --cached --quiet || git commit -q -m "芯闻速递：全球芯片与 GPU 新闻" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"

# ---------- 5. 仓库
if ! "$GH" repo view "$REPO" >/dev/null 2>&1; then
  "$GH" repo create "$REPO" --public --description "芯闻速递：全球芯片与 GPU 新闻，自动更新"
fi
git remote get-url origin >/dev/null 2>&1 || git remote add origin "https://github.com/$REPO.git"

# ---------- 6. 模型凭证
KEYS="$("$GH" secret list --repo "$REPO" --json name --jq '.[].name' || true)"
if ! grep -qE '^(ANTHROPIC_API_KEY|CLAUDE_CODE_OAUTH_TOKEN)$' <<<"$KEYS"; then
  say "网站用什么来写中文稿？"
  cat <<'EOF'
  1  Anthropic API 密钥：按用量付费。官方建议公开服务用这种方式。
     在 https://platform.claude.com/settings/keys 新建，建议同时设置每月花费上限。
  2  你的 Claude 订阅：不另外付费，但会占用你平时的使用额度。
  3  先不设置：网站照常更新，新报道只显示原文标题。以后再运行本脚本即可补上。
EOF
  case "$(ask '输入 1、2 或 3：')" in
    1) "$GH" secret set ANTHROPIC_API_KEY --repo "$REPO" ;;
    2) BIN="$(python3 -c 'from agent.llm import find_cli; print(find_cli() or "")')"
       [ -n "$BIN" ] || die "没有找到 Claude Code，请先安装或更新"
       echo "浏览器会打开授权页。同意后，终端里会显示一串 Token，复制它，粘贴到随后的提示里。"
       "$BIN" setup-token
       "$GH" secret set CLAUDE_CODE_OAUTH_TOKEN --repo "$REPO" ;;
    *) echo "已跳过。" ;;
  esac
fi

# ---------- 7. X（可选）
if ! grep -qx X_BEARER_TOKEN <<<"$KEYS"; then
  say "要接入 X（推特）吗？可选，直接按回车就跳过"
  cat <<'EOF'
  X 官方接口按条收费，每条约 0.005 美元。网站每天最多读 200 条，也就是每天最多约 1 美元。
  需要先在 https://console.x.com 建一个应用并充值，拿到 Bearer Token，步骤见 README.md。以后再运行本脚本也能补上。
EOF
  if [ "$(ask '已经有 Bearer Token 就输入 y：')" = y ]; then "$GH" secret set X_BEARER_TOKEN --repo "$REPO"; else echo "已跳过。"; fi
fi

# ---------- 8. 上传并开通网站
say "上传代码和新闻库"
git push -u origin main
if [ -s state/state.json ]; then bash tools/state.sh seed; fi
"$GH" api --method POST "repos/$REPO/pages" -f build_type=workflow >/dev/null 2>&1 ||
  "$GH" api --method PUT "repos/$REPO/pages" -f build_type=workflow >/dev/null ||
  die "网站没有开通。请在仓库的 Settings → Pages 里把 Source 选为 GitHub Actions，再运行一次"
URL="$("$GH" api "repos/$REPO/pages" --jq .html_url)"

# ---------- 9. 跑第一轮
say "开始第一次更新，通常几分钟"
OK=""
for _ in 1 2 3 4 5 6; do        # 刚上传的工作流要过几秒才会被识别
  if "$GH" workflow run update.yml --repo "$REPO" 2>/dev/null; then OK=1; break; fi
  sleep 5
done
[ -n "$OK" ] || die "没能启动更新，请到 https://github.com/$REPO/actions 手动点 Run workflow"
sleep 6
RUN="$("$GH" run list --repo "$REPO" --workflow update.yml --limit 1 --json databaseId --jq '.[0].databaseId')"
"$GH" run watch "$RUN" --repo "$REPO" --exit-status >/dev/null ||
  die "这一轮更新出错，日志在 https://github.com/$REPO/actions"

say "完成，网址是 $URL"
echo "以后每 2 小时自动更新，电脑关机也不影响。"
command -v open >/dev/null && open "$URL" || true
