#!/usr/bin/env python3
"""agentteams —— 只读官方 Agent Teams 的落盘状态。

为什么单独一个文件：这是**官方格式的读取器**，跟钉钉、跟本仓库其它部分都没关系。
别人只要开了 `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`，这个文件就能单独拿走用。
`fleet.py` / `board_html.py` / `picker_items.py` 全都从这里取数，不各读各的 ——
两份解析必然在官方改字段那天对不上，然后就是「board 说 3 个、picker 说 2 个」。

官方落盘位置（见 code.claude.com/docs/en/agent-teams 的 Architecture 一节）：

    ~/.claude/teams/{team}/config.json        成员表，lead 的 agentType 固定是 team-lead
    ~/.claude/teams/{team}/inboxes/{name}.json 每个成员的信箱
    ~/.claude/tasks/{team}/{n}.json            共享任务表，一个文件一条

**全部只读，这个模块连写的函数都不提供。** 官方文档明说 config.json 存的是运行时
状态（session id、tmux pane id），手改会在下次状态更新时被覆盖 —— 所以能写也不该写。

两个已知的形态差异，都按「见到什么认什么」处理，不假设：

  1. **团队目录名有两种**。文档说是 `session-` + session_id 前 8 位；但这台机器上
     `~/.claude/tasks/` 底下躺着的是完整 UUID（7 月留下的，早于 2.1.178 那次改版）。
     所以一律 glob，不按名字拼路径。
  2. **任务条目不一定有 owner 字段**。实测老格式只有 id/subject/description/
     activeForm/status/blocks/blockedBy。有 owner 就显示，没有就算未认领，
     不编造归属 —— 派错人比不显示更糟。
"""

import glob
import json
import os

# 允许覆盖根目录：测试时指到 fixture，不碰真的 ~/.claude。
# 这也是这个模块唯一的「配置」，没有 config 文件。
CLAUDE_HOME = os.environ.get("CLAUDE_HOME") or os.path.expanduser("~/.claude")

# lead 的 agentType，官方固定值
LEAD_TYPE = "team-lead"

# 官方任务状态 → 显示用。见 agent-teams 文档「Assign and claim tasks」：
# 只有 pending / in_progress / completed 三种，别的一律原样透出。
TASK_STATES = {"pending": "待领", "in_progress": "在做", "completed": "已完成"}


def _load(path, default):
    """读一个 JSON。**任何异常都吞掉返回默认值** —— 这些文件由另一个进程
    持续重写，读到写了一半的内容是正常现象，不是错误，不该让 board 崩掉。"""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:                                        # noqa: BLE001
        return default


def teams_dir():
    return os.path.join(CLAUDE_HOME, "teams")


def tasks_dir():
    return os.path.join(CLAUDE_HOME, "tasks")


def team_names() -> list:
    """当前有哪些团队。没开 Agent Teams 时 teams/ 根本不存在，返回空。

    只认 `teams/` 底下的，不认 `tasks/` —— tasks 目录会为**任何**用了任务表的
    会话留下残骸（这台机器上就有 6 个 7 月的），拿它当「有团队」的判据会假报。
    """
    d = teams_dir()
    if not os.path.isdir(d):
        return []
    return sorted(n for n in os.listdir(d)
                  if os.path.isfile(os.path.join(d, n, "config.json")))


def members(team: str) -> list:
    """成员表。返回 [{name, agent_id, type, is_lead, pane, cwd}]，lead 排在第一个。

    官方 config.json 的 members 项里，agentType 这个字段：
      - lead 一定是 "team-lead"
      - teammate 是 lead 起它时点名的 agent 类型；没点名就**没有这个字段**
    所以不能用 `.get("agentType") == x` 反推角色，只能判 lead / 非 lead。

    **`pane` 是这个模块最有价值的一个字段**，因为它是官方数据和 tmux 那份会话
    真相之间**唯一**的连接点。实测（2026-08-01，claude 2.1.220）成员项的全部
    字段是：agentId / name / agentType / model / color / joinedAt / tmuxPaneId /
    cwd / backendType / isActive / prompt —— **成员级没有任何 session id 字段**，
    所以只能按 pane 对，不能按 sid 对。

    两个坑，都在这里处理掉，不让调用方踩：

      1. **lead 的 tmuxPaneId 是字面量 `"leader"`**，不是 `%NN`。它是个占位符，
         当 pane 用会永远对不上。这里归一成空串。
      2. **顶层的 leadSessionId 是过期的**，别拿它兜底认 lead —— 这个 team 目录
         跨会话复用，lead 换了会话它也不刷新（实测它还指着一个早就停了的会话，
         连 lead 成员项里的 cwd 都是旧的）。认 lead 只认 agentType。
    """
    cfg = _load(os.path.join(teams_dir(), team, "config.json"), {})
    out = []
    for m in (cfg.get("members") or []):
        if not isinstance(m, dict):
            continue
        t = (m.get("agentType") or "").strip()
        pane = (m.get("tmuxPaneId") or "").strip()
        out.append({
            "name": (m.get("name") or "").strip() or "(未命名)",
            "agent_id": (m.get("agentId") or m.get("agent_id") or "").strip(),
            "type": t,
            "is_lead": t == LEAD_TYPE,
            # 只认 %NN 形态；"leader" 这种占位符一律当没有
            "pane": pane if pane.startswith("%") else "",
            "cwd": (m.get("cwd") or "").strip(),
        })
    out.sort(key=lambda m: (not m["is_lead"], m["name"]))
    return out


