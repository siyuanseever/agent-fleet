# picker 扩充成 fleet board —— 实现方案

> 状态：**未动工，等一个前置验证**（见 §0）。2026-08-01 由一个只读设计 agent 产出。
>
> 跟 `PICKER-PLAN.md` 的关系：那份讲的是「agent-fleet 通过 `$CLAUDE_TMUX_EXTRA_CMD`
> 往 picker 里塞条目」，红线也在那边。这份讲的是**另一件事**：把官方 Agent Teams
> 的编队视图做进 picker 本体。两者不冲突，分工见 §6。

---

## 0. 动工前必须先验证的一条

**teammate 的 pane 会不会进 `~/.claude/tmux-claude-status.json`？**

那份文件靠 `UserPromptSubmit / Stop / Notification / SessionEnd` 四个 hook 写
（`claude-tmux-sessions/install.sh:51-58`）。如果 teammate 的子会话不触发用户级
hook，它的 pane 就根本不在状态文件里，**也就没有行可以注解** —— §1 那套行格式的
价值直接归零，只剩编队区块两行。

验证方法（成本很低）：

```bash
CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1 claude --settings '{"teammateMode":"tmux"}'
# 起一个两人团队，然后在别的窗口：
python3 -c "
import json,os
d=json.load(open(os.path.expanduser('~/.claude/tmux-claude-status.json')))
print(json.dumps(d, ensure_ascii=False, indent=2)[:3000])
"
```

- **多出了 teammate 条目** → 走 A 方案（§1–§5，改 picker 本体约 300 行 / 7 个文件）
- **没多出来** → 走 B 方案（§8，**对 picker 本体改动量为 0**）

顺带验证 §7 里 1–4 条的其余假设，都靠同一次试用。

### 顺手要修的既有 bug

`board_html.py:144 member_state()` 找的是 `m["sessionId"] / ["session_id"] / ["sid"]`，
但 `agentteams.py:75 members()` 只产出 `{name, agent_id, type, is_lead}`，`snapshot()`
之后也只加了 `inbox` / `doing`。**这三个键永远不存在，`member_state` 恒返回 `{}`，
board 上每个成员都显示「状态未知」。** 修法就是让 `members()` 把 session/pane id
透出来 —— 正好是本方案第一步要做的事。

### 一处前提纠正

picker **不依赖 jq**。`install.sh:12` 只检查 `tmux fzf python3`，`grep -rn jq bin/
hooks/ install.sh` 无命中。本方案只用 bash + python3 stdlib，不新增依赖。
本机 fzf 0.74.1 / tmux 3.7b。

---

## 1. 信息设计

### 1.1 核心决定：角色标签是**窗口名列的前缀**，不是新列

这决定了「没开 Agent Teams 的人完全无感」能不能成立。加一列固定宽度的角色列，
那么只要机器上存在一个 team，**所有**行（包括跟编队无关的会话）都得多吐 5 个空格
保持对齐，整张表的观感就变了。

做成前缀之后：**只有编队成员那几行变化，其余行逐字节不变**。而窗口名列本来就从
固定 x 起排，角色标签作为它的头 4 格天然纵向对齐，白拿一条可扫描的竖带。

### 1.2 行格式（真实字符，按 `NAME_W=24 / AGE_W=17` 实算对齐）

```
▾ $1 AGI              ✓ 1
    1  ✓ READ  ✳ agi-docs              167.5小时前      ~/study/agi
▾ 编队 session-4f2a       中枢 1 · 队员 3 · 待领 2 · 挡住 1 · 信箱 3
       1 个成员没有 pane(docs-writer) · 完成 8 · f 只看编队
▾ $6 workOS           ✔ 1  ▶ 2
    2  ▶ RUN   中枢 ✳ team-lead        已运行 4分钟     3 人在做 · 待领 2
    3  ▶ RUN   干活 ✳ 修复类型错误     已运行 12分钟    #5 Fixing pyright type errors
    4  ⏸ WAIT  干活 ✳ auth-middleware  等确认 2分钟     #7 Rewriting token refresh
    5  ✔ DONE  提醒 ✳ reviewer         完成 3分钟前     ✉3 · 没有认领的任务
    6  ✓ READ  ✳ tmux                  2.1小时前        ~/work/agent-fleet
▾ $4 myself$          ✔ 1
    7  ✔ DONE  ✳ complexity            完成 142.9小时前 ~/work/agent/demo/.claude/wo..
```

### 1.3 每个决定的理由

