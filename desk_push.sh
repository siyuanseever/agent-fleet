#!/usr/bin/env bash
# desk_push.sh —— 往 desk 送待决事项，但**绝不打断用户正在做的选择**。
#
# 背景：主会话直接 tmux send-keys 到 desk 时，如果 desk 正开着选择框等人，
# 注入的文本会把那个框冲掉——人还没选，要选的东西就没了（真发生过）。
#
# 用法：
#   desk_push.sh send  <pane> <<'EOF'   # 送一条；desk 忙就自动排队
#   ...待决事项全文...
#   EOF
#   desk_push.sh drain <pane>           # desk 空了，放一条排队的进去
#   desk_push.sh list                   # 看排了几条
#
# 队列文件一行一条（JSON，正文在 text 字段），只追加/重写，不并发。

set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
Q="$DIR/data/desk_queue.ndjson"
mkdir -p "$DIR/data"
touch "$Q"

# 目标 pane 里跑的到底是不是 Claude？
#
# 为什么值得一道单独的校验：**送错 pane 是静默失败**。desk_busy() 靠 capture-pane
# 里的选择框特征行判断，而一个空 shell 里什么特征都没有 —— 于是判成「空闲」、
# 直接 inject，文本被 shell 当命令回车执行掉。队列不留痕、退出码 0、事项凭空消失。
# （真踩过：teammate 自报坐标报错了一位，往一个空 zsh 送了半天。）
#
# 判据是**只拒已知的 shell**，不是「必须长得像 claude」。反过来写会误拦：
# pane_current_command 对跑着的 Claude 实测是版本号（"2.1.220"），那个格式一变
# 正常投递就全挂了。宁可漏拦一个古怪的非 shell 进程，也不要拦住真的 desk ——
# 漏拦最多是回到今天的行为，误拦是把整条投递路断掉。
SHELLS="zsh bash fish sh dash ksh tcsh nu"

log_event() {  # $1 = 说明；写进 data/events.ndjson，失败不影响主流程
  python3 "$DIR/fleet.py" event --what "$1" --where "desk_push" >/dev/null 2>&1 || true
}

assert_claude_pane() {
  local pane="$1" cmd
  # 用 list-panes 查表，**不用 `display-message -t <pane>`**：后者对一个根本不存在的
  # pane 返回**退出码 0 加一行空输出**，不报错。照着它的退出码判存在性，坏坐标会
  # 一路放行到 send-keys 才炸 —— 也就是这道校验本来要拦的那件事。
  cmd="$(tmux list-panes -a -F '#{pane_id} #{pane_current_command}' 2>/dev/null \
         | awk -v p="$pane" '$1 == p { print $2; exit }')"
  if [ -z "$cmd" ]; then
    log_event "desk_push 拒投：pane ${pane} 不存在"
    echo "desk_push: pane ${pane} 不存在，没送。" >&2
    exit 3
  fi
  for s in $SHELLS; do
    if [ "$cmd" = "$s" ]; then
      # 变量一律用 ${} 界定：紧跟中文标点时，bash 会把那几个字节读进变量名，
      # 于是 set -u 报「未绑定的变量」—— 一条本该只是打印的路径反而把脚本崩了。
      log_event "desk_push 拒投：pane ${pane} 跑的是 ${cmd}，不是 Claude"
      echo "desk_push: pane ${pane} 里跑的是 ${cmd}，不是 Claude —— 没送。" >&2
      echo "           坐标只认 ~/.claude/teams/*/config.json 的 tmuxPaneId，" >&2
      echo "           别用 tmux display-message 自报（那拿到的是工具 shell 的 pane）。" >&2
      exit 3
    fi
  done
}

# desk 是不是正在等人选？看 pane 里有没有选择框的特征行。
desk_busy() {
  local pane="$1" snap
  snap="$(tmux capture-pane -t "$pane" -p 2>/dev/null || true)"
  # AskUserQuestion 选择框的固定页脚
  if grep -qE 'Enter to select|↑/↓ to navigate|Esc to cancel' <<<"$snap"; then
    return 0
  fi
  # 正在跑（还没弹框但在处理上一条），也别插队
  if grep -qE '^[✻✽✢·⏺●] .*\((esc to interrupt|[0-9]+m?s)' <<<"$snap"; then
    return 0
  fi
  return 1
}

enqueue() {
  python3 - "$Q" <<'PY'
import json, sys
q = sys.argv[1]
text = sys.stdin.read()
with open(q, "a", encoding="utf-8") as f:
    f.write(json.dumps({"text": text}, ensure_ascii=False) + "\n")
PY
}

pop_one() {
  python3 - "$Q" <<'PY'
import json, sys, os
q = sys.argv[1]
lines = [l for l in open(q, encoding="utf-8").read().splitlines() if l.strip()]
if not lines:
    sys.exit(3)
first, rest = lines[0], lines[1:]
tmp = q + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    f.write("\n".join(rest) + ("\n" if rest else ""))
os.replace(tmp, q)
sys.stdout.write(json.loads(first)["text"])
PY
}

# 真正注入：文字 → 停 0.4s → 回车（不停顿的话长文本回车会先到，任务卡输入框里）
inject() {
  local pane="$1" text="$2"
  tmux send-keys -t "$pane" -l "$text"
  sleep 0.4
  tmux send-keys -t "$pane" Enter
}

case "${1:-}" in
  send)
    pane="${2:?用法: desk_push.sh send <pane>}"
    # 先验坐标再读 stdin：坐标不对就该在读到正文之前退出，免得把正文吞了还没送出去。
    assert_claude_pane "$pane"
    text="$(cat)"
    if desk_busy "$pane"; then
      printf '%s' "$text" | enqueue
      echo "desk 正在等人选择，已排队（当前队列 $(wc -l < "$Q" | tr -d ' ') 条）"
    else
      inject "$pane" "$text"
      echo "已送进 desk"
    fi
    ;;
  drain)
    pane="${2:?用法: desk_push.sh drain <pane>}"
    # drain 更要验：它会把队列里的条目 pop 出来。坐标不对就是「从队列里取出、
    # 送进空 shell、两边都没了」—— 比 send 送错还糟，send 至少正文还在调用方手里。
    assert_claude_pane "$pane"
    if desk_busy "$pane"; then
      echo "desk 还在忙，不放"; exit 0
    fi
    if text="$(pop_one)"; then
      inject "$pane" "$text"
      echo "放了一条进 desk（剩 $(wc -l < "$Q" | tr -d ' ') 条）"
    else
      echo "队列是空的"
    fi
    ;;
  list)
    n=$(wc -l < "$Q" | tr -d ' ')
    echo "队列 $n 条"
    [ "$n" -gt 0 ] && python3 -c "
import json,sys
for i,l in enumerate(open('$Q',encoding='utf-8'),1):
    l=l.strip()
    if l: print(f'  {i}.', json.loads(l)['text'][:80].replace(chr(10),' '), '…')
"
    ;;
  *)
    echo "用法: desk_push.sh {send|drain} <pane> | list" >&2; exit 2 ;;
esac