def inbox_depth(team: str, name: str) -> int:
    """某个成员信箱里积了几条。读不到就当 0。

    官方会在读取时校验并**删掉**格式不对的条目，所以这里看到的都是有效消息。
    """
    p = os.path.join(teams_dir(), team, "inboxes", f"{name}.json")
    d = _load(p, [])
    if isinstance(d, list):
        return len(d)
    if isinstance(d, dict):                    # 有的版本包一层 {messages: [...]}
        v = d.get("messages")
        return len(v) if isinstance(v, list) else 0
    return 0


def tasks(team: str) -> list:
    """共享任务表。一个文件一条，文件名是序号。

    按 id 数值排序而不是文件名字典序 —— 否则 10.json 会排在 2.json 前面。
    """
    d = os.path.join(tasks_dir(), team)
    out = []
    for p in glob.glob(os.path.join(d, "*.json")):
        t = _load(p, None)
        if isinstance(t, dict) and t.get("subject"):
            out.append(t)

    def key(t):
        try:
            return (0, int(str(t.get("id", "0"))))
        except (TypeError, ValueError):
            return (1, 0)
    out.sort(key=key)
    return out


def task_owner(t: dict) -> str:
    """这条任务归谁。老格式没有这个字段，一律返回空 = 未认领，不猜。"""
    for k in ("owner", "assignee", "claimedBy", "agent"):
        v = t.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def task_stats(ts: list) -> dict:
    """按状态汇总，外加「被依赖挡住的」。

    blocked 单独算：官方的 pending 里混着「能领的」和「前置没完成、领不了的」，
    board 上把这两种混成一个数会让人以为没人干活，其实是在等。

    ⚠️ **官方在任务完成时把文件从磁盘上删掉**（实测 2026-08-01 / 2.1.220：#1#2#3
    一标完成，1.json/2.json/3.json 立刻消失，目录里只剩未完成的）。两个后果，
    这里都得按它来，否则数字是错的：

      1. `completed` 这个计数**结构性恒为 0** —— 已完成的根本不在 ts 里。别在
         board 上给它留格子，那会是一个永远显示 0 的坑。
      2. 判「还挡着没」**不能只看 status=="completed" 的条目**（那个集合恒空），
         得反过来：blockedBy 里的 id **在磁盘上压根找不到 = 它已经完成并被删了**。
         按旧写法，一条 blockedBy 指向已完成任务的条目会被**永远算成「挡住」**，
         board 上就一直挂着一个不存在的阻塞。
    """
    # 「还挡着」= 那条前置**还在磁盘上且没标完成**。两个条件都要：
    # 找不到 → 完成后被删了；找得到但已完成 → 万一哪天官方改成保留文件，也对。
    open_ids = {str(t.get("id")) for t in ts if t.get("status") != "completed"}
    st = {"pending": 0, "in_progress": 0, "completed": 0, "blocked": 0, "other": 0}
    for t in ts:
        s = t.get("status")
        if s == "pending":
            waiting = [b for b in (t.get("blockedBy") or []) if str(b) in open_ids]
            st["blocked" if waiting else "pending"] += 1
        elif s in st:
            st[s] += 1
        else:
            st["other"] += 1
    st["total"] = len(ts)
    return st


def active_task_of(ts: list, name: str) -> dict:
    """这个成员**此刻在做**的那条。没有归属字段时返回 None ——
    宁可显示「在做什么不知道」，也不要把别人的活挂到他名下。"""
    for t in ts:
        if t.get("status") == "in_progress" and task_owner(t) == name:
            return t
    return None


def snapshot() -> dict:
    """给展示层用的一份完整快照。没有团队时返回 active=False，
    调用方据此整块不渲染，而不是渲染一堆 0。"""
    names = team_names()
    if not names:
        return {"active": False, "teams": []}

    out = []
    for team in names:
        ms = members(team)
        ts = tasks(team)
        for m in ms:
            m["inbox"] = inbox_depth(team, m["name"])
            at = active_task_of(ts, m["name"])
            # activeForm 是官方给的现在进行时描述（"Fixing pyright type errors"），
            # 正是「他在干什么」这一栏想要的，比 subject 更贴。
            m["doing"] = (at or {}).get("activeForm") or (at or {}).get("subject") or ""
        out.append({
            "team": team,
            "members": ms,
            "lead": next((m for m in ms if m["is_lead"]), None),
            "tasks": ts,
            "stats": task_stats(ts),
        })
    return {"active": True, "teams": out}


if __name__ == "__main__":                                   # 手动看一眼用
    import sys
    snap = snapshot()
    if not snap["active"]:
        print("没有活动的 Agent Team。")
        print(f"（找的是 {teams_dir()}/*/config.json）")
        print("没开的话：把 CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1 写进 settings.json 的 env。")
        sys.exit(0)
    for t in snap["teams"]:
        s = t["stats"]
        print(f"团队 {t['team']}  任务 {s['total']}"
              f"（在做 {s['in_progress']} · 待领 {s['pending']} · 挡住 {s['blocked']}"
              f" · 完成 {s['completed']}）")
        for m in t["members"]:
            tag = "中枢" if m["is_lead"] else (m["type"] or "teammate")
            box = f"  信箱 {m['inbox']}" if m["inbox"] else ""
            print(f"  {m['name']:16} [{tag}]{box}  {m['doing']}")
