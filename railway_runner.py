#!/usr/bin/env python3
"""PcJ Trading Intelligence: always-on runner for Railway (17 Dec 2026).

Runs the same scanners as the GitHub Actions loops, without 5.5-hour shifts or cron delays:
  - JOBS "scan": alert_scan.py (ICT v2.4 + PD, FTMO / Exness execution), v311_scan.py, cake_scan.py, inst_scan.py
                 (as scan.yml), on every slot.
  - JOBS "lm":   liquidity-map/lm_scan_v21.py (Dayo's chat) then lm_gold_pcj.py (WEIGHTY + OPTION2, PcJ's chat), as
                 liquidity-map.yml. Only with PcJ's OK.
A slot starts SLOT_DELAY seconds after each M15 close (default 20 s; GitHub used 60 s plus queue delay).

MODE (environment variable):
  shadow (default)  The safe test mode. Telegram / WhatsApp / Exness tokens are blanked for the child processes, so
                    messages are printed to the log as "dry run". EXEC_DISABLED=1 is set, so no FTMO or Exness order is
                    placed or closed. Before every slot the working copy is reset to GitHub's state files, so the log
                    shows what this host WOULD send next to the live GitHub loop. Nothing is committed anywhere.
  live              Sends and trades. Run this only after the GitHub loops are stopped, otherwise every alert and
                    order happens twice. Scanner state lives on the Railway volume (STATE_DIR, default /data/state)
                    and survives restarts and redeploys; code and config.json are still pulled from GitHub each slot.

Secrets come only from Railway variables (MT_API_KEY, MT_ACCOUNT_ID, PROP_MT_ACCOUNT_ID, TG_BOT_TOKEN, TG_CHAT_ID,
LM_TG_TOKEN, LM_TG_CHAT_ID, EXNESS_METAAPI_TOKEN, EXNESS_METAAPI_ACCOUNT, WA_PHONE, WA_APIKEY). This file holds none.
"""
import datetime as dt, os, shutil, signal, subprocess, sys, time

REPO = os.environ.get("REPO_URL", "https://github.com/viagemtravelltd-source/pcj-ict-alerts")
WORK = os.environ.get("WORK_DIR", "/app/work")
MODE = os.environ.get("MODE", "shadow").strip().lower()
JOBS = [j.strip() for j in os.environ.get("JOBS", "scan").split(",") if j.strip()]
SLOT_DELAY = int(os.environ.get("SLOT_DELAY", "20"))
STATE_DIR = os.environ.get("STATE_DIR", "/data/state")
SECRET_SENDERS = ("TG_BOT_TOKEN", "TG_CHAT_ID", "FTMO_TG_TOKEN", "FTMO_TG_CHAT_ID", "LM_TG_TOKEN", "LM_TG_CHAT_ID", "WA_PHONE", "WA_APIKEY",
                  "EXNESS_METAAPI_TOKEN", "EXNESS_METAAPI_ACCOUNT")
# files the scanners write (kept on the volume in live mode); everything else comes from GitHub each slot
STATE_PATHS = ("state.json", "v311_state.json", "v311_alerts.json", "cake_state.json", "cake_alerts.json", "ict_alerts.json",
               "ftmo/ftmo_trades.json", "inst/state.json", "inst/data", "liquidity-map/state")