**「是成员 vs 是普通会话」——靠窗口名列头部有没有 2 个汉字。**
行 6（`✳ tmux`）和行 3（`干活 ✳ …`）在同一 x 起排，一个直接是 `✳`，一个先是青色的
`干活`。颜色再兜一层：角色标签用青色系（lead 粗青，队员暗青），跟状态列已占的
红/绿/黄/蓝错开 —— 青色在这张表里已经是「结构」的意思（会话头就是 `1;36`）。

**「中枢 / 提醒 / 干活」——只有「中枢」是官方能给的。**
官方 `config.json` 里只有 `agentType == "team-lead"` 这一个硬信息；teammate 的
`agentType` 是 lead 起它时点的类型名（`code-reviewer`），甚至可能缺失。
「提醒 vs 干活」是 `config.json` 里 `fleet.roles` 的**编辑判断，不是官方数据**。所以：

- picker 本体默认只给 `中枢` / `队员`
- 加一个通用 seam **`$CLAUDE_TMUX_TEAM_LABELS`** → 指向一个 JSON
  `{"<成员名>": "干活"}`，picker 读到就覆盖标签（clip 到 4 格）。
  agent-fleet 侧从自己的 `config.json` 生成它，`提醒`/`干活` 就出来了，
  而 **picker 代码里一个字都不知道它们是什么**。跟 `$CLAUDE_TMUX_EXTRA_CMD` 同哲学。

**「他此刻在做哪条任务」——占掉 cwd 的位置，不新增列。**
最后一段是整张表**唯一不需要对齐的散排字段**，所有变长的东西只能放这。对编队成员
来说 cwd 是最没信息量的一格（同团队多半同一个 worktree），而 `activeForm`（官方给
的现在进行时）正好是答案。**没有 active task 时自动退回显示 cwd** —— 不留空位。

**「信箱积了几条」——不给它列，塞进散排段最前面。**
信箱积压是**异常**（teammate 停了、没人收），不是常规指标。给异常留一个 95% 时间
是空的固定列，是拿每行宽度买一个偶发事件。`✉` 已验证是 Neutral 宽度（1 格），不会
像 `◆/◇/▶` 那样在 CJK 终端变双宽 —— 所以**本方案不用菱形**，角色一律用汉字。

**编队区块排在 extra rows 之下、会话列表之上。**
`list-rows.sh:47-57` 先吐 provider 的 extra，再进 python 出会话。extra 是「等你处理
的事」，编队区块是「谁在场」——是上下文不是待办。整块只在有 team 时存在。

**编队区块两行的分工。** 第一行是花名册规模 + 待领/挡住（唯一「没有任何人在管」的
两类）；第二行专门讲**关联不上 pane 的成员** —— 这是 picker 结构上够不着、又必须说
出来的东西。宁可用一行字讲清楚，也不要伪造一个跳不过去的行。

---

## 2. 代码落点

### 2.1 必须改 picker 本体

| # | 文件 | 改动 | 意图 | 约行数 |
|---|---|---|---|---|
| A | `bin/agent_teams.py`（新建） | 官方 Agent Teams 只读解析器 | picker 是可分享仓库，不能 import agent-fleet。**文件名必须用下划线**（要被 import）。只做 picker 要的那块：`team_names / members / inbox_depth / tasks / active_task_of / pane_of_member`，不搬 `task_stats` 那些 board 才用的 | ~120 |
| B | `bin/list-rows.sh` | heredoc 里加 team 查询 + 成员行注解 + 编队区块；`f` 过滤读 `CLAUDE_TMUX_FLEET_ONLY_FILE`；`python3 - "$STATUS_FILE" "$BIN_DIR"` 多传一个 argv 好 `sys.path.insert` | 行数据唯一产地。**不新起进程**，全在现有那个 python 里 | ~70 |
| C | `bin/session-digest.py` | `--pane` 模式在状态条上方多印 ≤4 行编队块；新增 `--team <name>` 模式；会话模式尾部追加花名册卡 | 预览的活全塞进这个**已经在跑的**进程。另起 `team-digest.py` 会让每次光标停留多 ~40ms | ~90 |
| D | `bin/skip-header.sh` | 加 `TEAM_POS` / `is_team()`（并入 `is_stop` 的 pane 分支）；加 `fleet` 分支（翻 `FLEET_FILE` + `reload_keeping_place before`）；`PANE_HEADER` 改成读环境变量 | 让编队区块头能被选中/预览；`f` 走跟 `a` 一模一样的机器 | ~30 |
| E | `bin/claude-tmux-picker.sh` | `FLEET_FILE` mktemp/export/trap（照抄 39-42 行的 `SHOW_ALL_FILE`）；`--bind f:transform:...`；Enter 路由加 `team` 分支；`PANE_HEADER` 计算后 export | 键位与跳转 | ~25 |
| F | `bin/preview-row.sh` | `kind == "team"` → `session-digest.py --team "$item_id"` | | ~6 |
| G | `DESIGN.md` / `README*.md` | 新增「Agent Teams 视图」一节；`f` 写进键位表 | | ~60 |

