#!/usr/bin/env python3
"""锁屏就开遥控窗口，解锁就关 —— 人离开电脑时，各会话的回复自动推到手机钉钉。

2026-11-18 思远：「看看我的电脑是不是锁屏，锁屏的话就打开」。
起因：dtcc 的遥控窗口 7-30 以后一直关着，下班后各会话问他的话、要他说「发」的草稿，
手机上全看不到。他不想每次手动发 >remote。

规则（只在上班时间生效；11-18 思远：「不要下班了，下班我一般也不看消息的」）：
- 上班时间 = 周一到周五 WORK_START–WORK_END。下班时间锁屏不开；下班时还开着的、我开的窗口，关掉。
- 每 POLL_S 秒看一次锁屏（Quartz 的 CGSSessionScreenIsLocked）。
- 锁屏 + 遥控窗口关着 → 走 `dtcc.py remote on` 打开（会往自聊天发一条「已开」）。
  记下「是我开的」。
- 锁屏期间窗口剩不到 EXTEND_BELOW_MIN 分钟 → 静默续到 OPEN_MIN 分钟（不发消息）。
- 解锁 + 窗口是我开的 → 静默关掉。他自己手动开的窗口，解锁时不碰。
- 单实例：data/cc/lockwatch.pid。日志：data/cc/lockwatch.log。

不用 launchd（思远的规矩：不要动 launchd）。用 nohup 起在后台：
    nohup python3 ~/Zymix/agent-fleet/lockwatch.py >/dev/null 2>&1 &
停：kill $(cat ~/Zymix/agent-fleet/data/cc/lockwatch.pid)
"""
import datetime as dt
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dtcc  # noqa: E402

POLL_S = 30
OPEN_MIN = 120            # 一次开 2 小时，锁屏期间快到期就静默续
EXTEND_BELOW_MIN = 30
WORK_START = dt.time(9, 0)
WORK_END = dt.time(19, 0)
CC_DIR = os.path.join(HERE, "data", "cc")
PIDFILE = os.path.join(CC_DIR, "lockwatch.pid")
STATEFILE = os.path.join(CC_DIR, "lockwatch.json")
LOG = os.path.join(CC_DIR, "lockwatch.log")


def log(msg):
    with open(LOG, "a") as f:
        f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")


def is_locked():
    """True=锁屏，False=没锁，None=看不出来（不动作）。"""
    try:
        import Quartz
        d = Quartz.CGSessionCopyCurrentDictionary()
        if d is None:
            return None
        return bool(d.get("CGSSessionScreenIsLocked"))
    except Exception as e:  # noqa: BLE001
        log(f"is_locked err={e!r}")
        return None


def load_state():
    try:
        with open(STATEFILE) as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def save_state(s):
    with open(STATEFILE, "w") as f:
        json.dump(s, f, ensure_ascii=False)


def minutes_left(until):
    if not until:
        return 0
    try:
        return (dtcc.parse_ts(until) - dtcc.now()).total_seconds() / 60
    except Exception:  # noqa: BLE001
        return 0


def already_running():
    try:
        pid = int(open(PIDFILE).read().strip())
        os.kill(pid, 0)
        return pid != os.getpid()
    except Exception:  # noqa: BLE001
        return False


def in_work_hours(at):
    return at.weekday() < 5 and WORK_START <= at.time() < WORK_END


def tick(cfg, st):
    if not in_work_hours(dt.datetime.now()):
        if st.get("opened_by_me"):
            alive, _ = dtcc.remote_active(cfg)
            if alive:
                dtcc.remote_close()
            st["opened_by_me"] = False
            save_state(st)
            log(f"下班时间 → 关掉我开的窗口（原本 alive={alive}）")
        return
    locked = is_locked()
    if locked is None:
        return
    alive, until = dtcc.remote_active(cfg)
    if locked:
        if not alive:
            r = subprocess.run([sys.executable, os.path.join(HERE, "dtcc.py"),
                                "remote", "on", str(OPEN_MIN)],
                               capture_output=True, text=True, timeout=120)
            st["opened_by_me"] = r.returncode == 0
            st["opened_at"] = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}"
            save_state(st)
            log(f"locked → remote on rc={r.returncode} {r.stdout.strip()[:200]}")
        elif st.get("opened_by_me") and minutes_left(until) < EXTEND_BELOW_MIN:
            new = dtcc.remote_extend(OPEN_MIN)
            log(f"locked → 静默续窗口到 {new}")
    else:
        if st.get("opened_by_me"):
            if alive:
                dtcc.remote_close()
            st["opened_by_me"] = False
            save_state(st)
            log(f"unlocked → 关掉我开的窗口（原本 alive={alive}）")


def main():
    os.makedirs(CC_DIR, exist_ok=True)
    if already_running():
        print("lockwatch 已在跑")
        return 0
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))
    cfg = dtcc.cfg_load()
    log(f"start pid={os.getpid()}")
    st = load_state()
    while True:
        try:
            tick(cfg, st)
        except Exception as e:  # noqa: BLE001
            log(f"tick err={e!r}")
        time.sleep(POLL_S)


if __name__ == "__main__":
    sys.exit(main())