def log(*a):
    print(dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"), *a, flush=True)


def reap():
    """28 Dec 2026: this runner is PID 1 in the container, so every orphaned grandchild (a curl left behind by a scanner)
    became a zombie that nobody collected. After 10 days the process limit was full and every scan failed with
    BlockingIOError. Collect them every slot."""
    n = 0
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            break
        if pid == 0: break
        n += 1
    return n


def sh(cmd, cwd=WORK, env=None, timeout=600):
    """Each child runs in its own process group; on a timeout the whole group (scanner and its curls) is killed."""
    try:
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    except OSError as e:
        reap(); return 1, "could not start: %s" % e
    try:
        out, _ = p.communicate(timeout=timeout)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        try: os.killpg(p.pid, signal.SIGKILL)
        except OSError: pass
        out, _ = p.communicate(); rc = 124; out = (out or "") + "\ntimeout after %ss" % timeout
    try: os.killpg(p.pid, signal.SIGKILL)   # anything the scanner left running
    except OSError: pass
    reap()
    return rc, (out or "").strip()


def sync_code():
    """Fresh code and config from GitHub. In live mode the scanner state is restored from the volume afterwards."""
    if not os.path.isdir(os.path.join(WORK, ".git")):
        os.makedirs(os.path.dirname(WORK), exist_ok=True)
        rc, out = sh(["git", "clone", "-q", "--depth", "1", REPO, WORK], cwd="/")
        if rc: log("clone failed:", out[-300:]); return False
    rc, out = sh(["git", "fetch", "-q", "--depth", "1", "origin", "main"])
    if rc: log("fetch failed (keeping the last code):", out[-200:]); return True
    sh(["git", "reset", "-q", "--hard", "origin/main"]); sh(["git", "clean", "-qfd", "-e", "__pycache__"])
    if MODE == "live":
        for p in STATE_PATHS:
            src = os.path.join(STATE_DIR, p); dst = os.path.join(WORK, p)
            if os.path.isdir(src): shutil.rmtree(dst, ignore_errors=True); shutil.copytree(src, dst)
            elif os.path.isfile(src): os.makedirs(os.path.dirname(dst) or ".", exist_ok=True); shutil.copy2(src, dst)
    return True


def save_state():
    if MODE != "live": return
    for p in STATE_PATHS:
        src = os.path.join(WORK, p); dst = os.path.join(STATE_DIR, p)
        if os.path.isdir(src): shutil.rmtree(dst, ignore_errors=True); shutil.copytree(src, dst)
        elif os.path.isfile(src): os.makedirs(os.path.dirname(dst) or ".", exist_ok=True); shutil.copy2(src, dst)


def child_env(extra=None):
    e = dict(os.environ)
    if os.environ.get("MUTE_PCJ", "1") == "1":
        # as scan.yml / liquidity-map.yml since 18 Dec 2026: PcJ's chat only through the FTMO notice channel (PX.notify),
        # which carries ICT v2.4, OPTION2, WEIGHTY, H4 FVG BREAK and FTMO notices; the old direct sender stays muted
        e.setdefault("FTMO_TG_TOKEN", e.get("TG_BOT_TOKEN", "")); e.setdefault("FTMO_TG_CHAT_ID", e.get("TG_CHAT_ID", ""))
        e["TG_BOT_TOKEN"] = e["TG_CHAT_ID"] = e["WA_PHONE"] = e["WA_APIKEY"] = ""
    if os.environ.get("NO_DAYO") == "1":   # 28 Dec 2026 comparison run: Dayo's chat stays with GitHub only
        e["LM_TG_TOKEN"] = e["LM_TG_CHAT_ID"] = ""
    if MODE != "live":
        for k in SECRET_SENDERS: e[k] = ""
        e["EXEC_DISABLED"] = "1"
    e.setdefault("MT5API_KEY", e.get("MT_API_KEY", "")); e.setdefault("MT5API_ACCOUNT", e.get("MT_ACCOUNT_ID", ""))
    e.update(extra or {})
    return e


def run(name, cmd, extra=None, timeout=600):
    t0 = time.time(); rc, out = sh(cmd, env=child_env(extra), timeout=timeout)
    keep = [l for l in out.splitlines() if l.strip()]
    log("%s rc=%s %.0fs" % (name, rc, time.time() - t0))
    for l in keep[-60:]: print("   | " + l[:400], flush=True)


def slot(first):
    z = reap()
    if z: log("collected %d leftover processes" % z)
    if not sync_code(): return
    py = [sys.executable, "-I"]
    if "scan" in JOBS:
        run("ICT + PD", py + ["alert_scan.py"])
        run("v3.11", py + ["v311_scan.py"])
        run("Cake", py + ["cake_scan.py"])
        run("Institutional", py + ["inst_scan.py"])
    if "lm" in JOBS:
        run("Liquidity Map (Dayo)", [sys.executable, "liquidity-map/lm_scan_v21.py"] + (["--digest"] if first and os.environ.get("LM_DIGEST_ON_START") == "1" else []),
            {"TG_BOT_TOKEN": "", "TG_CHAT_ID": ""})
        run("WEIGHTY + OPTION2", [sys.executable, "liquidity-map/lm_gold_pcj.py"], {"LM_TG_TOKEN": "", "LM_TG_CHAT_ID": ""})
    save_state()


def main():
    if MODE not in ("shadow", "live"): log("MODE must be shadow or live, got", MODE); sys.exit(2)
    if MODE == "live": os.makedirs(STATE_DIR, exist_ok=True)
    log("PcJ runner starting: MODE=%s JOBS=%s slot +%ss%s" % (MODE, ",".join(JOBS), SLOT_DELAY,
        "" if MODE == "live" else " (no messages sent, no orders placed)"))
    log("secrets present (yes/no only): " + ", ".join("%s=%s" % (k, "yes" if os.environ.get(k) else "no") for k in
        ("MT_API_KEY", "MT_ACCOUNT_ID", "PROP_MT_ACCOUNT_ID", "TG_BOT_TOKEN", "TG_CHAT_ID", "LM_TG_TOKEN", "LM_TG_CHAT_ID", "EXNESS_METAAPI_TOKEN")))
    first = True
    if os.environ.get("RUN_ON_START", "1") == "1":
        slot(first); first = False
    while True:
        now = time.time(); nxt = (int(now) // 900 + 1) * 900 + SLOT_DELAY
        time.sleep(max(1, nxt - now))
        try: slot(first)
        except Exception as ex: log("slot error:", type(ex).__name__, str(ex)[:300])
        first = False


if __name__ == "__main__":
    main()
