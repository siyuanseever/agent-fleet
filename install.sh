#!/bin/bash
# install.sh —— 在一台新机器上把这套东西装起来。
#
# 设计原则，每条都是为了让「别人 clone 完能直接用」：
#
#   1. **幂等**。跑第二遍不会加重复的 hook、不会覆盖你已有的配置。
#   2. **先备份再改**。碰 ~/.claude/settings.json 之前一定留一份带时间戳的。
#   3. **缺什么跳什么，不硬失败**。没装钉钉 CLI 就只装会话侧那半，
#      而不是整个脚本退出 —— 大多数人根本用不到钉钉那半。
#   4. **每一步都说清楚干了什么、怎么撤**。装完打印一份卸载清单。
#
# 用法：
#   ./install.sh              # 装（会问几个 y/n）
#   ./install.sh --yes        # 全默认，不问
#   ./install.sh --dry-run    # 只说要干什么，不动任何文件
#   ./install.sh --uninstall  # 撤掉本脚本装的东西

set -uo pipefail
cd "$(dirname "$0")"
BASE="$PWD"
SETTINGS="$HOME/.claude/settings.json"
STAMP="$(date '+%Y%m%d-%H%M%S')"

YES=0; DRY=0; UNINST=0
for a in "$@"; do
  case "$a" in
    --yes|-y)    YES=1 ;;
    --dry-run|-n) DRY=1 ;;
    --uninstall) UNINST=1 ;;
    -h|--help)   sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "不认识的参数：$a"; exit 2 ;;
  esac
done

