#!/bin/bash
# 新闻库存放在远端的 data 分支：state.json、day/ 下的每日导读、reports/ 下的 GPU 研究报告和 reports.json。
# 该分支永远只有一个提交，仓库不会越来越大；存取过程不动工作区和主分支。
#   tools/state.sh restore   取回新闻库（分支不存在则从零开始）
#   tools/state.sh save      保存新闻库
#   tools/state.sh seed      仅当远端还没有 data 分支时保存一份
#   tools/state.sh wechat    上传公众号数据，由 wechat.command 调用；内容没变就不传。单独放在 wechat 分支，因为写它的是用户的电脑，不是云端
set -euo pipefail
cd "$(dirname "$0")/.."

# 分清“分支不存在”和“网络出错”：后者必须报错退出，否则会用空库盖掉已有的新闻库
exists() {     # 参数：分支名
  local rc=0
  git ls-remote --exit-code --heads origin "refs/heads/$1" >/dev/null || rc=$?
  case $rc in 0) return 0 ;; 2) return 1 ;; *) echo "连不上远端仓库，已停止" >&2; exit 1 ;; esac
}

restore() {
  mkdir -p state site/data/day site/data/reports
  if exists wechat; then
    git fetch -q --depth=1 origin wechat
    git show FETCH_HEAD:wechat.json > state/wechat.json.tmp
    mv state/wechat.json.tmp state/wechat.json
  fi
  if ! exists data; then echo "远端还没有 data 分支，从零开始"; return; fi
  git fetch -q --depth=1 origin data
  git show FETCH_HEAD:state.json > state/state.json.tmp
  mv state/state.json.tmp state/state.json
  local f
  git ls-tree --name-only FETCH_HEAD day/ reports/ reports.json | while IFS= read -r f; do
    git show "FETCH_HEAD:$f" > "site/data/$f"
  done
  echo "已取回新闻库：$(git log -1 --format=%s FETCH_HEAD)"
}

save() {
  [ -s state/state.json ] || { echo "没有 state/state.json，未保存" >&2; exit 1; }
  local tmp f blob tree commit
  tmp="$(mktemp -d)"
  export GIT_INDEX_FILE="$tmp/index"
  blob="$(git hash-object -w state/state.json)"
  git update-index --add --cacheinfo "100644,$blob,state.json"
  for f in site/data/day/*.json site/data/reports/*.md site/data/reports.json; do
    [ -e "$f" ] || continue
    blob="$(git hash-object -w "$f")"
    git update-index --add --cacheinfo "100644,$blob,${f#site/data/}"
  done
  tree="$(git write-tree)"
  commit="$(git commit-tree "$tree" -m "新闻库 $(date -u +%Y-%m-%dT%H:%MZ)")"
  unset GIT_INDEX_FILE
  rm -rf "$tmp"
  git push -q --force origin "$commit:refs/heads/data"
  echo "已保存新闻库"
}

wechat() {
  local blob commit
  blob="$(git hash-object -w state/wechat.json)"
  if [ "$(git rev-parse -q --verify refs/sent/wechat:wechat.json || true)" = "$blob" ]; then return; fi
  commit="$(git commit-tree "$(printf '100644 blob %s\twechat.json\n' "$blob" | git mktree)" -m "公众号 $(date -u +%Y-%m-%dT%H:%MZ)")"
  git push -q --force origin "$commit:refs/heads/wechat"
  git update-ref refs/sent/wechat "$commit"
  echo "已上传公众号数据，网站下次更新时会用到"
}

case "${1:-}" in
  restore) restore ;;
  save) save ;;
  seed) if exists data; then echo "远端已有新闻库，保留不动"; else save; fi ;;
  wechat) wechat ;;
  *) echo "用法：tools/state.sh restore|save|seed|wechat" >&2; exit 64 ;;
esac