**新行的字段布局**（沿用 6 列契约，只加一个新的 `$5` 值）：

```
编队区块头   display \t (空) \t <team> \t (空) \t team \t <team>
编队区块次行 display \t (空) \t (空)   \t  -   \t (空) \t (空)
```

- `$5 == "team"` 是新标记。`HEADER_POS` 判据是 `$2=="" && $4=="" && $5==""`，所以它
  自动不算会话头；`PANE_POS` 是 `$2!=""`，也不算 pane。**必须显式加 `TEAM_POS`**，
  否则它是一行谁都停不上去的死行。
- `$3` 放 team 名，是为了让 `skip-header.sh:110` 那条 reload 定位的 awk 分支
  （`$2=="" && $4=="" && p=="" && $3==s`）在 `f`/`ctrl-x` reload 之后还能找回光标。
  `$3` 在 Enter 路径上不会被误用 —— `claude-tmux-picker.sh:158` 先按 `$5` 分流。
- 次行用 `$4 == "-"`，跟 `⋯ 收起 N 个` 完全同型：三个位置集都不收。
- **两种新行都不给行号**（`$4` 空或 `-`），沿用「行号绝不能因为别的东西出现/消失而
  变」这条既有铁律。数字直跳够不着它们，`j/k` 和 `/` 够得着。

**`f` 过滤的行号语义**：跟 `a` 一样，**先编号再过滤**。上例中编队成员在 `f` 之后
仍是 3/4/5，不重排。

### 2.2 留在 agent-fleet 侧

- `picker_items.py` 全部 `[@] / [!] / [Q]` 行及其 preview/action
- 生成 `$CLAUDE_TMUX_TEAM_LABELS` 那个 JSON（从 `config.json` 的 `fleet.roles` 导出
  `{name: label}`）—— 在 `run.sh` 里顺手写，或 `picker_items.py list` 时顺带刷新
- `board_html.py` 不动（但修 §0 那个 `member_state` 恒空的 bug，字段名探测跟 picker
  侧 A 用同一套）

---

## 3. 预览窗

**选中编队成员的 pane 行**（`session-digest.py --pane` 上方多印，硬性 ≤4 行）：

```
编队 session-4f2a · 干活 auth-agent · 类型 general-purpose
在做 #7 Rewriting token refresh
     等 #5 完成 · 它完成后解开 #9
信箱 3 条未读
────────────────────────────────────────────────
▶ RUN  sonnet-4-5 · ▓▓▓░░░ 42% (84k) · 已运行 12分钟  ~/work/api
────────────────────────────────────────────────
<现有的 capture-pane 实时画面>
```

`等 #N` / `信箱` 两行没内容时整行不出现（空栏位比没有更吵）。

**选中编队区块头**（`--team`，这才是真正的 fleet board —— 没有实时画面抢地方）：

```
编队 session-4f2a
中枢  team-lead      ▶ 在跑 4分钟     %51
干活  auth-agent     ▶ 在跑 12分钟    %52   #7 Rewriting token refresh
提醒  reviewer       ✔ 完成 3分钟前   %53   ✉3
干活  docs-writer    —  没有对应 pane        ✉1
────────────────────────────────────
共享任务表(未完成 4)
 待领  ——          Add integration tests
 挡住  ——          Wire up rate limiter      等 #5
 在做  auth-agent   Rewriting token refresh
```

「没有对应 pane」的成员**只在这里出现**，因为它不是跳转目标。这是本方案对
「picker 是跳转列表」这条底线的让步点：够不着的东西不给行，给一行说明 + 预览里
的完整交代。

**会话模式（`h`）**：现有的 per-pane 卡片之后追加同样一张花名册卡。会话模式预览本来
就没有长画面，是放整块 board 最合适的地方。