say()  { printf '%s\n' "$*"; }
step() { printf '\n\033[1m▸ %s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
skip() { printf '  \033[2m–\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }

ask() {  # $1=问题，默认 y
  [ "$YES" = 1 ] && return 0
  [ "$DRY" = 1 ] && return 1
  local r; read -r -p "  $1 [Y/n] " r </dev/tty || r=""
  [ -z "$r" ] || [ "$r" = y ] || [ "$r" = Y ]
}

run() {  # dry-run 时只打印
  if [ "$DRY" = 1 ]; then printf '  \033[2m(dry) %s\033[0m\n' "$*"; else "$@"; fi
}

# ---------------------------------------------------------------- settings.json
#
# 用 python3 而不是 jq：jq 不是 macOS 自带的，而 python3 是这套东西的硬依赖，
# 反正都得有。改法是「读 → 改内存里的 dict → 原子替换」，
# 任何一步失败都不落盘，不会留下半个 settings.json 把 Claude Code 弄坏。

settings_patch() {  # $1 = python 片段，操作名为 d 的 dict
  python3 - "$SETTINGS" "$1" <<'PY'
import json, os, sys
path, snippet = sys.argv[1], sys.argv[2]
os.makedirs(os.path.dirname(path), exist_ok=True)
try:
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
except FileNotFoundError:
    d = {}
except json.JSONDecodeError as e:
    print(f"FATAL 现有 settings.json 不是合法 JSON（{e}），先自己修好再跑", file=sys.stderr)
    sys.exit(1)

changed = False
def mark():
    global changed
    changed = True

exec(snippet)                      # 片段里改 d，改了就调 mark()

if changed:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)          # 原子替换
    print("CHANGED")
else:
    print("NOCHANGE")
PY
}

backup_settings() {
  [ -f "$SETTINGS" ] || return 0
  local b="$SETTINGS.bak-$STAMP"
  run cp "$SETTINGS" "$b" && ok "已备份 $b"
}

# ---------------------------------------------------------------- 卸载
if [ "$UNINST" = 1 ]; then
  step "撤掉 board 守护"
  run ./run.sh board-uninstall
  step "从 settings.json 摘掉本仓库的 hook"
  backup_settings
  out=$(settings_patch "
base = ${BASE@Q}
for ev in ('Stop', 'Notification'):
    groups = (d.get('hooks') or {}).get(ev) or []
    keep = [g for g in groups
            if not any(base in (h.get('command') or '')
                       for h in (g.get('hooks') or []))]
    if len(keep) != len(groups):
        d['hooks'][ev] = keep
        mark()
    if d.get('hooks', {}).get(ev) == []:
        d['hooks'].pop(ev, None)
")
  [ "$out" = CHANGED ] && ok "已摘掉" || skip "settings.json 里没有本仓库的 hook"
  say ""
  say "没有动的：config.json、data/、CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS 这个开关。"
  say "开关要关自己去 settings.json 的 env 里删。"
  exit 0
fi

# ---------------------------------------------------------------- 0. 依赖
step "检查依赖"
command -v python3 >/dev/null || { echo "  ✗ 没有 python3，先装它"; exit 1; }
ok "python3 $(python3 -V 2>&1 | awk '{print $2}')"
if command -v tmux >/dev/null; then
  ok "tmux $(tmux -V | awk '{print $2}')"
else
  warn "没有 tmux。分屏模式和唤醒都要它；board 本身不需要，可以先跳过。"
fi
if command -v claude >/dev/null; then
  ok "claude $(claude --version 2>/dev/null | awk '{print $1}')"
else
  warn "PATH 里没有 claude，装完记得确认。"
fi

# 会话状态的真相由 claude-tmux-sessions 维护，本仓库只读它。
STATUS="$HOME/.claude/tmux-claude-status.json"
if [ -f "$STATUS" ]; then
  ok "会话状态文件在（claude-tmux-sessions 已装）"
else
  warn "缺 ~/.claude/tmux-claude-status.json —— fleet 认不出任何会话。"
  say  "     装它：git clone https://github.com/threedaycat/claude-tmux-sessions"
  say  "           cd claude-tmux-sessions && ./install.sh"
fi

# 钉钉那半是可选的
if command -v dws >/dev/null; then
  ok "dws 在，钉钉那半可以装"
  HAS_DWS=1
else
  skip "没有 dws，跳过钉钉那半（采集/手机遥控）。只装会话侧 + board。"
  HAS_DWS=0
fi

# ---------------------------------------------------------------- 1. config.json
step "本机配置"
if [ -f config.json ]; then
  skip "config.json 已存在，不动它"
else
  run cp config.example.json config.json
  ok "已从模板生成 config.json —— 记得填 fleet.projects 和 fleet.roles"
fi

# ---------------------------------------------------------------- 2. Agent Teams
step "官方 Agent Teams（doctor / desk 这些 teammate 靠它起）"
say  "  它默认关闭，是实验性功能。开了之后 teammate 各有独立 context，"
warn "token 消耗按 teammate 数量线性叠加 —— 额度紧就先别开。"
if ask "开启 CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS？"; then
  backup_settings
  out=$(settings_patch "
env = d.setdefault('env', {})
if env.get('CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS') != '1':
    env['CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS'] = '1'
    mark()
# 分屏：装了 tmux 就让它在 tmux 里分屏，否则保持官方默认的 in-process。
# 不写死 'tmux' —— 那台机器没有 tmux 时会报错而不是优雅退化。
if 'teammateMode' not in d:
    d['teammateMode'] = 'auto'
    mark()
")
  if [ "$out" = CHANGED ]; then ok "已开启（teammateMode=auto）"; else skip "本来就开着"; fi
else
  skip "没开。想开：在 settings.json 的 env 里加 CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1"
fi

# ---------------------------------------------------------------- 3. hook
step "心跳 hook（board 的「最后一句」和事件日志靠它）"
say  "  会**追加**一组 Stop hook，不动你已有的任何 hook。"
if ask "装心跳 hook？"; then
  backup_settings
  out=$(settings_patch "
base = ${BASE@Q}
cmd = 'python3 ' + base + '/fleet.py beat >/dev/null 2>&1 || true'
stop = d.setdefault('hooks', {}).setdefault('Stop', [])
if not any(cmd in (h.get('command') or '')
           for g in stop for h in (g.get('hooks') or [])):
    stop.append({'matcher': '',
                 'hooks': [{'type': 'command', 'command': cmd, 'timeout': 15}]})
    mark()
")
  if [ "$out" = CHANGED ]; then ok "已追加"; else skip "已经装过了"; fi
else
  skip "没装。board 的「最后一句」会一直是空的。"
fi

if [ "$HAS_DWS" = 1 ]; then
  step "钉钉投递 hook（dtcc）"
  if ask "装 dtcc 的 Stop/Notification hook？"; then
    backup_settings
    out=$(settings_patch "
base = ${BASE@Q}
pairs = [('Stop', 'dtcc.py hook-stop', 640), ('Notification', 'dtcc.py hook-notify', 30)]
for ev, sub, to in pairs:
    cmd = 'python3 ' + base + '/' + sub
    arr = d.setdefault('hooks', {}).setdefault(ev, [])
    if not any(cmd in (h.get('command') or '')
               for g in arr for h in (g.get('hooks') or [])):
        arr.append({'matcher': '',
                    'hooks': [{'type': 'command', 'command': cmd, 'timeout': to}]})
        mark()
")
    if [ "$out" = CHANGED ]; then ok "已追加"; else skip "已经装过了"; fi
  fi
fi

# ---------------------------------------------------------------- 4. board
step "board 守护（launchd，开机自启）"
if ask "装 board？"; then
  run ./run.sh board-install 10
else
  skip "没装。手动跑：python3 board_html.py --open"
fi

# ---------------------------------------------------------------- 5. picker 接线
step "picker 外部条目（把未认领任务混进会话列表）"
RC="$HOME/.zshrc"; [ -n "${BASH_VERSION:-}" ] && [ -f "$HOME/.bashrc" ] && RC="$HOME/.bashrc"
LINE="export CLAUDE_TMUX_EXTRA_CMD=\"$BASE/picker_items.py\""
if grep -q "CLAUDE_TMUX_EXTRA_CMD" "$RC" 2>/dev/null; then
  skip "$RC 里已经配过了"
elif ask "往 $RC 加一行接线？"; then
  run bash -c "printf '\n# agent-fleet：给 claude-tmux-sessions 的 picker 供附加条目\n%s\n' \"$LINE\" >> \"$RC\""
  run chmod +x "$BASE/picker_items.py"
  ok "已加。新开一个终端才生效。"
else
  skip "没加。想手动配：$LINE"
fi

# ---------------------------------------------------------------- 收尾
step "装完了"
say ""
say "看一眼：  python3 fleet.py list"
say "          python3 agentteams.py        # 有没有活动编队"
say "          open $BASE/data/board/index.html"
say "          ./run.sh status"
say ""
say "起编队：在主会话里说「起 doctor 和 desk 两个 teammate」，"
say "        名字要和 config.json 的 fleet.roles 对上，board 才认得出角色。"
say "        完整说明和实测坑（坐标不能自报、显示名的来源、任务表的删除行为）"
say "        看 $BASE/TEAMS.md"
say ""
say "撤掉：    ./install.sh --uninstall"
say "          备份在 $SETTINGS.bak-*"
[ "$DRY" = 1 ] && say "" && say "（这次是 --dry-run，什么都没改）"