⚠️ `--preview-window` 带 `follow`（`claude-tmux-picker.sh:95`），预览会滚到底 ——
pane 模式下顶上这几行**可能一眼看不到**。但这是既有行为（现在那条 statusline bar
同样在上面），不是本方案引入的。未交互验证，见 §7.5。

---

## 4. 按键

**要一个，选 `f`。**

已占用：`j k h l a p t q / 0-9 esc ctrl-x` + 四个方向键 + Enter。`f` 未占用；且因为
fzf 起在 `--disabled --no-input` 下，没绑的字母是死键，不存在跟 fzf 内建冲突。

行为：`f` 在「全部 / 只看编队」之间切。只看编队 = 编队区块 + 至少含一名成员的会话 +
那些会话里的成员 pane。实现完全照抄 `a`：per-instance 的 `FLEET_FILE`，
`remember_cursor` → 翻状态 → `reload_keeping_place before`（`skip-header.sh:175-186`）。

**没有 team 时 `f` 返回 `ignore`**（跟今天任何未绑字母一致），且 header 里不出现
`f 编队`。为此 `PANE_HEADER` 要从写死的字面量（现在 `claude-tmux-picker.sh:92` 和
`skip-header.sh:37` **各写了一份**）改成 picker 算好后 export、skip-header 读环境变量
带默认值。顺手消掉一处已存在的重复字面量。

---

## 5. 退化路径

判据只有一个：`os.path.isdir("~/.claude/teams")` —— 跟 `agentteams.py:62 team_names()`
口径一致，**只认 `teams/`，不认 `tasks/`**（`tasks/` 会给任何用过任务表的会话留残骸，
本机就有 6 个 7 月的）。

| 场景 | 走哪条分支 | 用户看到 |
|---|---|---|
| 没有 `teams/` 目录（绝大多数人） | `list-rows.sh` 一次 `isdir` 为假 → 不 import `agent_teams`，`members_by_sid = {}`；`session-digest.py` 同样一次 `isdir`；`TEAM_POS` 是空串 `,,`；`f` → `ignore`；header 无 `f` | **输出逐字节不变。零新进程、零新文件读，代价是一次 `stat`** |
| 有 `teams/` 但成员一个都关联不上 pane | 编队区块照出，第二行写「N 个成员没有 pane(...)」 | 一个 2 行的编队摘要，无报错 |
| JSON 写了一半或坏了 | `_load` 一律吞异常返回默认值（照搬 `agentteams.py:44`） | 当成没有这块，不崩 |
| 有 team 但任务表没 `owner`（**本机 4 个样本全都没有**） | `active_task_of` 返回 None → 成员行散排段退回 cwd；in_progress 任务只显示在编队区块和 `--team` 预览里，**不挂到任何人名下** | 「他在做哪条」这栏是空的。**这是诚实的失败，不是 bug** |
| `$CLAUDE_TMUX_TEAM_LABELS` 未设/坏 | 标签退回 `中枢`/`队员` | 少了 提醒/干活 的区分，其余照常 |

**只读保证**：新增代码只做 `os.path.isdir` / `glob` / `open(..., 'r')`。不写
`~/.claude/teams/`、不写 `~/.claude/tasks/`；`team` 行没有 Enter 以外的副作用
（Enter 只做 `tmux switch-client` 到 lead 的 pane，没 lead pane 时什么都不做）。

---

## 6. `picker_items.py` 的拆分

| 行类型 | 去留 | 理由 |
|---|---|---|
| `[@]` 消息 | **必须留下** | 公司数据源，picker 里一个字都不能出现 |
| `[!]` 卡住 / `[Q]` 待投递 | **必须留下** | 依赖 `fleet.py` 的心跳 + 投递队列，同上 |
| `[✉]` 信箱 | **整条上移，agent-fleet 侧删掉** | 官方数据；且它是「成员的属性」不是「一件独立的事」—— 已落在成员行散排段（`✉3`）、编队区块的 `信箱 N`、`--team` 预览里。删 `team_inbox_backlog()` + 相关分支（约 −25 行）。**代价**：那句「说给 lead：xxx 的信箱堆了没读的」话术没了。要保留就只给「有积压**且**关联不上 pane」的成员留一条 —— 那恰好是 picker 够不着的那类 |
| `[T]` 任务 `in_progress` | **上移** | 显示在**它的执行者那一行**上比单独一行更有信息量（同行还带着那 pane 的实时状态）。agent-fleet 侧把 `team_open_tasks()` 收窄成 `status != "in_progress"`，否则同一条任务出现两次 |
| `[T]` `待领` / `挡住` | **留下（推荐）** | 虽是官方数据、进 picker 不违约束，但它们**没有跳转目标**。为少数人的任务表在 picker 本体新增一整套「可选中但跳不了」的行不划算。它们在本体那边已有聚合表达（编队区块 + `--team` 预览）；provider 侧那份的**独有价值是 action** —— 打印一句能直接说给 lead 的话，那是编辑判断，本就该留在 provider |

净效果：`picker_items.py` 从 477 行降到约 420 行，`import agentteams` 保留
（`team_open_tasks` 还要用），钉钉相关一行没动。

---

## 7. 风险与未验证项

**没验证的**（按杀伤力排序）

1. **teammate 的 pane 会不会进状态文件。** 见 §0。头号存亡假设。
2. **成员记录里 session id / pane id 的字段名。** 官方文档说 `config.json` 存了
   session id 和 tmux pane id，但没写键名；本机没有 `teams/` 目录，拿不到样本。
   做法是挨个试 `sessionId/session_id/sid` 和 `paneId/tmuxPaneId/pane/tmuxPane`，
   外加扫一层可能的嵌套子对象（`runtime`/`state`）—— **试不出来就不关联，绝不用
   lead 的状态冒充 teammate 的**（`board_html.py:147` 那条注释说的就是这件事）。
3. **teammate 到底有没有独立 tmux pane。** 分屏模式下有，但 Agent Teams 未必只有
   分屏一种运行形态。若在进程内跑，同 1。
4. **任务归属。** 本机 4 个样本任务文件**全都没有 `owner`**，只有 1/4 有
   `activeForm`。「他此刻在做哪条」在老格式数据上大概率是空的。已按「不猜」处理，
   但要清楚这栏实际填充率可能很低。
5. **`follow` 会不会把预览顶部的编队块滚出屏幕。** 未交互验证。既有行为，本方案只
   把受影响行数从 2 增到 ≤6。
6. **两处 `PANE_HEADER` 字面量改成环境变量后**，`skip-header.sh` 被单独调试运行
   （它设计上支持无 `ROWS_FILE` 独立跑）时要有默认值兜底，否则 header 变空串。

**已验证的**

- fzf 0.74.1 / tmux 3.7b 本机可用；本方案**不需要任何新的 fzf 特性** —— `f` 用的是
  跟 `a` 完全相同的 `--bind X:transform:` + `reload-sync` + `pos()`，现有代码已在跑。
  **没有 fzf 版本风险。**
- `✉` 的 East Asian Width 是 `N`（1 格），安全。`◆ ◇ ▶ ● ○` 是 `A`（CJK 终端双宽），
  **本方案不用菱形**；`▾` 是 `A` 但既有 header 已在用，保持一致。
- §1.2 那 12 行是用仓库自己的 `vwidth/clip/pad/col`（`list-rows.sh:105-165`）实算的，
  对齐成立。
- 6 字段行契约、`$5` 分流、三个位置集的判据，都是从 `list-rows.sh:54`、
  `skip-header.sh:239-241`、`claude-tmux-picker.sh:158-165` 直接读出来的，不是推测。

**词汇审查**：本方案在 picker 里引入的全部新词是 `编队 / 中枢 / 队员 / 信箱 / 待领 /
挡住 / 在做 / 共享任务表 / Agent Teams / teammate / lead / team`。没有钉钉、没有公司
名、没有人名。`DESIGN.md:335` 那条 grep 检查照跑即可。

---

## 8. B 方案：如果 §7.1 不成立

如果 teammate 的 pane 确实不进状态文件，「在既有 pane 行上做注解」这条路就废了。
此时**不要**让 picker 本体去 `tmux list-panes` 里凭 pane id 硬造行 —— 那等于给
picker 开了第二个数据源，跟状态文件必然打架。

退路：**仍走外部 provider，但把行格式做成 §1.2 的样子**。`picker_items.py` 多吐一段
编队区，用 `extra` 行画出中枢/干活/信箱/在做，宽度用 `fleet.pad/clip` 对齐到跟会话行
同一套列宽。代价是这些行 Enter 之后走 provider 的 action 而不是真跳 pane（provider
可以自己 `tmux switch-client`，但那时 popup 还开着，体验不如原生分支）。

此时 picker 本体唯一值得做的改动只剩 §2 的 D/E 里那个 `f` 键 —— 甚至连 `f` 都可以不
做，因为编队行已经聚在一段里了。**这条退路对 picker 本体的改动量是 0。**
