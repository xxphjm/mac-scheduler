#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Mac 排程管理器 — launchd / cron 圖形化檢視與設定工具
=====================================================
https://github.com/<OWNER>/mac-scheduler   ·   MIT License

只需要 macOS 內建的 Python 3，不必安裝任何套件。

啟動：
    python3 mac_scheduler.py                 # 自動開啟瀏覽器
    python3 mac_scheduler.py --port 9000     # 指定埠號
    python3 mac_scheduler.py --no-browser    # 不自動開瀏覽器
    python3 mac_scheduler.py --demo          # 示範模式（使用假資料，不會動到系統）

安全性：只監聽 127.0.0.1，且所有 API 需要啟動時產生的隨機權杖。
修改或刪除前會自動備份到 ~/.mac_scheduler_backups/
"""
import argparse
import base64
import datetime as dt
import getpass
import json
import os
import platform
import plistlib
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

APP_VERSION = "1.1"
IS_MAC = platform.system() == "Darwin"
DEMO = False
DEMO_SIM = None
PORT = 8765
HOME = Path.home()
UID = os.getuid()
USER = getpass.getuser()
BACKUP_DIR = HOME / ".mac_scheduler_backups"
TOKEN = secrets.token_urlsafe(24)
LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]*$")
SCOPES = {}
APP_MODE = False          # 由 .app 啟動時為 True（背景執行、閒置自動結束）
SERVER = None
LAST_SEEN = [time.time()]
STATE_DIR = Path.home() / "Library/Application Support/MacScheduler"
STATE_FILE = STATE_DIR / "state.json"
PREFS_FILE = STATE_DIR / "prefs.json"
APP_LOG = Path.home() / "Library/Logs/MacScheduler.log"


def init_scopes(root=None):
    global SCOPES, HOME, BACKUP_DIR
    base = Path(root) if root else Path("/")
    if root:
        HOME = base / "Users" / USER
        BACKUP_DIR = HOME / ".mac_scheduler_backups"
    SCOPES = {
        "user": {"name": "我的 Agent", "dir": HOME / "Library/LaunchAgents", "domain": "gui", "system": False},
        "global_agent": {"name": "全域 Agent", "dir": base / "Library/LaunchAgents", "domain": "gui", "system": False},
        "global_daemon": {"name": "全域 Daemon", "dir": base / "Library/LaunchDaemons", "domain": "system", "system": False},
        "apple_agent": {"name": "Apple 系統 Agent", "dir": base / "System/Library/LaunchAgents", "domain": "gui", "system": True},
        "apple_daemon": {"name": "Apple 系統 Daemon", "dir": base / "System/Library/LaunchDaemons", "domain": "system", "system": True},
    }


# ---------------------------------------------------------------- 工具函式
def err(msg, **kw):
    d = {"ok": False, "error": msg}
    d.update(kw)
    return d


def q(p):
    return shlex.quote(str(p))


def stamp():
    return time.strftime("%Y%m%d-%H%M%S")


def is_under(p, base):
    return str(p).startswith(str(base) + os.sep)


def to_js(o):
    if isinstance(o, dict):
        return {str(k): to_js(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [to_js(v) for v in o]
    if isinstance(o, bytes):
        return {"__data__": base64.b64encode(o).decode()}
    if isinstance(o, dt.datetime):
        return {"__date__": o.isoformat()}
    return o


def from_js(o):
    if isinstance(o, dict):
        if set(o) == {"__data__"}:
            return base64.b64decode(o["__data__"])
        if set(o) == {"__date__"}:
            return dt.datetime.fromisoformat(o["__date__"])
        return {k: from_js(v) for k, v in o.items() if v is not None}
    if isinstance(o, list):
        return [from_js(v) for v in o if v is not None]
    return o


def run(cmd, input_text=None, timeout=20):
    if DEMO:
        return DEMO_SIM.run(cmd, input_text)
    try:
        p = subprocess.run(cmd, input=input_text, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", f"找不到指令：{cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", "指令逾時"


def run_retry(cmd):
    rc, o, e = run(cmd)
    if rc != 0:
        time.sleep(0.7)
        rc, o, e = run(cmd)
    return rc, o, e


def res(cmd, rc, o, e):
    return {"cmd": shlex.join(cmd), "rc": rc, "out": o, "err": e}


def explain(msg):
    m = (msg or "").strip()
    hints = []
    low = m.lower()
    if "5: input/output error" in low:
        hints.append("常見原因：(1) 已經載入過，請先卸載；(2) plist 格式錯誤；(3) 服務被停用，請先按「啟用」；(4) 檔案權限不是 644 或擁有者不是你。")
    if "operation not permitted" in low:
        hints.append("權限不足：系統層級需要 sudo；若是程式存取「文件/桌面/下載」被擋，請到「系統設定 › 隱私權與安全性 › 完整磁碟取用權限」加入對應的程式。")
    if "could not find service" in low or "113:" in low:
        hints.append("服務尚未載入，請先「載入」。")
    if "service is disabled" in low or "119:" in low:
        hints.append("服務被停用，請先按「啟用」再載入。")
    if "bad ownership" in low or "permissions" in low and "path had" in low:
        hints.append("檔案權限錯誤：請執行 chmod 644 並確認擁有者是你。")
    if "no such process" in low or "3:" in low and "boot-out" in low:
        hints.append("服務原本就沒有載入。")
    return m + ("\n\n提示：" + "\n提示：".join(hints) if hints else "")


def scope_of(path):
    try:
        parent = os.path.realpath(os.path.dirname(os.path.abspath(str(path))))
    except Exception:
        return None
    for k, sc in SCOPES.items():
        try:
            if os.path.realpath(str(sc["dir"])) == parent:
                return k
        except Exception:
            pass
    return None


def is_editable(key):
    sc = SCOPES.get(key)
    if not sc or sc["system"]:
        return False
    if key == "user":
        return True
    return os.access(str(sc["dir"]), os.W_OK)


def dom_of(key):
    return f"gui/{UID}" if SCOPES[key]["domain"] == "gui" else "system"


def backup_file(f):
    try:
        d = BACKUP_DIR / "plists"
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(f), str(d / f"{stamp()}-{f.name}"))
    except Exception:
        pass


def move_to_backup(f):
    d = BACKUP_DIR / "deleted"
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"{stamp()}-{f.name}"
    shutil.move(str(f), str(dest))
    return dest


# ---------------------------------------------------------------- launchctl
def lc_list():
    rc, out, _ = run(["launchctl", "list"])
    r = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3 or parts[0] == "PID":
            continue
        pid = int(parts[0]) if parts[0].lstrip("-").isdigit() else None
        st = int(parts[1]) if parts[1].lstrip("-").isdigit() else None
        r[parts[2]] = {"pid": pid, "status": st}
    return r


def lc_disabled(domain):
    rc, out, _ = run(["launchctl", "print-disabled", domain])
    r = {}
    for m in re.finditer(r'"([^"]+)"\s*=>\s*(\w+)', out):
        r[m.group(1)] = m.group(2) in ("disabled", "true")
    return r


def parse_print(out):
    r = {}
    m = re.search(r"^\s*pid = (\d+)", out, re.M)
    r["pid"] = int(m.group(1)) if m else None
    m = re.search(r"last exit code = (-?\d+)", out)
    r["lastExit"] = int(m.group(1)) if m else None
    m = re.search(r"^\s*state = (.+)$", out, re.M)
    r["state"] = m.group(1).strip() if m else None
    m = re.search(r"^\s*runs = (\d+)", out, re.M)
    r["runs"] = int(m.group(1)) if m else None
    return r


def is_loaded(dom, label):
    if dom.startswith("gui/"):
        return label in lc_list()
    rc, _, _ = run(["launchctl", "print", f"{dom}/{label}"])
    return rc == 0


# ---------------------------------------------------------------- 工作清單
def job_info(f, key, loaded, dis_gui, dis_sys):
    sc = SCOPES[key]
    try:
        mtime = f.stat().st_mtime
    except Exception:
        mtime = None
    j = {"path": str(f), "file": f.name, "scope": key, "scopeName": sc["name"], "domain": sc["domain"],
         "editable": is_editable(key), "label": f.stem, "plist": None, "error": None, "mtime": mtime,
         "loaded": None, "pid": None, "lastExit": None, "disabledOverride": None}
    try:
        with open(f, "rb") as fh:
            d = plistlib.load(fh)
        if not isinstance(d, dict):
            raise ValueError("根節點不是字典")
        j["plist"] = to_js(d)
        j["label"] = str(d.get("Label") or f.stem)
    except Exception as e:
        j["error"] = f"無法解析：{e}"
    lab = j["label"]
    if sc["domain"] == "gui":
        info = loaded.get(lab)
        j["loaded"] = info is not None
        if info:
            j["pid"], j["lastExit"] = info["pid"], info["status"]
        j["disabledOverride"] = dis_gui.get(lab)
    else:
        j["disabledOverride"] = dis_sys.get(lab)
        if not sc["system"]:
            rc, out, _ = run(["launchctl", "print", f"system/{lab}"])
            j["loaded"] = rc == 0
            if rc == 0:
                p = parse_print(out)
                j["pid"], j["lastExit"] = p["pid"], p["lastExit"]
    return j


def list_jobs(include_apple=False):
    loaded = lc_list()
    dis_gui = lc_disabled(f"gui/{UID}")
    dis_sys = lc_disabled("system")
    jobs = []
    for key, sc in SCOPES.items():
        if sc["system"] and not include_apple:
            continue
        d = sc["dir"]
        if not d.is_dir():
            continue
        try:
            files = sorted(d.iterdir())
        except PermissionError:
            continue
        for f in files:
            if f.suffix == ".plist" and f.is_file():
                jobs.append(job_info(f, key, loaded, dis_gui, dis_sys))
    return jobs


def get_job(path):
    f = Path(path)
    key = scope_of(f)
    if not key or not f.is_file():
        return err("找不到檔案或不在 launchd 目錄中")
    j = job_info(f, key, lc_list(), lc_disabled(f"gui/{UID}"), lc_disabled("system"))
    try:
        xml = f.read_text("utf-8")
        j["binary"] = False
    except UnicodeDecodeError:
        j["binary"] = True
        xml = plistlib.dumps(from_js(j["plist"])).decode() if j["plist"] else ""
    except Exception as e:
        xml = f"<!-- 無法讀取：{e} -->"
    warns = lint(from_js(j["plist"]), key, str(f)) if j["plist"] else []
    return {"ok": True, "job": j, "xml": xml, "lint": warns}


def print_job(path):
    f = Path(path)
    key = scope_of(f)
    if not key:
        return err("不在 launchd 目錄中")
    label = f.stem
    try:
        with open(f, "rb") as fh:
            label = str(plistlib.load(fh).get("Label") or label)
    except Exception:
        pass
    cmd = ["launchctl", "print", f"{dom_of(key)}/{label}"]
    rc, o, e = run(cmd)
    return {"ok": True, "rc": rc, "text": o or e, "command": shlex.join(cmd), "parsed": parse_print(o) if rc == 0 else None}


# ---------------------------------------------------------------- 檢查（lint）
CAL_RANGE = {"Minute": (0, 59), "Hour": (0, 23), "Day": (1, 31), "Weekday": (0, 7), "Month": (1, 12)}
TRIGGERS = ("RunAtLoad", "StartInterval", "StartCalendarInterval", "KeepAlive", "WatchPaths", "QueueDirectories", "StartOnMount")
SCRIPT_EXT = (".py", ".sh", ".zsh", ".bash", ".js", ".mjs", ".rb", ".pl", ".php", ".command")


def lint(d, key="user", path=None):
    W = []

    def add(level, msg):
        W.append({"level": level, "msg": msg})

    if not isinstance(d, dict):
        add("error", "plist 根節點必須是字典")
        return W
    label = d.get("Label")
    if not label:
        add("error", "缺少 Label（唯一識別名稱）")
    elif not LABEL_RE.match(str(label)):
        add("error", "Label 只能包含英數字、點、底線、減號")
    prog, args = d.get("Program"), d.get("ProgramArguments")
    if not prog and not args:
        add("error", "需要 Program 或 ProgramArguments（要執行的程式）")
    if args is not None and not isinstance(args, list):
        add("error", "ProgramArguments 必須是陣列")
        args = None
    exe = prog or (args[0] if args else None)

    def chk(p, what, need_exec=False, must_exist=True, is_dir=False):
        if not isinstance(p, str) or not p:
            return
        if p.startswith("~") or "$HOME" in p or "${HOME}" in p:
            add("error", f"{what} 用了 ~ 或 $HOME，launchd 不會展開，請改成絕對路徑：{HOME}/…")
        elif not p.startswith("/"):
            add("warn", f"{what} 不是絕對路徑：「{p}」（launchd 的 PATH 只有 /usr/bin:/bin:/usr/sbin:/sbin）")
        elif must_exist and not os.path.exists(p):
            add("warn", f"{what} 不存在：{p}")
        elif is_dir and not os.path.isdir(p):
            add("warn", f"{what} 不是資料夾：{p}")
        elif need_exec and not os.access(p, os.X_OK):
            add("warn", f"{what} 沒有執行權限：{p}（請 chmod +x）")

    if exe:
        chk(exe, "執行檔", need_exec=True)
        if exe in ("/usr/bin/python3", "python3"):
            add("info", "/usr/bin/python3 是 Apple 內建的 Python，看不到 Homebrew 或 venv 裝的套件；如果專案有虛擬環境，建議改用 …/.venv/bin/python")
        if os.path.basename(str(exe)) in ("bash", "zsh", "sh") and args and len(args) > 2 and args[1] in ("-c",):
            add("info", "用 shell -c 執行時不會讀取你的 .zshrc／.zprofile；若需要 Homebrew 的 PATH，可改用 -lc 或在環境變數設定 PATH")
    if args:
        for a in args[1:]:
            if isinstance(a, str) and a.lower().endswith(SCRIPT_EXT) and ("/" in a or a.startswith("~")):
                chk(a, "腳本")
    wd = d.get("WorkingDirectory")
    if wd:
        chk(wd, "工作目錄", is_dir=True)
    for k, nm in (("StandardOutPath", "標準輸出日誌"), ("StandardErrorPath", "錯誤輸出日誌")):
        p = d.get(k)
        if not p:
            continue
        chk(p, nm, must_exist=False)
        if isinstance(p, str) and p.startswith("/"):
            par = Path(p).parent
            if not par.exists():
                if is_under(par, HOME):
                    add("info", f"{nm}的資料夾不存在，儲存時會自動建立：{par}")
                else:
                    add("warn", f"{nm}的資料夾不存在，launchd 不會自動建立：{par}")
    if not d.get("StandardOutPath") and not d.get("StandardErrorPath"):
        add("info", "建議設定 StandardOutPath／StandardErrorPath，否則看不到程式的輸出與錯誤訊息")
    if not any(d.get(t) for t in TRIGGERS):
        add("info", "沒有任何觸發條件，只會在手動按「立即執行」時跑")
    si = d.get("StartInterval")
    if si is not None:
        if not isinstance(si, int) or isinstance(si, bool) or si <= 0:
            add("error", "StartInterval 必須是正整數（秒）")
        elif si < 10:
            add("warn", "StartInterval 小於 10 秒；launchd 預設最少間隔 10 秒（ThrottleInterval）")
    cal = d.get("StartCalendarInterval")
    if cal is not None:
        entries = cal if isinstance(cal, list) else [cal]
        for i, e in enumerate(entries, 1):
            if not isinstance(e, dict):
                add("error", f"StartCalendarInterval 第 {i} 筆不是字典")
                continue
            if not e:
                add("warn", f"StartCalendarInterval 第 {i} 筆沒有任何欄位，等於每分鐘執行")
            for k, v in e.items():
                if k not in CAL_RANGE:
                    add("error", f"StartCalendarInterval 第 {i} 筆有不支援的欄位：{k}")
                elif not isinstance(v, int) or isinstance(v, bool) or not CAL_RANGE[k][0] <= v <= CAL_RANGE[k][1]:
                    add("error", f"StartCalendarInterval 第 {i} 筆 {k}={v} 超出範圍 {CAL_RANGE[k]}")
        add("info", "Mac 睡眠時錯過的定時排程，會在喚醒後補跑一次（多次會合併）；若需準時執行，可在「系統與說明」設定定時喚醒")
    ka = d.get("KeepAlive")
    if ka is True and (cal is not None or si is not None):
        add("warn", "KeepAlive=true 會讓程式一結束就被重啟，定時／間隔設定就沒有意義")
    if ka is True and "ThrottleInterval" not in d:
        add("info", "常駐程式若一啟動就結束，launchd 會每 10 秒重啟一次；可以調整 ThrottleInterval")
    if SCOPES.get(key, {}).get("domain") == "gui" and d.get("UserName"):
        add("warn", "UserName 只對 LaunchDaemon 有效，Agent 會忽略")
    env = d.get("EnvironmentVariables")
    if env is not None and not isinstance(env, dict):
        add("error", "EnvironmentVariables 必須是字典")
    blob = json.dumps(to_js(d), ensure_ascii=False)
    prot = [f"{HOME}/{x}" for x in ("Documents", "Desktop", "Downloads")] + ["/Volumes/"]
    if any(p in blob for p in prot):
        add("info", "程式會存取「文件／桌面／下載」或外接磁碟，可能被 macOS 隱私權保護擋下（Operation not permitted）。若發生，請到「系統設定 › 隱私權與安全性 › 完整磁碟取用權限」加入對應程式（例如 python3）")
    if path and label and Path(path).stem != label:
        add("info", f"檔名（{Path(path).name}）和 Label 不同；儲存時會改名為 {label}.plist")
    return W


def api_lint(body):
    try:
        if body.get("xml") is not None:
            d = plistlib.loads(body["xml"].encode("utf-8"))
        else:
            d = from_js(body.get("plist") or {})
        xml = plistlib.dumps(d, fmt=plistlib.FMT_XML, sort_keys=False).decode()
    except Exception as e:
        return err(f"格式錯誤：{e}")
    if not isinstance(d, dict):
        return err("plist 根節點必須是字典")
    key = body.get("scope") or (scope_of(body["path"]) if body.get("path") else None) or "user"
    return {"ok": True, "warnings": lint(d, key, body.get("path")), "xml": xml, "plist": to_js(d)}


# ---------------------------------------------------------------- 動作
ACTIONS = ("load", "unload", "reload", "start", "restart", "stop", "enable", "disable", "delete")


def do_action(path, action):
    if action not in ACTIONS:
        return err("不支援的動作")
    f = Path(path)
    key = scope_of(f)
    if not key or not f.exists():
        return err("找不到檔案或不在 launchd 目錄中")
    label, d = f.stem, None
    try:
        with open(f, "rb") as fh:
            d = plistlib.load(fh)
        label = str(d.get("Label") or label)
    except Exception:
        pass
    if action in ("load", "reload") and d is None:
        return err("plist 無法解析，請先修正格式")
    dom = dom_of(key)
    tgt = f"{dom}/{label}"
    L = "launchctl"
    steps = {
        "load": [([L, "bootstrap", dom, str(f)], False)],
        "unload": [([L, "bootout", tgt], False)],
        "reload": [([L, "bootout", tgt], True), ([L, "bootstrap", dom, str(f)], False)],
        "start": [([L, "kickstart", tgt], False)],
        "restart": [([L, "kickstart", "-k", tgt], False)],
        "stop": [([L, "kill", "SIGTERM", tgt], False)],
        "enable": [([L, "enable", tgt], False)],
        "disable": [([L, "disable", tgt], False)],
        "delete": [([L, "bootout", tgt], True)],
    }[action]
    need_root = dom == "system" and os.geteuid() != 0
    if action == "delete" and not is_editable(key):
        if SCOPES[key]["system"]:
            return err("Apple 系統項目受 SIP 保護，無法刪除")
        need_root = True
    if need_root:
        pre = "sudo " if dom == "system" else ""
        cmds = [pre + shlex.join(c) + (" 2>/dev/null" if ign else "") for c, ign in steps]
        if action == "delete":
            dd = BACKUP_DIR / "deleted"
            cmds.append(f"mkdir -p {q(dd)} && sudo mv {q(f)} {q(dd / (stamp() + '-' + f.name))}")
        return {"ok": False, "needSudo": True, "commands": cmds, "message": "這個動作需要管理員權限，請在終端機執行："}
    results = []
    for c, ign in steps:
        rc, o, e = run_retry(c) if c[1] == "bootstrap" else run(c)
        results.append(res(c, rc, o, e))
        if rc != 0 and not ign:
            return {"ok": False, "error": explain(e or o or f"exit {rc}"), "results": results}
    if action == "delete":
        dest = move_to_backup(f)
        return {"ok": True, "results": results, "movedTo": str(dest)}
    return {"ok": True, "results": results}


def save_job(body):
    orig = body.get("originalPath")
    try:
        if body.get("xml") is not None:
            d = plistlib.loads(body["xml"].encode("utf-8"))
        else:
            d = from_js(body.get("plist"))
    except Exception as e:
        return err(f"內容格式錯誤：{e}")
    if not isinstance(d, dict):
        return err("plist 根節點必須是字典")
    label = str(d.get("Label", "")).strip()
    if not LABEL_RE.match(label):
        return err("Label 不合法：只能使用英數字、點、底線、減號，且不可空白")
    d["Label"] = label
    if orig:
        key = scope_of(orig)
        if not key:
            return err("原始檔案不在 launchd 目錄中")
    else:
        key = body.get("scope") or "user"
        if key not in SCOPES:
            return err("未知的位置")
    sc = SCOPES[key]
    if sc["system"]:
        return err("Apple 系統目錄受 SIP 保護，無法修改。可用「複製為新排程」建立自己的版本。")
    try:
        data = plistlib.dumps(d, fmt=plistlib.FMT_XML, sort_keys=False)
    except Exception as e:
        return err(f"無法轉成 plist：{e}")
    target = sc["dir"] / f"{label}.plist"
    dom = dom_of(key)
    reload = bool(body.get("reload", True))
    old_label, was_loaded = None, False
    if orig and Path(orig).exists():
        try:
            with open(orig, "rb") as fh:
                old_label = str(plistlib.load(fh).get("Label") or Path(orig).stem)
        except Exception:
            old_label = Path(orig).stem
        was_loaded = is_loaded(dom, old_label)
    same = orig and os.path.abspath(orig) == os.path.abspath(str(target))
    if not same and target.exists() and not body.get("overwrite"):
        return err(f"已經有同名檔案 {target.name}，請換一個 Label")
    want_load = reload and (was_loaded or body.get("loadAfter"))

    if not is_editable(key):
        tmp = Path(tempfile.gettempdir()) / f"macsched-{label}.plist"
        tmp.write_bytes(data)
        lc = "sudo launchctl" if dom == "system" else "launchctl"
        cmds = []
        if was_loaded and reload:
            cmds.append(f"{lc} bootout {dom}/{old_label}")
        cmds += [f"sudo cp {q(tmp)} {q(target)}", f"sudo chown root:wheel {q(target)}", f"sudo chmod 644 {q(target)}"]
        if orig and not same:
            cmds.append(f"sudo rm {q(orig)}")
        if want_load:
            cmds.append(f"{lc} bootstrap {dom} {q(target)}")
        return {"ok": False, "needSudo": True, "commands": cmds,
                "message": "這個位置需要管理員權限。新內容已寫到暫存檔，請在終端機依序執行："}

    results = []
    if was_loaded and reload:
        c = ["launchctl", "bootout", f"{dom}/{old_label}"]
        rc, o, e = run(c)
        results.append(res(c, rc, o, e))
    if orig and Path(orig).exists():
        backup_file(Path(orig))
    created = []
    for k in ("StandardOutPath", "StandardErrorPath"):
        p = d.get(k)
        if isinstance(p, str) and p.startswith("/"):
            par = Path(p).parent
            if not par.exists() and is_under(par, HOME):
                try:
                    par.mkdir(parents=True, exist_ok=True)
                    created.append(str(par))
                except Exception:
                    pass
    sc["dir"].mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(data)
    os.chmod(str(tmp), 0o644)
    os.replace(str(tmp), str(target))
    if orig and not same and Path(orig).exists():
        move_to_backup(Path(orig))
    rc, o, e = run(["plutil", "-lint", str(target)])
    plutil = (o + e).strip() if rc not in (0, 127) else ""
    loaded = False
    if want_load:
        c = ["launchctl", "bootstrap", dom, str(target)]
        rc, o, e = run_retry(c)
        results.append(res(c, rc, o, e))
        if rc != 0:
            return {"ok": True, "path": str(target), "loaded": False, "results": results, "created": created,
                    "warning": "已儲存，但載入失敗：\n" + explain(e or o)}
        loaded = True
    return {"ok": True, "path": str(target), "loaded": loaded, "results": results, "created": created, "plutil": plutil}


# ---------------------------------------------------------------- 日誌 / cron / 系統
def tail(path, lines=200):
    p = Path(path)
    if not p.is_file():
        return err(f"檔案不存在（程式可能還沒執行過）：{path}")
    try:
        size = p.stat().st_size
        with open(p, "rb") as fh:
            fh.seek(max(0, size - 512 * 1024))
            txt = fh.read().decode("utf-8", "replace")
        ls = txt.splitlines()[-max(1, min(int(lines), 5000)):]
        return {"ok": True, "text": "\n".join(ls), "size": size, "mtime": p.stat().st_mtime}
    except Exception as e:
        return err(f"無法讀取：{e}")


def cron_get():
    rc, out, e = run(["crontab", "-l"])
    if rc != 0:
        if "no crontab" in (e + out).lower():
            return {"ok": True, "text": "", "exists": False}
        return err(explain(e or out))
    return {"ok": True, "text": out, "exists": True}


def cron_set(text):
    if text and not text.endswith("\n"):
        text += "\n"
    cur = cron_get()
    if cur.get("ok") and cur.get("text"):
        try:
            (BACKUP_DIR / "crontab").mkdir(parents=True, exist_ok=True)
            (BACKUP_DIR / "crontab" / f"crontab-{stamp()}.txt").write_text(cur["text"], "utf-8")
        except Exception:
            pass
    if not text.strip():
        rc, o, e = run(["crontab", "-r"])
        if rc != 0 and "no crontab" not in (o + e).lower():
            return err(explain(e or o))
        return {"ok": True}
    rc, o, e = run(["crontab", "-"], input_text=text)
    if rc != 0:
        return err(explain(e or o) + "\n\n提示：較新版 macOS 寫入 crontab 可能需要給「終端機」完整磁碟取用權限。")
    return {"ok": True}


def system_info():
    info = {"ok": True, "demo": DEMO, "isMac": IS_MAC, "home": str(HOME), "uid": UID, "user": USER,
            "euid": os.geteuid(), "version": APP_VERSION, "backupDir": str(BACKUP_DIR)}
    rc, o, _ = run(["sw_vers", "-productVersion"])
    info["macos"] = o.strip() if rc == 0 else "?"
    rc, o, e = run(["pmset", "-g", "sched"])
    info["pmset"] = (o or e).strip()
    cands = [shutil.which("python3"), "/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3", sys.executable]
    if DEMO:
        cands.insert(0, str(HOME / "Projects/stock/.venv/bin/python"))
    seen, py = set(), []
    for c in cands:
        if c and c not in seen and os.path.exists(c):
            seen.add(c)
            py.append(c)
    info["pythons"] = py
    info["appMode"] = APP_MODE
    info["prefs"] = load_prefs()
    info["scopes"] = {k: {"name": s["name"], "dir": str(s["dir"]), "exists": s["dir"].is_dir(),
                          "editable": is_editable(k), "system": s["system"], "domain": s["domain"]}
                      for k, s in SCOPES.items()}
    return info


def reveal(path, app=None):
    cmd = ["open", "-a", app, path] if app else ["open", "-R", path]
    rc, o, e = run(cmd)
    return {"ok": rc == 0, "error": e or o}


# ---------------------------------------------------------------- 示範模式
class DemoSim:
    def __init__(self, root):
        self.root = Path(root)
        self.state = {}
        self.disabled = {}
        self.cron = None
        self.seed()

    def w(self, path, d):
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as fh:
            plistlib.dump(d, fh, sort_keys=False)

    def seed(self):
        ua = SCOPES["user"]["dir"]
        ua.mkdir(parents=True, exist_ok=True)
        logs = HOME / "Library/Logs"
        logs.mkdir(parents=True, exist_ok=True)
        proj = HOME / "Projects/stock"
        (proj / ".venv/bin").mkdir(parents=True, exist_ok=True)
        py = proj / ".venv/bin/python"
        py.write_text("#!/bin/sh\n")
        py.chmod(0o755)
        (proj / "monitor.py").write_text("print('hi')\n")
        (proj / "daily_report.py").write_text("print('hi')\n")
        yt = HOME / "Projects/backup"
        yt.mkdir(parents=True, exist_ok=True)
        (yt / "sync.sh").write_text("#!/bin/sh\n")
        (yt / "sync.sh").chmod(0o755)
        self.w(ua / "com.example.stock-monitor.plist", {
            "Label": "com.example.stock-monitor",
            "ProgramArguments": [str(py), str(proj / "monitor.py")],
            "WorkingDirectory": str(proj),
            "StartCalendarInterval": [{"Weekday": i, "Hour": 8, "Minute": 45} for i in range(1, 6)],
            "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"},
            "StandardOutPath": str(logs / "com.example.stock-monitor.log"),
            "StandardErrorPath": str(logs / "com.example.stock-monitor.err.log"),
        })
        self.w(ua / "com.example.daily-report.plist", {
            "Label": "com.example.daily-report",
            "ProgramArguments": [str(py), str(proj / "daily_report.py")],
            "WorkingDirectory": str(proj),
            "StartCalendarInterval": {"Hour": 7, "Minute": 30},
            "StandardOutPath": str(logs / "com.example.daily-report.log"),
            "StandardErrorPath": str(logs / "com.example.daily-report.err.log"),
        })
        self.w(ua / "com.example.backup-sync.plist", {
            "Label": "com.example.backup-sync", "ProgramArguments": ["/bin/bash", str(yt / "sync.sh")],
            "StartInterval": 3600, "RunAtLoad": True,
            "StandardOutPath": str(logs / "com.example.backup-sync.log"),
        })
        self.w(ua / "com.example.dev-server.plist", {
            "Label": "com.example.dev-server", "ProgramArguments": ["/usr/local/bin/node", "~/Projects/web/server.js"],
            "KeepAlive": True,
        })
        self.w(ua / "com.example.inbox-watch.plist", {
            "Label": "com.example.inbox-watch", "ProgramArguments": ["/bin/zsh", "-lc", "echo 有新檔案 >> /tmp/inbox.log"],
            "WatchPaths": [str(HOME / "Downloads/Inbox")],
        })
        (ua / "broken-example.plist").write_text("<?xml version='1.0'?><plist><dict><key>Label</key>")
        (logs / "com.example.stock-monitor.log").write_text(
            "\n".join(f"2026-11-0{d} 08:45:0{d} [INFO] 抓取報價… 完成，共 12 筆" for d in range(1, 5)) + "\n")
        (logs / "com.example.stock-monitor.err.log").write_text("")
        (logs / "com.example.daily-report.log").write_text("2026-11-04 07:30:01 開始產生每日報告\n2026-11-04 07:30:03 呼叫 API 取得資料…\n")
        (logs / "com.example.daily-report.err.log").write_text(
            "Traceback (most recent call last):\n  File \"daily_report.py\", line 42, in <module>\n    resp.raise_for_status()\n"
            "requests.exceptions.HTTPError: 401 Client Error: Unauthorized\n")
        (logs / "com.example.backup-sync.log").write_text("[sync] 檢查 3 個資料夾…\n[sync] 已同步 12 個檔案\n")
        ga = SCOPES["global_agent"]["dir"]
        self.w(ga / "com.google.keystone.agent.plist", {
            "Label": "com.google.keystone.agent",
            "ProgramArguments": ["/Library/Application Support/Google/GoogleUpdater/Current/GoogleUpdater.app/Contents/MacOS/GoogleUpdater", "--wake"],
            "StartInterval": 3600, "RunAtLoad": True})
        gd = SCOPES["global_daemon"]["dir"]
        self.w(gd / "com.docker.vmnetd.plist", {
            "Label": "com.docker.vmnetd", "Program": "/Library/PrivilegedHelperTools/com.docker.vmnetd",
            "ProgramArguments": ["/Library/PrivilegedHelperTools/com.docker.vmnetd"], "KeepAlive": True, "RunAtLoad": True})
        aa = SCOPES["apple_agent"]["dir"]
        self.w(aa / "com.apple.Finder.plist", {"Label": "com.apple.Finder", "Program": "/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder", "KeepAlive": {"SuccessfulExit": False}, "LimitLoadToSessionType": "Aqua"})
        self.w(aa / "com.apple.softwareupdate_notify_agent.plist", {"Label": "com.apple.softwareupdate_notify_agent", "ProgramArguments": ["/System/Library/PrivateFrameworks/SoftwareUpdate.framework/Resources/softwareupdate_notify_agent"], "StartCalendarInterval": {"Hour": 3, "Minute": 15}})
        ad = SCOPES["apple_daemon"]["dir"]
        self.w(ad / "com.apple.backupd-helper.plist", {"Label": "com.apple.backupd-helper", "Program": "/System/Library/CoreServices/backupd.bundle/Contents/Resources/backupd-helper", "StartInterval": 3600})
        P = lambda d, n: str(d / n)
        self.state = {
            "com.example.stock-monitor": {"pid": None, "status": 0, "path": P(ua, "com.example.stock-monitor.plist"), "runs": 14},
            "com.example.daily-report": {"pid": None, "status": 1, "path": P(ua, "com.example.daily-report.plist"), "runs": 6},
            "com.example.backup-sync": {"pid": 4321, "status": 0, "path": P(ua, "com.example.backup-sync.plist"), "runs": 40},
            "com.google.keystone.agent": {"pid": None, "status": 0, "path": P(ga, "com.google.keystone.agent.plist"), "runs": 3},
            "com.docker.vmnetd": {"pid": 812, "status": 0, "path": P(gd, "com.docker.vmnetd.plist"), "runs": 1, "system": True},
            "com.apple.Finder": {"pid": 655, "status": 0, "path": P(aa, "com.apple.Finder.plist"), "runs": 1},
        }
        self.disabled = {"com.example.dev-server": True}
        self.cron = ("MAILTO=\"\"\n# 每天凌晨清理暫存\n0 3 * * * /usr/bin/find /tmp/myapp -mtime +7 -delete\n"
                     f"*/15 9-13 * * 1-5 /opt/homebrew/bin/python3 {HOME}/Projects/stock/quote.py >> /tmp/quote.log 2>&1\n"
                     f"#DISABLED# 30 22 * * 0 {HOME}/bin/weekly.sh\n")

    def run(self, cmd, inp):
        n = cmd[0]
        if n == "launchctl":
            return self.lc(cmd[1:])
        if n == "sw_vers":
            return 0, "26.1\n", ""
        if n == "pmset":
            return 0, "Repeating power events:\n  wakepoweron at 8:40AM weekdays only\n", ""
        if n == "crontab":
            if cmd[1] == "-l":
                return (1, "", f"crontab: no crontab for {USER}\n") if self.cron is None else (0, self.cron, "")
            if cmd[1] == "-r":
                self.cron = None
                return 0, "", ""
            self.cron = inp
            return 0, "", ""
        if n == "plutil":
            try:
                with open(cmd[-1], "rb") as fh:
                    plistlib.load(fh)
                return 0, f"{cmd[-1]}: OK\n", ""
            except Exception as e:
                return 1, f"{cmd[-1]}: {e}\n", ""
        if n == "open":
            return 0, "", ""
        return 127, "", f"示範模式不支援 {n}"

    def lc(self, a):
        sub = a[0]
        if sub == "list":
            lines = ["PID\tStatus\tLabel"]
            for lab, s in self.state.items():
                if s.get("system"):
                    continue
                lines.append(f"{s['pid'] if s['pid'] else '-'}\t{s['status']}\t{lab}")
            lines.append("-\t0\tcom.apple.softwareupdate_notify_agent")
            return 0, "\n".join(lines) + "\n", ""
        if sub == "print-disabled":
            body = "".join(f'\t"{k}" => {"disabled" if v else "enabled"}\n' for k, v in self.disabled.items())
            return 0, "disabled services = {\n" + body + "}\n", ""
        if sub == "bootstrap":
            path = a[2]
            try:
                with open(path, "rb") as fh:
                    d = plistlib.load(fh)
            except Exception:
                return 5, "", "Bootstrap failed: 5: Input/output error\n"
            lab = d.get("Label")
            if lab in self.state or self.disabled.get(lab):
                return 5, "", "Bootstrap failed: 5: Input/output error\n"
            self.state[lab] = {"pid": 5000 + len(self.state) if d.get("KeepAlive") or d.get("RunAtLoad") else None,
                               "status": 0, "path": path, "runs": 1 if d.get("RunAtLoad") else 0,
                               "system": a[1] == "system"}
            return 0, "", ""
        lab = a[-1].split("/")[-1]
        s = self.state.get(lab)
        if sub == "bootout":
            if not s:
                return 3, "", "Boot-out failed: 3: No such process\n"
            del self.state[lab]
            return 0, "", ""
        if sub in ("enable", "disable"):
            self.disabled[lab] = sub == "disable"
            return 0, "", ""
        if sub == "kickstart":
            if not s:
                return 113, "", f'Could not find service "{lab}" in domain for user gui: {UID}\n'
            s["runs"] = s.get("runs", 0) + 1
            s["status"] = 0
            try:
                with open(s["path"], "rb") as fh:
                    d = plistlib.load(fh)
                if d.get("StandardOutPath"):
                    with open(d["StandardOutPath"], "a") as lf:
                        lf.write(time.strftime("%Y-%m-%d %H:%M:%S") + " [示範] 手動執行完成\n")
            except Exception:
                pass
            return 0, "", ""
        if sub == "kill":
            if not s:
                return 113, "", "Could not find service\n"
            if s["pid"]:
                s["pid"], s["status"] = None, -15
            return 0, "", ""
        if sub == "print":
            if not s:
                return 113, "", f'Could not find service "{lab}" in domain for user gui: {UID}\n'
            try:
                with open(s["path"], "rb") as fh:
                    d = plistlib.load(fh)
            except Exception:
                d = {}
            args = d.get("ProgramArguments", [])
            argtxt = "".join(f"\t\t{x}\n" for x in args)
            st = "running" if s["pid"] else "not running"
            pidline = f"\tpid = {s['pid']}\n" if s["pid"] else ""
            return 0, (f"{a[-1]} = {{\n\tactive count = {1 if s['pid'] else 0}\n\tpath = {s['path']}\n"
                       f"\ttype = {'LaunchDaemon' if s.get('system') else 'LaunchAgent'}\n\tstate = {st}\n\n"
                       f"\tprogram = {d.get('Program') or (args[0] if args else '')}\n\targuments = {{\n{argtxt}\t}}\n\n"
                       f"\tstdout path = {d.get('StandardOutPath', '/dev/null')}\n"
                       f"\tstderr path = {d.get('StandardErrorPath', '/dev/null')}\n"
                       f"\tdefault environment = {{\n\t\tPATH => /usr/bin:/bin:/usr/sbin:/sbin\n\t}}\n\n"
                       f"\tdomain = gui/{UID} [100005]\n\tasid = 100005\n\tminimum runtime = 10\n\texit timeout = 5\n"
                       f"\truns = {s.get('runs', 0)}\n{pidline}\tlast exit code = {s['status']}\n}}\n"), ""
        return 1, "", f"示範模式不支援 launchctl {sub}"



# ---------------------------------------------------------------- App 模式（.app 啟動）
def load_prefs():
    try:
        return {"appWindow": True, **json.loads(PREFS_FILE.read_text("utf-8"))}
    except Exception:
        return {"appWindow": True}


def save_prefs(body):
    p = load_prefs()
    if "appWindow" in body:
        p["appWindow"] = bool(body["appWindow"])
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    PREFS_FILE.write_text(json.dumps(p), "utf-8")
    return {"ok": True, "prefs": p}


def read_state():
    try:
        return json.loads(STATE_FILE.read_text("utf-8"))
    except Exception:
        return None


def write_state():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"port": PORT, "token": TOKEN, "pid": os.getpid()}), "utf-8")
    os.chmod(str(tmp), 0o600)
    os.replace(str(tmp), str(STATE_FILE))


def clear_state():
    st = read_state()
    if st and st.get("pid") == os.getpid():
        try:
            STATE_FILE.unlink()
        except Exception:
            pass


def ping(st):
    import urllib.request
    try:
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(f"http://127.0.0.1:{st['port']}/api/ping", headers={"X-Token": st["token"]})
        with op.open(req, timeout=1.5) as r:
            return r.status == 200
    except Exception:
        return False


def open_ui(url):
    """優先用 Chrome/Edge/Brave 的 --app 模式開成獨立視窗，否則用預設瀏覽器。"""
    if IS_MAC:
        if load_prefs().get("appWindow", True):
            for app in ("Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium"):
                if any(Path(d, app + ".app").exists() for d in ("/Applications", str(Path.home() / "Applications"))):
                    if subprocess.call(["open", "-na", app, "--args", f"--app={url}", "--window-size=1440,920"]) == 0:
                        return
        if subprocess.call(["open", url]) == 0:
            return
    webbrowser.open(url)


def alert(msg):
    print(msg, flush=True)
    if IS_MAC:
        subprocess.call(["osascript", "-e", f'display alert "Mac 排程管理器" message {json.dumps(msg)} as critical'])


def launch(extra_args):
    """App 入口：已在執行就直接開視窗；否則在背景啟動伺服器再開視窗。"""
    st = read_state()
    if st and ping(st):
        open_ui(f"http://127.0.0.1:{st['port']}/?t={st['token']}")
        return
    try:
        STATE_FILE.unlink()
    except Exception:
        pass
    APP_LOG.parent.mkdir(parents=True, exist_ok=True)
    logf = open(APP_LOG, "a")
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "--serve", "--no-browser"] + extra_args,
                     stdout=logf, stderr=logf, stdin=subprocess.DEVNULL, start_new_session=True, cwd=str(Path.home()))
    for _ in range(80):
        time.sleep(0.1)
        st = read_state()
        if st and ping(st):
            open_ui(f"http://127.0.0.1:{st['port']}/?t={st['token']}")
            return
    alert(f"背景程式啟動失敗，請查看日誌：{APP_LOG}")


def watchdog(idle):
    while True:
        time.sleep(10)
        if time.time() - LAST_SEEN[0] > idle:
            print(f"閒置超過 {idle} 秒，自動結束。", flush=True)
            SERVER.shutdown()
            return

# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "MacScheduler/" + APP_VERSION

    def log_message(self, *a):
        pass

    def _host_ok(self):
        return self.headers.get("Host", "") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def _send(self, code, obj=None, body=None, ctype="application/json; charset=utf-8"):
        data = body if body is not None else json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def _auth(self):
        return secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"ok": False, "error": "bad host"})
        u = urlparse(self.path)
        qs = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/":
            if not secrets.compare_digest(qs.get("t", ""), TOKEN):
                return self._send(403, body=FORBIDDEN_HTML.encode("utf-8"), ctype="text/html; charset=utf-8")
            return self._send(200, body=INDEX_HTML.encode("utf-8"), ctype="text/html; charset=utf-8")
        LAST_SEEN[0] = time.time()
        if u.path == "/favicon.ico":
            return self._send(204, body=b"")
        if not u.path.startswith("/api/") or not self._auth():
            return self._send(403, {"ok": False, "error": "forbidden"})
        try:
            p = u.path
            if p == "/api/ping":
                r = {"ok": True, "appMode": APP_MODE}
            elif p == "/api/system":
                r = system_info()
            elif p == "/api/jobs":
                r = {"ok": True, "jobs": list_jobs(qs.get("apple") == "1"), "time": time.time()}
            elif p == "/api/job":
                r = get_job(qs.get("path", ""))
            elif p == "/api/print":
                r = print_job(qs.get("path", ""))
            elif p == "/api/log":
                r = tail(qs.get("path", ""), int(qs.get("lines", "200")))
            elif p == "/api/cron":
                r = cron_get()
            else:
                return self._send(404, {"ok": False, "error": "not found"})
            self._send(200, r)
        except Exception as e:
            self._send(500, {"ok": False, "error": f"{e}\n{traceback.format_exc()}"})

    def do_POST(self):
        if not self._host_ok() or not self._auth():
            return self._send(403, {"ok": False, "error": "forbidden"})
        LAST_SEEN[0] = time.time()
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n > 5 * 1024 * 1024:
                return self._send(413, {"ok": False, "error": "too large"})
            body = json.loads(self.rfile.read(n) or b"{}")
            p = urlparse(self.path).path
            if p == "/api/action":
                r = do_action(body.get("path", ""), body.get("action", ""))
            elif p == "/api/save":
                r = save_job(body)
            elif p == "/api/lint":
                r = api_lint(body)
            elif p == "/api/cron":
                r = cron_set(body.get("text", ""))
            elif p == "/api/reveal":
                r = reveal(body.get("path", ""), body.get("app"))
            elif p == "/api/prefs":
                r = save_prefs(body)
            elif p == "/api/shutdown":
                threading.Timer(0.3, lambda: SERVER and SERVER.shutdown()).start()
                r = {"ok": True}
            else:
                return self._send(404, {"ok": False, "error": "not found"})
            self._send(200, r)
        except Exception as e:
            self._send(500, {"ok": False, "error": f"{e}\n{traceback.format_exc()}"})


FORBIDDEN_HTML = """<!doctype html><meta charset="utf-8"><title>Mac 排程管理器</title>
<body style="font-family:-apple-system,sans-serif;padding:40px">
<h2>需要權杖</h2><p>請使用終端機啟動時顯示的完整網址（含 <code>?t=…</code>）開啟。</p></body>"""

INDEX_HTML = r"""<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Mac 排程管理器</title>
<style>
:root{--bg:#f5f6f8;--panel:#fff;--text:#1d2129;--muted:#6b7280;--border:#e3e6eb;--accent:#2563eb;--accent-weak:#e8efff;--green:#15803d;--green-bg:#dcfce7;--blue:#1d4ed8;--blue-bg:#dbeafe;--orange:#b45309;--orange-bg:#fef3c7;--red:#b91c1c;--red-bg:#fee2e2;--gray:#4b5563;--gray-bg:#eef0f3;--code:#f2f4f7;--shadow:0 10px 40px rgba(0,0,0,.14)}
@media (prefers-color-scheme:dark){:root{--bg:#0f1115;--panel:#181b21;--text:#e6e8ec;--muted:#9aa1ad;--border:#2a2f3a;--accent:#5b8cff;--accent-weak:#1d2742;--green:#4ade80;--green-bg:#123020;--blue:#93b4ff;--blue-bg:#1a2848;--orange:#fbbf24;--orange-bg:#3a2a0c;--red:#fca5a5;--red-bg:#3d1515;--gray:#b6bcc6;--gray-bg:#252a33;--code:#12151b;--shadow:0 10px 40px rgba(0,0,0,.55)}}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;font:14px/1.55 -apple-system,BlinkMacSystemFont,"PingFang TC","Noto Sans TC","Helvetica Neue",sans-serif;background:var(--bg);color:var(--text)}
code,pre,textarea.mono,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12.5px}
header{position:sticky;top:0;z-index:20;display:flex;align-items:center;gap:20px;padding:10px 20px;background:var(--panel);border-bottom:1px solid var(--border)}
.brand{font-weight:700;font-size:16px;white-space:nowrap}
nav{display:flex;gap:4px}
nav button{border:0;background:none;color:var(--muted);padding:7px 12px;border-radius:8px;font:inherit;cursor:pointer}
nav button:hover{background:var(--gray-bg);color:var(--text)}
nav button.on{background:var(--accent-weak);color:var(--accent);font-weight:600}
.hdr-right{margin-left:auto;display:flex;gap:8px;align-items:center}
main{padding:18px 20px 60px;max-width:1500px;margin:0 auto}
.btn{border:1px solid var(--border);background:var(--panel);color:var(--text);padding:6px 12px;border-radius:8px;font:inherit;cursor:pointer;white-space:nowrap}
.btn:hover{border-color:var(--accent);color:var(--accent)}
.btn.primary{background:var(--accent);border-color:var(--accent);color:#fff}
.btn.primary:hover{filter:brightness(1.08);color:#fff}
.btn.danger{color:var(--red)}.btn.danger:hover{border-color:var(--red)}
.btn.sm{padding:3px 9px;font-size:12.5px}
.btn:disabled{opacity:.45;cursor:not-allowed}
.icon{border:0;background:none;color:var(--muted);cursor:pointer;font-size:14px;padding:2px 6px;border-radius:6px}
.icon:hover{background:var(--gray-bg);color:var(--red)}
input[type=text],input[type=search],input[type=number],input:not([type]),select,textarea{font:inherit;color:var(--text);background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:6px 9px;width:100%}
input:focus,select:focus,textarea:focus{outline:2px solid var(--accent-weak);border-color:var(--accent)}
textarea{resize:vertical;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px}
.chk{display:inline-flex;align-items:center;gap:6px;cursor:pointer;white-space:nowrap}
.chk input{width:auto}
.badge{display:inline-block;font-size:11.5px;padding:1px 8px;border-radius:99px;font-weight:600;vertical-align:middle}
.pill{display:inline-block;font-size:12px;padding:2px 9px;border-radius:99px;font-weight:600;white-space:nowrap}
.green{background:var(--green-bg);color:var(--green)}.blue{background:var(--blue-bg);color:var(--blue)}.orange{background:var(--orange-bg);color:var(--orange)}.red{background:var(--red-bg);color:var(--red)}.gray{background:var(--gray-bg);color:var(--gray)}
.tag{display:inline-block;background:var(--gray-bg);border-radius:6px;padding:1px 7px;margin:1px 2px 1px 0;font-size:12.5px;white-space:nowrap}
.muted{color:var(--muted)}.sub{color:var(--muted);font-size:12px}
.ok{color:var(--green);font-weight:600}.bad{color:var(--red);font-weight:600}
.stats{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin-bottom:14px}
.stat{background:var(--panel);border:1px solid var(--border);border-radius:12px;padding:12px 16px;cursor:pointer}
.stat:hover{border-color:var(--accent)}
.stat .n{font-size:24px;font-weight:700}.stat .t{color:var(--muted);font-size:12.5px}
.toolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
.toolbar #q{max-width:300px}.toolbar select{width:auto}
.chips{display:flex;gap:6px;flex-wrap:wrap}
.chip{border:1px solid var(--border);background:var(--panel);border-radius:99px;padding:3px 11px;font-size:12.5px;cursor:pointer;color:var(--muted)}
.chip.on{background:var(--accent-weak);border-color:var(--accent);color:var(--accent);font-weight:600}
.card{background:var(--panel);border:1px solid var(--border);border-radius:12px}
.tablewrap{background:var(--panel);border:1px solid var(--border);border-radius:12px;overflow:auto}
table{border-collapse:collapse;width:100%}
th{text-align:left;font-size:12px;color:var(--muted);font-weight:600;padding:9px 12px;border-bottom:1px solid var(--border);white-space:nowrap;background:var(--panel);position:sticky;top:0}
td{padding:9px 12px;border-bottom:1px solid var(--border);vertical-align:top}
tr:last-child td{border-bottom:0}
table.jobs tbody tr{cursor:pointer}table.jobs tbody tr:hover{background:var(--gray-bg)}
td.name .lbl{font-weight:600;word-break:break-all}
td.prog code{font-size:12px;color:var(--muted)}
td.acts{white-space:nowrap;text-align:right}
td.empty{text-align:center;color:var(--muted);padding:40px}
#drawer-bg{position:fixed;inset:0;background:rgba(0,0,0,.28);z-index:40;display:none}
#drawer{position:fixed;top:0;right:0;bottom:0;width:min(820px,96vw);background:var(--panel);z-index:41;box-shadow:var(--shadow);transform:translateX(105%);transition:transform .2s;display:flex;flex-direction:column}
body.drawer-open #drawer{transform:none}body.drawer-open #drawer-bg{display:block}
.dh{padding:14px 20px 0;border-bottom:1px solid var(--border)}
.dh .title{display:flex;align-items:center;gap:10px}
.dh h2{margin:0;font-size:17px;word-break:break-all}
.dtabs{display:flex;gap:2px;margin-top:10px}
.dtabs button{border:0;background:none;padding:8px 13px;font:inherit;color:var(--muted);cursor:pointer;border-bottom:2px solid transparent}
.dtabs button.on{color:var(--accent);border-color:var(--accent);font-weight:600}
.db{flex:1;overflow:auto;padding:18px 20px}
.df{border-top:1px solid var(--border);padding:12px 20px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.kv{display:grid;grid-template-columns:130px 1fr;gap:8px 14px;margin:0 0 16px}
.kv dt{color:var(--muted);font-size:13px}.kv dd{margin:0;word-break:break-all}
.actions{display:flex;flex-wrap:wrap;gap:8px;margin:4px 0 18px}
h3{font-size:14px;margin:20px 0 8px}
pre{background:var(--code);border:1px solid var(--border);border-radius:10px;padding:12px;overflow:auto;white-space:pre-wrap;word-break:break-all;margin:0}
pre.log{max-height:calc(100vh - 280px);min-height:240px}
.err-line{color:var(--red)}
.sec{border:1px solid var(--border);border-radius:12px;padding:14px 16px 6px;margin-bottom:14px}
.sec>.st{font-weight:700;margin-bottom:10px;display:flex;align-items:center;gap:8px}
.fld{display:grid;grid-template-columns:170px 1fr;gap:12px;margin-bottom:12px;align-items:start}
.fld>label{padding-top:6px;font-size:13px}
.fld>label small{display:block;color:var(--muted);font-family:ui-monospace,Menlo,monospace;font-size:11px}
.help{color:var(--muted);font-size:12px;margin-top:4px}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
table.cal td,table.cal th{padding:4px 6px;border:0}table.cal select{width:auto;min-width:64px}
details.helper{background:var(--accent-weak);border-radius:10px;padding:10px 14px;margin-bottom:14px}
details.helper summary{cursor:pointer;font-weight:600;color:var(--accent)}
details.helper .fld{margin-top:10px}
.lint{display:flex;flex-direction:column;gap:6px;font-size:13px}
.lw{padding:6px 10px;border-radius:8px}.lw.error{background:var(--red-bg);color:var(--red)}.lw.warn{background:var(--orange-bg);color:var(--orange)}.lw.info{background:var(--gray-bg);color:var(--gray)}
.lint.ok{color:var(--green);font-size:13px}
#modal{position:fixed;inset:0;background:rgba(0,0,0,.35);z-index:60;display:none;align-items:center;justify-content:center}
#modal.show{display:flex}
.mbox{background:var(--panel);border-radius:14px;box-shadow:var(--shadow);width:min(640px,94vw);max-height:90vh;display:flex;flex-direction:column}
.mhead{padding:14px 18px;border-bottom:1px solid var(--border);font-size:15px}
#modal-body{padding:16px 18px;overflow:auto}
#modal-foot{padding:12px 18px;border-top:1px solid var(--border);display:flex;justify-content:flex-end;gap:8px}
#toasts{position:fixed;bottom:18px;right:18px;z-index:80;display:flex;flex-direction:column;gap:8px;max-width:440px}
.toast{background:var(--panel);border:1px solid var(--border);border-left:4px solid var(--green);border-radius:10px;padding:10px 14px;box-shadow:var(--shadow);font-size:13px;white-space:pre-wrap}
.toast.err{border-left-color:var(--red)}.toast.warn{border-left-color:var(--orange)}
.tpl-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.tpl{border:1px solid var(--border);border-radius:10px;padding:12px;cursor:pointer}
.tpl:hover{border-color:var(--accent);background:var(--accent-weak)}
.tpl b{display:block;margin-bottom:2px}
#conn-lost{position:fixed;top:0;left:0;right:0;z-index:90;background:var(--red);color:#fff;padding:10px 20px;font-weight:600;text-align:center}
.tl-day{margin:18px 0 6px;font-weight:700}
.tl-item{display:grid;grid-template-columns:70px 1fr auto;gap:12px;padding:8px 14px;border-bottom:1px solid var(--border);align-items:center;cursor:pointer}
.tl-item:hover{background:var(--gray-bg)}.tl-item:last-child{border-bottom:0}
.tl-item .tm{font-weight:700;font-variant-numeric:tabular-nums}
.tl-item.inactive{opacity:.5}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.box{padding:16px}
.banner{background:var(--accent-weak);border-radius:10px;padding:10px 14px;margin-bottom:14px;font-size:13px}
.cheat td{padding:6px 10px;font-size:13px}.cheat td:first-child{white-space:nowrap}
ul.tips{margin:0;padding-left:20px}ul.tips li{margin-bottom:6px}
@media (max-width:900px){.stats{grid-template-columns:repeat(2,1fr)}.fld{grid-template-columns:1fr}.grid2,.tpl-grid{grid-template-columns:1fr}header{flex-wrap:wrap}}
</style></head>
<body>
<header>
  <div class="brand">⏱ Mac 排程管理器 <span id="demo-badge" class="badge orange" hidden>示範模式</span></div>
  <nav id="tabs">
    <button data-tab="jobs" class="on">排程工作</button>
    <button data-tab="timeline">即將執行</button>
    <button data-tab="cron">Cron</button>
    <button data-tab="system">系統與說明</button>
  </nav>
  <div class="hdr-right">
    <span class="sub" id="last-upd"></span>
    <button class="btn" id="btn-refresh" title="重新整理">↻ 重新整理</button>
    <button class="btn primary" id="btn-new">＋ 新增排程</button>
    <button class="btn" id="btn-quit" title="結束背景程式">⏻</button>
  </div>
</header>
<main>
  <section id="tab-jobs">
    <div class="stats" id="stats"></div>
    <div class="toolbar">
      <input id="q" type="search" placeholder="搜尋名稱、程式、路徑…">
      <div id="scope-chips" class="chips"></div>
      <select id="st-filter">
        <option value="all">全部狀態</option><option value="running">執行中</option><option value="loaded">已載入</option>
        <option value="unloaded">未載入</option><option value="failed">上次失敗</option><option value="disabled">已停用</option><option value="err">解析失敗</option>
      </select>
      <label class="chk"><input type="checkbox" id="apple-toggle"> 顯示 Apple 系統項目</label>
    </div>
    <div class="tablewrap"><table class="jobs">
      <thead><tr><th>狀態</th><th>名稱</th><th>觸發條件</th><th>下次執行</th><th>程式</th><th>PID</th><th>上次結束碼</th><th></th></tr></thead>
      <tbody id="jobs-body"><tr><td colspan="8" class="empty">載入中…</td></tr></tbody>
    </table></div>
  </section>
  <section id="tab-timeline" hidden></section>
  <section id="tab-cron" hidden></section>
  <section id="tab-system" hidden></section>
</main>
<div id="drawer-bg"></div>
<aside id="drawer"></aside>
<div id="modal"><div class="mbox"><div class="mhead"><b id="modal-title"></b></div><div id="modal-body"></div><div id="modal-foot"></div></div></div>
<div id="conn-lost" hidden>⚠️ 與背景程式的連線中斷（可能已結束）。請重新開啟「Mac 排程管理器」App，或重新執行 python3 mac_scheduler.py。</div>
<div id="toasts"></div>
<script>
'use strict';
const TOKEN=new URLSearchParams(location.search).get('t')||'';
const $=(s,r=document)=>r.querySelector(s), $$=(s,r=document)=>[...r.querySelectorAll(s)];
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const clone=o=>JSON.parse(JSON.stringify(o??{}));
const pad=n=>String(n).padStart(2,'0');
async function api(path,body){
  const opt={method:body!==undefined?'POST':'GET',headers:{'X-Token':TOKEN}};
  if(body!==undefined){opt.headers['Content-Type']='application/json';opt.body=JSON.stringify(body)}
  const r=await fetch(path,opt);let j;
  try{j=await r.json()}catch(e){throw {error:'伺服器回應無法解析（HTTP '+r.status+'）'}}
  if(!r.ok) throw j; return j;
}
const S={tab:'jobs',jobs:[],sys:null,apple:false,q:'',scopes:new Set(['user','global_agent','global_daemon','apple_agent','apple_daemon']),status:'all',
  sel:null,dtab:'overview',ed:null,calRows:[],xml:'',xmlDirty:false,edDirty:false,lint:[],cronText:'',cronOrig:'',cronExists:false,cronRaw:false,range:72,onlyLoaded:false,logTimer:null};

/* ---------- UI helpers ---------- */
function toast(msg,type='ok',ms=3800){const d=document.createElement('div');d.className='toast '+type;d.textContent=msg;$('#toasts').appendChild(d);setTimeout(()=>d.remove(),ms)}
function modal(title,html,buttons){return new Promise(res=>{const m=$('#modal');$('#modal-title').textContent=title;$('#modal-body').innerHTML=html;const f=$('#modal-foot');f.innerHTML='';
  (buttons||[{t:'關閉',v:null}]).forEach(b=>{const e=document.createElement('button');e.className='btn '+(b.cls||'');e.textContent=b.t;e.onclick=()=>{m.classList.remove('show');res(b.v)};f.appendChild(e)});m.classList.add('show')})}
const confirmBox=(t,h,ok='確定',cls='danger')=>modal(t,h,[{t:'取消',v:false},{t:ok,v:true,cls}]);
async function copyText(t){try{await navigator.clipboard.writeText(t);toast('已複製')}catch(e){const a=document.createElement('textarea');a.value=t;document.body.appendChild(a);a.select();document.execCommand('copy');a.remove();toast('已複製')}}
function showSudo(cmds,msg){const txt=cmds.join('\n');
  modal('需要管理員權限',`<p>${esc(msg||'請在終端機執行下列指令：')}</p><pre class="mono">${esc(txt)}</pre><p class="sub">執行時會要求輸入你的 Mac 登入密碼。完成後按「重新整理」。</p>`,
  [{t:'關閉',v:0},{t:'複製指令',v:1,cls:'primary'}]).then(v=>{if(v)copyText(txt)})}

/* ---------- schedule logic ---------- */
const WD=['日','一','二','三','四','五','六','日'];
const CAL_KEYS=['Month','Day','Weekday','Hour','Minute'];
function calEntries(p){const c=p&&p.StartCalendarInterval;if(!c)return[];return(Array.isArray(c)?c:[c]).filter(x=>x&&typeof x==='object')}
function wdText(u){const s=u.join(',');if(s==='1,2,3,4,5')return'平日（週一～五）';if(s==='0,6')return'週末';if(u.length===7)return'每天';return'週'+u.map(i=>WD[i]).join('、')}
function timeStr(e){const H=e.Hour,M=e.Minute;if(H!=null&&M!=null)return pad(H)+':'+pad(M);if(H!=null)return pad(H)+':00–'+pad(H)+':59 每分鐘';if(M!=null)return'每小時第 '+M+' 分';return'每分鐘'}
function describeCal(entries){
  const groups=new Map();
  for(const e of entries){const k=JSON.stringify([e.Month,e.Day,e.Hour,e.Minute]);if(!groups.has(k))groups.set(k,{e,wds:[],all:false});const g=groups.get(k);if(e.Weekday!=null)g.wds.push(e.Weekday%7);else g.all=true}
  const out=[];
  for(const {e,wds,all} of groups.values()){
    let d='';
    if(e.Month!=null)d+=e.Month+' 月 ';
    if(e.Day!=null)d+=(e.Month!=null?'':'每月 ')+e.Day+' 日 ';
    if(!all&&wds.length){const u=[...new Set(wds)].sort((a,b)=>a-b);d+=(e.Day!=null?'或 ':'')+wdText(u)+' '}
    if(!d&&e.Hour!=null)d='每天 ';
    out.push((d+timeStr(e)).trim());
  }
  return out;
}
function fmtSec(s){s=+s;if(!s)return'—';if(s%86400===0)return s/86400+' 天';if(s%3600===0)return s/3600+' 小時';if(s%60===0)return s/60+' 分鐘';return s+' 秒'}
function describeSchedule(p){
  if(!p)return['—'];const out=describeCal(calEntries(p));
  if(p.StartInterval)out.push('每 '+fmtSec(p.StartInterval));
  if(p.RunAtLoad)out.push('載入／登入時');
  if(p.KeepAlive===true)out.push('常駐（結束即重啟）');else if(p.KeepAlive&&typeof p.KeepAlive==='object')out.push('條件式常駐');
  if(p.WatchPaths&&p.WatchPaths.length)out.push('監看 '+p.WatchPaths.length+' 個路徑');
  if(p.QueueDirectories&&p.QueueDirectories.length)out.push('佇列資料夾');
  if(p.StartOnMount)out.push('掛載磁碟時');
  if(!out.length)out.push('無觸發（手動）');
  return out;
}
function matchDay(e,d){
  if(e.Month!=null&&d.getMonth()+1!==e.Month)return false;
  const dayOk=e.Day==null||d.getDate()===e.Day, wdOk=e.Weekday==null||(e.Weekday%7)===d.getDay();
  if(e.Day!=null&&e.Weekday!=null)return dayOk||wdOk;
  return dayOk&&wdOk;
}
function* calRuns(entries,from,until){
  const day=new Date(from);day.setHours(0,0,0,0);
  while(day<=until){
    const ts=new Set();
    for(const e of entries){if(!matchDay(e,day))continue;
      const hs=e.Hour!=null?[e.Hour]:[...Array(24).keys()], ms=e.Minute!=null?[e.Minute]:[...Array(60).keys()];
      for(const h of hs)for(const m of ms)ts.add(h*60+m)}
    for(const t of [...ts].sort((a,b)=>a-b)){const d=new Date(day);d.setHours(Math.floor(t/60),t%60,0,0);if(d>from&&d<=until)yield d}
    day.setDate(day.getDate()+1);
  }
}
function nextRuns(p,n=1){const e=calEntries(p);if(!e.length)return[];const out=[];const now=new Date();for(const d of calRuns(e,now,new Date(now.getTime()+400*864e5))){out.push(d);if(out.length>=n)break}return out}
function fmtWhen(d){const now=new Date();const a=new Date(now);a.setHours(0,0,0,0);const b=new Date(d);b.setHours(0,0,0,0);const diff=Math.round((b-a)/864e5);
  const pre=diff===0?'今天':diff===1?'明天':diff===2?'後天':(d.getMonth()+1)+'/'+d.getDate()+'（'+WD[d.getDay()]+'）';return pre+' '+pad(d.getHours())+':'+pad(d.getMinutes())}
function fmtRel(d){const m=Math.max(0,Math.round((d-new Date())/6e4));if(m<60)return m+' 分鐘後';const h=Math.floor(m/60);if(h<48)return h+' 小時 '+(m%60)+' 分後';return Math.floor(h/24)+' 天後'}
function fmtTime(ts){if(!ts)return'—';const d=new Date(ts*1000);return d.getFullYear()+'/'+pad(d.getMonth()+1)+'/'+pad(d.getDate())+' '+pad(d.getHours())+':'+pad(d.getMinutes())}
function fmtSize(n){if(n<1024)return n+' B';if(n<1048576)return(n/1024).toFixed(1)+' KB';return(n/1048576).toFixed(1)+' MB'}
const EXIT={'0':'正常結束','1':'一般錯誤：程式本身回報錯誤，請看錯誤日誌','2':'參數或用法錯誤','78':'EX_CONFIG：常見於找不到執行檔、路徑錯誤或權限不足','126':'找到檔案但無法執行（權限）','127':'找不到指令','-9':'被 SIGKILL 強制終止','-15':'被 SIGTERM 終止（例如手動停止）','-6':'SIGABRT 異常中止','-11':'SIGSEGV 程式當掉'};
function progOf(p){const a=Array.isArray(p.ProgramArguments)?p.ProgramArguments:[];const exe=p.Program||a[0]||'';const rest=a.slice(1);
  const base=s=>{s=String(s);return s.includes('/')?s.split('/').pop():s};const short=[base(exe),...rest.map(base)].join(' ').trim();
  return{short:short.length>60?short.slice(0,57)+'…':(short||'—'),full:[exe,...rest].join(' ')}}
function statusOf(j){
  if(j.error)return{k:'err',t:'解析失敗',c:'red'};
  if(j.disabledOverride)return{k:'disabled',t:'已停用',c:'gray'};
  if(j.loaded===null||j.loaded===undefined)return{k:'unknown',t:'狀態未知',c:'gray'};
  if(j.pid)return{k:'running',t:'執行中',c:'green'};
  if(j.loaded&&j.lastExit)return{k:'failed',t:'上次失敗',c:'orange'};
  if(j.loaded)return{k:'loaded',t:'已載入',c:'blue'};
  return{k:'unloaded',t:'未載入',c:'gray'};
}
const isApple=j=>j.scope.startsWith('apple');

/* ---------- jobs tab ---------- */
async function loadSys(){S.sys=await api('/api/system');$('#demo-badge').hidden=!S.sys.demo}
async function loadJobs(silent){
  try{const r=await api('/api/jobs'+(S.apple?'?apple=1':''));S.jobs=r.jobs;$('#last-upd').textContent='更新於 '+new Date().toLocaleTimeString('zh-TW',{hour12:false})}
  catch(e){if(!silent)toast(e.error||'讀取失敗','err');return}
  renderJobs();if(S.tab==='timeline')renderTimeline();
}
function matchStatus(j){const st=statusOf(j).k;switch(S.status){case'all':return true;case'loaded':return!!j.loaded;case'unloaded':return j.loaded===false;default:return st===S.status}}
function matchQ(j){if(!S.q)return true;const q=S.q.toLowerCase();return(j.label+' '+j.path+' '+JSON.stringify(j.plist||{})).toLowerCase().includes(q)}
function renderJobs(){
  const base=S.jobs.filter(j=>S.apple||!isApple(j));
  const cnt=k=>base.filter(j=>statusOf(j).k===k).length;
  $('#stats').innerHTML=[['all','全部',base.length],['running','執行中',cnt('running')],['loaded','已載入',base.filter(j=>j.loaded).length],['failed','上次失敗',cnt('failed')],['disabled','已停用',cnt('disabled')]]
    .map(([k,t,n])=>`<div class="stat" data-st="${k}"><div class="n">${n}</div><div class="t">${t}</div></div>`).join('');
  const sc=S.sys?S.sys.scopes:{};
  $('#scope-chips').innerHTML=Object.entries(sc).filter(([k,v])=>v.exists&&(S.apple||!v.system)).map(([k,v])=>{const n=S.jobs.filter(j=>j.scope===k).length;
    return`<span class="chip ${S.scopes.has(k)?'on':''}" data-scope="${k}">${esc(v.name)} ${n}</span>`}).join('');
  const list=base.filter(j=>S.scopes.has(j.scope)&&matchQ(j)&&matchStatus(j));
  $('#jobs-body').innerHTML=list.length?list.map(j=>{const st=statusOf(j);const p=j.plist||{};const nx=nextRuns(p)[0];const pr=progOf(p);
    return`<tr data-path="${esc(j.path)}">
      <td><span class="pill ${st.c}">${st.t}</span></td>
      <td class="name"><div class="lbl">${esc(j.label)}</div><div class="sub">${esc(j.scopeName)} · ${esc(j.file)}</div></td>
      <td>${j.error?'<span class="bad">'+esc(j.error.slice(0,60))+'</span>':describeSchedule(p).map(s=>`<span class="tag">${esc(s)}</span>`).join('')}</td>
      <td>${nx?`<div>${fmtWhen(nx)}</div><div class="sub">${fmtRel(nx)}</div>`:(p.StartInterval&&j.loaded?'<span class="sub">每 '+fmtSec(p.StartInterval)+'</span>':'<span class="muted">—</span>')}</td>
      <td class="prog" title="${esc(pr.full)}"><code>${esc(pr.short)}</code></td>
      <td>${j.pid??'<span class="muted">—</span>'}</td>
      <td>${exitCell(j.lastExit)}</td>
      <td class="acts">${quickActs(j)}</td></tr>`}).join(''):`<tr><td colspan="8" class="empty">沒有符合條件的排程${S.jobs.length?'':'。按右上角「＋ 新增排程」建立第一個吧！'}</td></tr>`;
}
function exitCell(c){if(c===null||c===undefined)return'<span class="muted">—</span>';return c===0?'<span class="ok">0</span>':`<span class="bad" title="${esc(EXIT[String(c)]||'')}">${c}</span>`}
function quickActs(j){if(j.error||isApple(j))return'';const p=esc(j.path);
  if(j.loaded)return`<button class="btn sm" data-act="start" data-path="${p}" title="立即執行一次">▶ 執行</button> <button class="btn sm" data-act="unload" data-path="${p}">卸載</button>`;
  if(j.disabledOverride)return`<button class="btn sm" data-act="enable" data-path="${p}">啟用</button>`;
  return`<button class="btn sm" data-act="load" data-path="${p}">載入</button>`}

const ACT_NAME={load:'載入',unload:'卸載',reload:'重新載入',start:'立即執行',restart:'重新啟動',stop:'停止',enable:'啟用',disable:'停用',delete:'刪除'};
async function act(path,action){
  const j=S.jobs.find(x=>x.path===path);const name=j?j.label:path;
  if(action==='delete'&&!await confirmBox('刪除排程',`確定要卸載並刪除 <b>${esc(name)}</b> 嗎？<br><span class="sub">檔案會移到備份資料夾（${esc(S.sys.backupDir)}/deleted），可以手動復原。</span>`,'刪除'))return;
  if(action==='unload'&&j&&j.scope==='global_daemon'&&!await confirmBox('卸載系統服務','這是全域 Daemon，卸載可能影響對應的軟體運作。確定要繼續？','卸載'))return;
  try{const r=await api('/api/action',{path,action});
    if(r.needSudo){showSudo(r.commands,r.message);return}
    if(!r.ok){toast(ACT_NAME[action]+'失敗：\n'+(r.error||''),'err',10000)}
    else toast(ACT_NAME[action]+'完成'+(r.movedTo?'\n已移到：'+r.movedTo:''));
  }catch(e){toast(e.error||String(e),'err',10000)}
  await loadJobs(true);
  if(action==='delete'){closeDrawer(true);return}
  if(S.sel&&!S.sel.isNew&&S.sel.path===path)await refreshSel();
  if(action==='start'||action==='restart')setTimeout(async()=>{await loadJobs(true);if(S.sel&&S.sel.path===path)await refreshSel()},1500);
}

/* ---------- drawer ---------- */
function showDrawer(){document.body.classList.add('drawer-open')}
async function closeDrawer(force){
  if(!force&&S.sel&&(S.edDirty||S.xmlDirty)&&!await confirmBox('尚未儲存','有未儲存的變更，確定要關閉嗎？','放棄變更'))return;
  document.body.classList.remove('drawer-open');stopLogTimer();S.sel=null;
}
async function openJob(path,tab='overview'){
  stopLogTimer();let r;
  try{r=await api('/api/job?path='+encodeURIComponent(path))}catch(e){toast(e.error||'讀取失敗','err');return}
  if(!r.ok){toast(r.error,'err');return}
  S.sel={isNew:false,path,job:r.job};S.ed=clone(r.job.plist||{});S.calRows=calRowsFrom(S.ed);
  S.xml=r.xml;S.xmlDirty=false;S.edDirty=false;S.lint=r.lint;
  S.dtab=r.job.plist?tab:(tab==='overview'?'overview':'xml');showDrawer();renderDrawer();
}
async function refreshSel(){if(!S.sel||S.sel.isNew)return;try{const r=await api('/api/job?path='+encodeURIComponent(S.sel.path));if(r.ok){S.sel.job=r.job;if(!S.edDirty&&!S.xmlDirty){S.ed=clone(r.job.plist||{});S.calRows=calRowsFrom(S.ed);S.xml=r.xml;S.lint=r.lint}if(S.dtab==='overview'||S.dtab==='status')renderDrawer()}}catch(e){}}
function openNew(plist,scope='user'){
  stopLogTimer();
  S.sel={isNew:true,path:null,job:{scope,label:plist.Label,scopeName:S.sys.scopes[scope].name,editable:true,plist:null}};
  S.ed=clone(plist);S.calRows=calRowsFrom(S.ed);S.xml='';S.xmlDirty=false;S.edDirty=true;S.lint=[];S.dtab='edit';
  showDrawer();renderDrawer();lintNow();
}
function renderDrawer(){
  const j=S.sel.job, isNew=S.sel.isNew;
  const st=isNew?{t:'新排程',c:'blue'}:statusOf(j);
  const tabs=isNew?[['edit','編輯設定'],['xml','XML']]:[['overview','概覽'],['edit','編輯設定'],['xml','XML'],['status','執行狀態'],['logs','日誌']];
  $('#drawer').innerHTML=`<div class="dh"><div class="title"><span class="pill ${st.c}">${st.t}</span><h2>${esc(isNew?(S.ed.Label||'新排程'):j.label)}</h2>
    <span class="sub">${esc(j.scopeName)}</span><span style="margin-left:auto"></span><button class="icon" id="d-close" title="關閉" style="font-size:18px">✕</button></div>
    <div class="dtabs">${tabs.map(([k,t])=>`<button data-dtab="${k}" class="${S.dtab===k?'on':''}">${t}</button>`).join('')}</div></div>
    <div class="db" id="db"></div><div class="df" id="df" hidden></div>`;
  ({overview:renderOverview,edit:renderEditor,xml:renderXml,status:renderStatus,logs:renderLogs})[S.dtab]();
}
function cmdsFor(j){const dom=j.domain==='gui'?'gui/'+S.sys.uid:'system';const su=j.domain==='system'?'sudo ':'';const t=dom+'/'+j.label;
  return[`${su}launchctl bootstrap ${dom} '${j.path}'   # 載入`,`${su}launchctl bootout ${t}   # 卸載`,`${su}launchctl kickstart -k ${t}   # 立即（重新）執行`,`${su}launchctl kill SIGTERM ${t}   # 停止`,`${su}launchctl enable ${t}   # 啟用（disable 為停用）`,`launchctl print ${t}   # 查看詳細狀態`,`plutil -lint '${j.path}'   # 檢查格式`].join('\n')}
function renderOverview(){
  const j=S.sel.job,p=j.plist||{},apple=isApple(j);const st=statusOf(j);
  const nx=nextRuns(p,5);const pr=progOf(p);
  const args=(p.Program?[p.Program+'  (Program)']:[]).concat(p.ProgramArguments||[]);
  const exitTxt=j.lastExit==null?'—':`${exitCell(j.lastExit)} <span class="sub">${esc(EXIT[String(j.lastExit)]||'')}</span>`;
  const b=(a,t,cls='')=>`<button class="btn ${cls}" data-act="${a}" data-path="${esc(j.path)}">${t}</button>`;
  let acts='';
  if(!j.error&&!apple){
    acts+=j.loaded?b('unload','■ 卸載')+b('reload','↻ 重新載入'):b('load','⏏ 載入','primary');
    if(j.loaded)acts+=b('start','▶ 立即執行','primary')+b('restart','⟳ 重新啟動')+(j.pid?b('stop','◼ 停止'):'');
    acts+=j.disabledOverride?b('enable','✓ 啟用'):b('disable','⊘ 停用');
  }
  acts+=`<button class="btn" data-ui="reveal">在 Finder 顯示</button><button class="btn" data-ui="dup">複製為新排程</button>`;
  if(!apple)acts+=b('delete','刪除','danger');
  const logs=[['標準輸出',p.StandardOutPath],['錯誤輸出',p.StandardErrorPath]].filter(x=>x[1]);
  $('#db').innerHTML=`
   ${j.error?`<div class="lw error" style="margin-bottom:14px">${esc(j.error)}<br>請到「XML」分頁修正格式。</div>`:''}
   ${apple?`<div class="banner">這是 Apple 系統內建項目，受 SIP 保護，只能檢視。若要停用請用「停用」以外的系統設定，不建議修改。</div>`:''}
   ${j.disabledOverride?`<div class="banner">此服務已被停用（launchctl disable），即使載入也不會執行；按「✓ 啟用」恢復。</div>`:''}
   <div class="actions">${acts}</div>
   <dl class="kv">
    <dt>狀態</dt><dd><span class="pill ${st.c}">${st.t}</span> ${j.pid?'<span class="sub">PID '+j.pid+'</span>':''}</dd>
    <dt>上次結束碼</dt><dd>${exitTxt}</dd>
    <dt>觸發條件</dt><dd>${j.error?'—':describeSchedule(p).map(s=>`<span class="tag">${esc(s)}</span>`).join('')}</dd>
    <dt>接下來執行</dt><dd>${nx.length?nx.map(d=>`<div>${fmtWhen(d)} <span class="sub">（${fmtRel(d)}）</span></div>`).join(''):'<span class="muted">—（非定時排程）</span>'}</dd>
    <dt>程式</dt><dd>${args.length?`<pre class="mono">${esc(args.join('\n'))}</pre>`:'—'}</dd>
    <dt>工作目錄</dt><dd>${p.WorkingDirectory?`<code>${esc(p.WorkingDirectory)}</code>`:'<span class="muted">—（預設為 /）</span>'}</dd>
    <dt>日誌</dt><dd>${logs.length?logs.map(([t,x])=>`<div>${t}：<a href="#" data-ui="gologs">${esc(x)}</a></div>`).join(''):'<span class="muted">未設定</span>'}</dd>
    ${p.EnvironmentVariables?`<dt>環境變數</dt><dd>${Object.entries(p.EnvironmentVariables).map(([k,v])=>`<code>${esc(k)}=${esc(v)}</code>`).join('<br>')}</dd>`:''}
    <dt>檔案</dt><dd><code>${esc(j.path)}</code><div class="sub">修改於 ${fmtTime(j.mtime)}${j.binary?' · 二進位格式 plist':''}</div></dd>
    <dt>Label</dt><dd><code>${esc(j.label)}</code></dd>
   </dl>
   ${S.lint&&S.lint.length?`<h3>設定檢查</h3>${lintHTML(S.lint)}`:''}
   <details style="margin-top:16px"><summary class="sub" style="cursor:pointer">對應的終端機指令</summary><pre class="mono" style="margin-top:8px">${esc(cmdsFor(j))}</pre></details>`;
}
function lintHTML(ws){if(!ws||!ws.length)return'<div class="lint ok">✓ 沒有發現問題</div>';const ic={error:'⛔',warn:'⚠️',info:'ℹ️'};const o={error:0,warn:1,info:2};
  return'<div class="lint">'+[...ws].sort((a,b)=>o[a.level]-o[b.level]).map(w=>`<div class="lw ${w.level}">${ic[w.level]||''} ${esc(w.msg)}</div>`).join('')+'</div>'}

/* ---------- editor ---------- */
function calRowsFrom(p){return calEntries(p).map(x=>{const r={};for(const k of CAL_KEYS)if(x[k]!=null)r[k]=k==='Weekday'?x[k]%7:x[k];return r})}
function writeCal(){const rows=S.calRows.map(r=>{const o={};for(const k of CAL_KEYS)if(r[k]!==undefined&&r[k]!==null&&r[k]!=='')o[k]=+r[k];return o});
  if(!rows.length)delete S.ed.StartCalendarInterval;else S.ed.StartCalendarInterval=rows.length===1?rows[0]:rows}
function setKey(k,v){if(v===undefined||v===null||v===''||v===false||(typeof v==='number'&&isNaN(v))||(Array.isArray(v)&&!v.length)||(typeof v==='object'&&!Array.isArray(v)&&!Object.keys(v).length))delete S.ed[k];else S.ed[k]=v}
const linesOf=t=>t.split('\n').map(s=>s.trim()).filter(Boolean);
function kvOf(t,bool){const o={};for(const l of t.split('\n')){const i=l.indexOf('=');if(i<1)continue;const k=l.slice(0,i).trim();let v=l.slice(i+1).trim();if(bool)v=v==='true'||v==='1'||v==='是';o[k]=v}return Object.keys(o).length?o:undefined}
const fld=(label,key,inner,help)=>`<div class="fld"><label>${label}${key?`<small>${key}</small>`:''}</label><div>${inner}${help?`<div class="help">${help}</div>`:''}</div></div>`;
const inText=(k,ph='')=>`<input type="text" data-k="${k}" data-t="text" value="${esc(S.ed[k]??'')}" placeholder="${esc(ph)}" spellcheck="false">`;
const inNum=(k,ph='')=>`<input type="number" data-k="${k}" data-t="num" value="${S.ed[k]??''}" placeholder="${esc(ph)}" style="max-width:180px">`;
const inBool=(k,t)=>`<label class="chk"><input type="checkbox" data-k="${k}" data-t="bool" ${S.ed[k]?'checked':''}> ${t}</label>`;
const inLines=(k,ph,rows=3)=>`<textarea data-k="${k}" data-t="lines" rows="${rows}" placeholder="${esc(ph)}" spellcheck="false">${esc(Array.isArray(S.ed[k])?S.ed[k].join('\n'):(S.ed[k]??''))}</textarea>`;
const inKV=(k,ph)=>{const o=S.ed[k];return`<textarea data-k="${k}" data-t="kv" rows="3" placeholder="${esc(ph)}" spellcheck="false">${esc(o&&typeof o==='object'?Object.entries(o).map(([a,b])=>a+'='+b).join('\n'):'')}</textarea>`};
const inSel=(k,opts)=>`<select data-k="${k}" data-t="sel" style="max-width:240px"><option value="">（不設定）</option>${opts.map(o=>`<option ${S.ed[k]===o?'selected':''}>${o}</option>`).join('')}</select>`;
const KNOWN=new Set(['Label','Program','ProgramArguments','WorkingDirectory','RunAtLoad','StartInterval','StartCalendarInterval','WatchPaths','QueueDirectories','StartOnMount','KeepAlive','StandardOutPath','StandardErrorPath','StandardInPath','EnvironmentVariables','Umask','Disabled','ThrottleInterval','ExitTimeOut','Nice','ProcessType','LowPriorityIO','LowPriorityBackgroundIO','AbandonProcessGroup','LimitLoadToSessionType','UserName','GroupName','InitGroups']);
function calEditorHTML(){
  const rng=(a,b)=>Array.from({length:b-a+1},(_,i)=>a+i);
  const opt=(arr,v,lab)=>`<option value="">每${lab==='w'?'天':''}</option>`.replace('每天','*')+arr.map(i=>`<option value="${i}" ${v===i?'selected':''}>${lab==='w'?'週'+WD[i]:lab==='p'?pad(i):i}</option>`).join('');
  const sel=(i,k,arr,v,lab)=>`<select data-cal="${i}" data-ck="${k}">${`<option value="">*</option>`+arr.map(x=>`<option value="${x}" ${v===x?'selected':''}>${lab==='w'?'週'+WD[x]:lab==='p'?pad(x):x}</option>`).join('')}</select>`;
  const rows=S.calRows.map((r,i)=>`<tr><td>${sel(i,'Month',rng(1,12),r.Month)}</td><td>${sel(i,'Day',rng(1,31),r.Day)}</td><td>${sel(i,'Weekday',rng(0,6),r.Weekday,'w')}</td><td>${sel(i,'Hour',rng(0,23),r.Hour,'p')}</td><td>${sel(i,'Minute',rng(0,59),r.Minute,'p')}</td><td><button class="icon" data-calrm="${i}" title="移除">✕</button></td></tr>`).join('');
  return`<table class="cal"><thead><tr><th>月</th><th>日</th><th>星期</th><th>時</th><th>分</th><th></th></tr></thead><tbody>${rows||'<tr><td colspan="6" class="muted">尚未設定（不定時執行）</td></tr>'}</tbody></table>
  <div class="row" style="margin-top:6px"><button class="btn sm" data-calop="add">＋ 新增時間</button><button class="btn sm" data-calop="daily">改成每天</button><button class="btn sm" data-calop="weekdays">改成平日（一～五）</button><button class="btn sm" data-calop="hourly">每小時整點</button>${S.calRows.length?'<button class="btn sm" data-calop="clear">清除</button>':''}</div>
  <div class="help">「*」代表不限。同一列同時指定「日」和「星期」時，任一符合就會執行。<span id="cal-preview"></span></div>`;
}
function calPreview(){const el=$('#cal-preview');if(!el)return;const e=calEntries(S.ed);if(!e.length){el.textContent='';return}
  el.innerHTML='<br><b>'+esc(describeCal(e).join('；'))+'</b> → 接下來：'+nextRuns(S.ed,3).map(fmtWhen).join('、')}
function kaHTML(){const k=S.ed.KeepAlive;const mode=k===true?'true':(k&&typeof k==='object')?'cond':'none';const o=mode==='cond'?k:{};
  const tri=(id,v,a,b)=>`<select id="${id}" data-t="ka" style="max-width:260px"><option value="" ${v===undefined?'selected':''}>（不設定）</option><option value="true" ${v===true?'selected':''}>${a}</option><option value="false" ${v===false?'selected':''}>${b}</option></select>`;
  return`<select id="ka-mode" data-t="ka" style="max-width:260px"><option value="none" ${mode==='none'?'selected':''}>不常駐（執行完就結束）</option><option value="true" ${mode==='true'?'selected':''}>永遠常駐（結束就重啟）</option><option value="cond" ${mode==='cond'?'selected':''}>依條件常駐…</option></select>
  <div id="ka-cond" ${mode==='cond'?'':'hidden'} style="margin-top:10px;display:grid;gap:8px">
   <div class="row"><span style="width:110px">結束狀態</span>${tri('ka-se',o.SuccessfulExit,'正常結束(0)後重啟','異常結束(非0)才重啟')}</div>
   <div class="row"><span style="width:110px">當掉時</span>${tri('ka-cr',o.Crashed,'當掉才重啟','沒當掉才重啟')}</div>
   <div><span class="sub">路徑存在條件 PathState（每行 路徑=true/false）</span><textarea id="ka-ps" data-t="ka" rows="2" placeholder="/Volumes/NAS=true">${esc(o.PathState?Object.entries(o.PathState).map(([a,b])=>a+'='+b).join('\n'):'')}</textarea></div>
   <div><span class="sub">依其他服務 OtherJobEnabled（每行 label=true/false）</span><textarea id="ka-oj" data-t="ka" rows="2" placeholder="com.example.other=true">${esc(o.OtherJobEnabled?Object.entries(o.OtherJobEnabled).map(([a,b])=>a+'='+b).join('\n'):'')}</textarea></div>
  </div>`}
function updateKA(){const m=$('#ka-mode').value;$('#ka-cond').hidden=m!=='cond';
  if(m==='none')delete S.ed.KeepAlive;else if(m==='true')S.ed.KeepAlive=true;
  else{const o={};const se=$('#ka-se').value,cr=$('#ka-cr').value;if(se)o.SuccessfulExit=se==='true';if(cr)o.Crashed=cr==='true';const ps=kvOf($('#ka-ps').value,true),oj=kvOf($('#ka-oj').value,true);if(ps)o.PathState=ps;if(oj)o.OtherJobEnabled=oj;S.ed.KeepAlive=Object.keys(o).length?o:{SuccessfulExit:false}}}
function ivHTML(){const v=S.ed.StartInterval;let n='',u=60;if(v){if(v%3600===0){n=v/3600;u=3600}else if(v%60===0){n=v/60;u=60}else{n=v;u=1}}
  return`<div class="row"><span>每</span><input type="number" id="iv-n" data-t="iv" min="1" value="${n}" style="max-width:110px"><select id="iv-u" data-t="iv" style="max-width:100px"><option value="1" ${u===1?'selected':''}>秒</option><option value="60" ${u===60?'selected':''}>分鐘</option><option value="3600" ${u===3600?'selected':''}>小時</option></select><span>執行一次</span></div>`}
function renderEditor(){
  const j=S.sel.job, daemon=j.scope&&j.scope.includes('daemon'), ro=!S.sel.isNew&&(isApple(j));
  const home=S.sys.home, pys=S.sys.pythons||[];
  const extra=Object.keys(S.ed).filter(k=>!KNOWN.has(k));
  if(S.sel.job.error&&!S.sel.isNew){$('#db').innerHTML='<div class="lw error">這個檔案無法解析，請到「XML」分頁修正。</div>';$('#df').hidden=true;return}
  $('#db').innerHTML=`<div id="ed-form">
  ${ro?'<div class="banner">Apple 系統項目無法修改；可以按「概覽 › 複製為新排程」建立自己的版本。</div>':''}
  ${!S.sel.isNew&&!j.editable&&!ro?'<div class="banner">此檔案在系統目錄，儲存時會產生 sudo 指令讓你在終端機執行。</div>':''}
  <details class="helper" ${S.sel.isNew?'open':''}><summary>⚡ 快速設定：執行 Python 腳本或 Shell 指令</summary>
    <div class="fld"><label>類型</label><div class="row"><label class="chk"><input type="radio" name="hp-type" value="py" checked> Python 腳本</label><label class="chk"><input type="radio" name="hp-type" value="sh"> Shell 指令</label></div></div>
    <div id="hp-py"><div class="fld"><label>Python 直譯器</label><div><input id="hp-python" list="py-list" value="${esc(pys[0]||'/usr/bin/python3')}" spellcheck="false"><datalist id="py-list">${pys.map(p=>`<option value="${esc(p)}">`).join('')}</datalist><div class="help">專案若有虛擬環境，請填 …/.venv/bin/python（例：${esc(home)}/Projects/xxx/.venv/bin/python）</div></div></div>
    <div class="fld"><label>腳本路徑</label><div><input id="hp-script" placeholder="${esc(home)}/Projects/xxx/main.py" spellcheck="false"></div></div></div>
    <div id="hp-sh" hidden><div class="fld"><label>Shell 指令</label><div><textarea id="hp-cmd" rows="2" placeholder="cd ~/Projects/xxx && ./run.sh"></textarea><div class="help">會用 /bin/zsh -lc 執行，會讀取 .zprofile（可用 Homebrew 的 PATH）</div></div></div></div>
    <div class="row" style="margin-bottom:8px"><label class="chk"><input type="checkbox" id="hp-log" checked> 日誌寫到 ~/Library/Logs/</label><label class="chk"><input type="checkbox" id="hp-unbuf" checked> PYTHONUNBUFFERED=1（即時寫入日誌）</label><button class="btn sm primary" data-ui="helper">套用</button></div>
  </details>
  <div class="sec"><div class="st">① 基本</div>
   ${fld('名稱','Label',inText('Label','com.'+S.sys.user+'.my-task'),'唯一識別名稱，建議用反向網域格式；檔名會是 Label.plist')}
   ${fld('程式與參數','ProgramArguments',inLines('ProgramArguments','/opt/homebrew/bin/python3\n'+home+'/Projects/xxx/main.py',3),'一行一個；第一行是執行檔的<b>絕對路徑</b>（launchd 不會展開 ~）')}
   ${fld('執行檔（選填）','Program',inText('Program','通常留空即可'),'設定後會用它當執行檔，ProgramArguments 的第一行只當成 argv[0]')}
   ${fld('工作目錄','WorkingDirectory',inText('WorkingDirectory',home+'/Projects/xxx'),'程式執行時的目前資料夾；未設定時為 /')}
  </div>
  <div class="sec"><div class="st">② 觸發條件（何時執行）</div>
   ${fld('定時執行','StartCalendarInterval','<div id="cal-block">'+calEditorHTML()+'</div>')}
   ${fld('固定間隔','StartInterval',ivHTML(),'從載入時開始計時；Mac 睡眠期間錯過的不會補跑')}
   ${fld('載入時執行','RunAtLoad',inBool('RunAtLoad','載入（含開機／登入）時立刻執行一次'))}
   ${fld('常駐','KeepAlive',kaHTML())}
   ${fld('監看路徑','WatchPaths',inLines('WatchPaths','一行一個；檔案或資料夾有變動就執行',2))}
   ${fld('佇列資料夾','QueueDirectories',inLines('QueueDirectories','資料夾非空時持續執行',2))}
   ${fld('掛載磁碟時','StartOnMount',inBool('StartOnMount','有磁碟或 NAS 掛載時執行'))}
  </div>
  <div class="sec"><div class="st">③ 輸出與環境</div>
   ${fld('標準輸出日誌','StandardOutPath',inText('StandardOutPath',home+'/Library/Logs/xxx.log'))}
   ${fld('錯誤輸出日誌','StandardErrorPath',inText('StandardErrorPath',home+'/Library/Logs/xxx.err.log'),'可以和標準輸出設成同一個檔案')}
   ${fld('標準輸入','StandardInPath',inText('StandardInPath'))}
   ${fld('環境變數','EnvironmentVariables',inKV('EnvironmentVariables','PATH=/opt/homebrew/bin:/usr/bin:/bin\nPYTHONUNBUFFERED=1'),'每行 KEY=VALUE。launchd 預設 PATH 只有 /usr/bin:/bin:/usr/sbin:/sbin')}
   ${fld('Umask','Umask',inNum('Umask','例：18 = 022'),'十進位；建立檔案的預設權限遮罩')}
  </div>
  <div class="sec"><div class="st">④ 進階行為與資源</div>
   ${fld('最短重啟間隔','ThrottleInterval',inNum('ThrottleInterval','10'),'秒；兩次啟動之間至少間隔多久（預設 10）')}
   ${fld('結束等待時間','ExitTimeOut',inNum('ExitTimeOut','20'),'秒；停止時送 SIGTERM 後等多久才 SIGKILL')}
   ${fld('優先權','Nice',inNum('Nice','0'),'-20（最高）～ 20（最低）')}
   ${fld('程序類型','ProcessType',inSel('ProcessType',['Background','Standard','Adaptive','Interactive']),'Background 會被系統節流以省電')}
   ${fld('限定工作階段','LimitLoadToSessionType',inSel('LimitLoadToSessionType',['Aqua','Background','LoginWindow','StandardIO','System']),'Aqua＝只在登入圖形介面時')}
   ${fld('低優先權 I/O','LowPriorityIO',inBool('LowPriorityIO','磁碟 I/O 使用低優先權'))}
   ${fld('背景低優先權 I/O','LowPriorityBackgroundIO',inBool('LowPriorityBackgroundIO','在背景時使用低優先權 I/O'))}
   ${fld('保留子程序','AbandonProcessGroup',inBool('AbandonProcessGroup','結束時不要連帶終止子程序'))}
   ${fld('停用標記','Disabled',inBool('Disabled','在 plist 內標記停用（較建議用「停用」按鈕）'))}
   ${daemon?fld('執行身分','UserName',inText('UserName','root'),'僅 LaunchDaemon 有效')+fld('群組','GroupName',inText('GroupName','wheel'))+fld('初始化群組','InitGroups',inBool('InitGroups','呼叫 initgroups')):''}
  </div>
  ${extra.length?`<div class="sec"><div class="st">⑤ 其他設定 <span class="sub">（表單未涵蓋的鍵，會原樣保留；請到 XML 分頁編輯）</span></div><pre class="mono">${esc(JSON.stringify(Object.fromEntries(extra.map(k=>[k,S.ed[k]])),null,2))}</pre><div style="height:10px"></div></div>`:''}
  <h3>設定檢查</h3><div id="lint-box">${lintHTML(S.lint)}</div>
  </div>`;
  if(ro)$$('#ed-form input,#ed-form select,#ed-form textarea,#ed-form button').forEach(e=>e.disabled=true);
  calPreview();renderFooter();
}
function renderFooter(){const df=$('#df');const ro=!S.sel.isNew&&isApple(S.sel.job);if(ro){df.hidden=true;return}df.hidden=false;
  const j=S.sel.job;const loaded=!S.sel.isNew&&j.loaded;
  df.innerHTML=`<button class="btn primary" data-ui="save">💾 儲存${S.dtab==='xml'?' XML':''}</button>
   <label class="chk"><input type="checkbox" id="sv-reload" checked> ${S.sel.isNew?'儲存後立即載入':(loaded?'儲存後重新載入':'儲存後載入')}</label>
   ${!S.sel.isNew?'<button class="btn" data-ui="revert">還原變更</button>':''}
   <span class="sub" id="dirty-mark" style="margin-left:auto">${S.edDirty||S.xmlDirty?'● 有未儲存的變更':''}</span>`}
let lintT=null;
function scheduleLint(){clearTimeout(lintT);lintT=setTimeout(lintNow,350);const m=$('#dirty-mark');if(m)m.textContent='● 有未儲存的變更'}
async function lintNow(){try{const r=await api('/api/lint',{plist:S.ed,path:S.sel&&S.sel.path,scope:S.sel&&S.sel.job.scope});if(r.ok){S.lint=r.warnings;if(!S.xmlDirty)S.xml=r.xml;const b=$('#lint-box');if(b)b.innerHTML=lintHTML(S.lint)}}catch(e){}}
function onEdInput(e){
  const el=e.target;if(!el.closest('#ed-form'))return;
  if(el.name==='hp-type'){$('#hp-py').hidden=el.value!=='py';$('#hp-sh').hidden=el.value!=='sh';return}
  if(el.dataset.cal!==undefined){const r=S.calRows[+el.dataset.cal];const v=el.value;if(v==='')delete r[el.dataset.ck];else r[el.dataset.ck]=+v;writeCal();calPreview()}
  else{const k=el.dataset.k,t=el.dataset.t;
    if(t==='text')setKey(k,el.value.trim());
    else if(t==='num'){const v=el.value.trim();setKey(k,v===''?undefined:parseInt(v,10))}
    else if(t==='bool')setKey(k,el.checked);
    else if(t==='lines')setKey(k,linesOf(el.value));
    else if(t==='kv')setKey(k,kvOf(el.value));
    else if(t==='sel')setKey(k,el.value);
    else if(t==='iv'){const n=$('#iv-n').value.trim();setKey('StartInterval',n===''?undefined:Math.round(parseFloat(n)*+$('#iv-u').value))}
    else if(t==='ka')updateKA();
    else return;
    if(k==='Label'){const h=$('#drawer h2');if(h&&S.sel.isNew)h.textContent=S.ed.Label||'新排程'}
  }
  S.edDirty=true;scheduleLint();
}
function calOp(op){
  const f=S.calRows[0]||{};const H=f.Hour??9,M=f.Minute??0;
  if(op==='add')S.calRows.push({Hour:H,Minute:M});
  else if(op==='daily')S.calRows=[{Hour:H,Minute:M}];
  else if(op==='weekdays')S.calRows=[1,2,3,4,5].map(w=>({Weekday:w,Hour:H,Minute:M}));
  else if(op==='hourly')S.calRows=[{Minute:0}];
  else if(op==='clear')S.calRows=[];
  writeCal();$('#cal-block').innerHTML=calEditorHTML();calPreview();S.edDirty=true;scheduleLint();
}
function applyHelper(){
  const type=($('input[name=hp-type]:checked')||{}).value||'py';const home=S.sys.home;const label=S.ed.Label||('com.'+S.sys.user+'.my-task');
  if(type==='py'){const py=$('#hp-python').value.trim(),sc=$('#hp-script').value.trim();if(!py||!sc){toast('請填 Python 直譯器與腳本路徑','warn');return}
    const scr=sc.replace(/^~(?=\/)/,home);S.ed.ProgramArguments=[py.replace(/^~(?=\/)/,home),scr];const dir=scr.slice(0,scr.lastIndexOf('/'));if(dir)S.ed.WorkingDirectory=dir}
  else{const c=$('#hp-cmd').value.trim();if(!c){toast('請輸入指令','warn');return}S.ed.ProgramArguments=['/bin/zsh','-lc',c];delete S.ed.Program}
  if($('#hp-log').checked){S.ed.StandardOutPath=`${home}/Library/Logs/${label}.log`;S.ed.StandardErrorPath=`${home}/Library/Logs/${label}.err.log`}
  if($('#hp-unbuf').checked&&type==='py')S.ed.EnvironmentVariables=Object.assign({},S.ed.EnvironmentVariables||{},{PYTHONUNBUFFERED:'1'});
  S.edDirty=true;renderEditor();lintNow();toast('已套用，記得設定觸發條件後儲存');
}
async function saveJob(){
  const fromXml=S.dtab==='xml'&&S.xmlDirty;
  if(!fromXml){await lintNow();const errs=S.lint.filter(w=>w.level==='error');
    if(errs.length&&!await confirmBox('設定有錯誤',`發現 ${errs.length} 個錯誤：<br>${errs.map(e=>'• '+esc(e.msg)).join('<br>')}<br><br>仍要儲存嗎？`,'仍要儲存','primary'))return}
  const rl=$('#sv-reload')?$('#sv-reload').checked:true;
  const body={originalPath:S.sel.isNew?null:S.sel.path,scope:S.sel.job.scope,reload:rl,loadAfter:rl};
  if(fromXml)body.xml=$('#xml-ta').value;else body.plist=S.ed;
  let r;try{r=await api('/api/save',body)}catch(e){toast(e.error||'儲存失敗','err',10000);return}
  if(r.needSudo){showSudo(r.commands,r.message);return}
  if(!r.ok){toast('儲存失敗：'+r.error,'err',10000);return}
  if(r.warning)toast(r.warning,'warn',12000);else toast('已儲存'+(r.loaded?'並載入':'')+(r.created&&r.created.length?'\n已建立日誌資料夾：'+r.created.join('、'):''));
  S.edDirty=false;S.xmlDirty=false;await loadJobs(true);await openJob(r.path,'overview');
}

/* ---------- xml / status / logs ---------- */
function renderXml(){
  $('#db').innerHTML=`<div class="row" style="margin-bottom:10px"><button class="btn sm" data-ui="xml-check">檢查格式</button><button class="btn sm" data-ui="xml-apply">套用到表單</button><button class="btn sm" data-ui="xml-copy">複製</button>
   <span class="sub">可直接編輯原始 plist；儲存前會驗證格式。</span></div>
   <textarea id="xml-ta" class="mono" spellcheck="false" style="height:calc(100vh - 290px);min-height:300px;white-space:pre">${esc(S.xml)}</textarea><div id="xml-msg" style="margin-top:8px"></div>`;
  if(!S.xml&&S.sel.isNew)lintNow().then(()=>{if(S.dtab==='xml'&&!S.xmlDirty)$('#xml-ta').value=S.xml});
  renderFooter();if(isApple(S.sel.job)&&!S.sel.isNew)$('#xml-ta').readOnly=true;
}
async function xmlToForm(silent){const r=await api('/api/lint',{xml:$('#xml-ta')?$('#xml-ta').value:S.xml,path:S.sel.path,scope:S.sel.job.scope});
  if(!r.ok){if(!silent)$('#xml-msg').innerHTML=`<div class="lw error">${esc(r.error)}</div>`;return false}
  S.ed=r.plist;S.calRows=calRowsFrom(S.ed);S.lint=r.warnings;S.xml=r.xml;S.xmlDirty=false;S.edDirty=true;return true}
async function renderStatus(){
  $('#db').innerHTML='<div class="muted">讀取中…</div>';$('#df').hidden=true;
  const r=await api('/api/print?path='+encodeURIComponent(S.sel.path));
  const p=r.parsed;
  $('#db').innerHTML=`<div class="row" style="margin-bottom:10px"><button class="btn sm" data-ui="status-refresh">↻ 重新整理</button><code class="sub">${esc(r.command)}</code></div>
   ${p?`<dl class="kv"><dt>狀態</dt><dd>${esc(p.state||'—')}</dd><dt>PID</dt><dd>${p.pid??'—'}</dd><dt>執行次數</dt><dd>${p.runs??'—'}</dd><dt>上次結束碼</dt><dd>${exitCell(p.lastExit)} <span class="sub">${esc(EXIT[String(p.lastExit)]||'')}</span></dd></dl>`:
   '<div class="banner">此服務目前沒有載入，所以沒有執行狀態。</div>'}
   <pre class="mono">${esc(r.text)}</pre>`;
}
function renderLogs(){
  stopLogTimer();$('#df').hidden=true;const p=S.sel.job.plist||{};
  const srcs=[];if(p.StandardOutPath)srcs.push(['標準輸出',p.StandardOutPath]);if(p.StandardErrorPath&&p.StandardErrorPath!==p.StandardOutPath)srcs.push(['錯誤輸出',p.StandardErrorPath]);
  if(!srcs.length){$('#db').innerHTML=`<div class="banner">這個排程沒有設定日誌檔，所以看不到輸出。<br>到「編輯設定 › ③ 輸出與環境」設定 StandardOutPath／StandardErrorPath 即可。</div><button class="btn primary" data-dtab="edit">前往設定</button>`;return}
  $('#db').innerHTML=`<div class="row" style="margin-bottom:10px">
    <select id="log-src" style="max-width:340px">${srcs.map(([t,x])=>`<option value="${esc(x)}">${t}：${esc(x.split('/').pop())}</option>`).join('')}</select>
    <select id="log-n" style="max-width:120px"><option>100</option><option selected>300</option><option>1000</option><option>3000</option></select>
    <button class="btn sm" data-ui="log-refresh">↻</button><label class="chk"><input type="checkbox" id="log-auto"> 每 3 秒自動更新</label>
    <button class="btn sm" data-ui="log-console">用「主機」App 開啟</button></div>
    <div class="sub" id="log-meta" style="margin-bottom:6px"></div><pre class="log mono" id="log-pre">讀取中…</pre>`;
  loadLog();
}
async function loadLog(){const pre=$('#log-pre');if(!pre)return;const path=$('#log-src').value;
  const r=await api('/api/log?path='+encodeURIComponent(path)+'&lines='+$('#log-n').value);
  if(!r.ok){pre.innerHTML='<span class="muted">'+esc(r.error)+'</span>';$('#log-meta').textContent=path;return}
  pre.innerHTML=r.text?r.text.split('\n').map(l=>/error|exception|traceback|fail|錯誤|失敗/i.test(l)?`<span class="err-line">${esc(l)}</span>`:esc(l)).join('\n'):'<span class="muted">（檔案是空的）</span>';
  $('#log-meta').textContent=path+' · '+fmtSize(r.size)+' · 最後寫入 '+fmtTime(r.mtime);pre.scrollTop=pre.scrollHeight}
function stopLogTimer(){if(S.logTimer){clearInterval(S.logTimer);S.logTimer=null}}

/* ---------- new job templates ---------- */
function templates(){const u=S.sys.user,h=S.sys.home;const L=`${h}/Library/Logs`;
  const base=(name,o)=>Object.assign({Label:`com.${u}.${name}`,ProgramArguments:[(S.sys.pythons||[])[0]||'/usr/bin/python3',`${h}/Projects/${name}/main.py`],WorkingDirectory:`${h}/Projects/${name}`},o,{StandardOutPath:`${L}/com.${u}.${name}.log`,StandardErrorPath:`${L}/com.${u}.${name}.err.log`});
  return[
   ['每天定時執行','例如每天 07:30 產生報告',base('daily-task',{StartCalendarInterval:{Hour:7,Minute:30}})],
   ['平日定時執行','週一到週五固定時間，適合股市相關',base('weekday-task',{StartCalendarInterval:[1,2,3,4,5].map(w=>({Weekday:w,Hour:8,Minute:45}))})],
   ['每隔一段時間','例如每 30 分鐘同步一次',base('interval-task',{StartInterval:1800})],
   ['登入時執行一次','開機／登入後自動跑',base('login-task',{RunAtLoad:true})],
   ['常駐服務','程式結束或當掉就自動重啟',base('service',{RunAtLoad:true,KeepAlive:{SuccessfulExit:false},ThrottleInterval:30})],
   ['資料夾有變動時','監看資料夾，有新檔案就處理',base('watch-task',{WatchPaths:[`${h}/Downloads/Inbox`]})],
   ['每月一次','每月 1 日 09:00',base('monthly-task',{StartCalendarInterval:{Day:1,Hour:9,Minute:0}})],
   ['空白','從頭自己設定',{Label:`com.${u}.my-task`,ProgramArguments:[]}],
  ]}
async function newJobDialog(){const T=templates();
  const p=modal('新增排程',`<p class="sub" style="margin-top:0">選一個範本開始（之後都可以修改）。新排程會存到 <code>~/Library/LaunchAgents</code>。</p>
   <div class="tpl-grid">${T.map(([t,d],i)=>`<div class="tpl" data-tpl="${i}"><b>${t}</b><span class="sub">${d}</span></div>`).join('')}</div>`,[{t:'取消',v:null}]);
  $$('#modal-body .tpl').forEach(el=>el.onclick=()=>{$('#modal').classList.remove('show');openNew(clone(T[+el.dataset.tpl][2]))});await p}

/* ---------- timeline ---------- */
function renderTimeline(){
  const now=new Date(),until=new Date(now.getTime()+S.range*3600e3);const items=[],periodic=[];
  for(const j of S.jobs){if(!j.plist||(isApple(j)&&!S.apple))continue;if(S.onlyLoaded&&!j.loaded)continue;
    const inactive=!j.loaded||!!j.disabledOverride;const e=calEntries(j.plist);
    if(e.length){let n=0;for(const d of calRuns(e,now,until)){items.push({d,name:j.label,src:'launchd',path:j.path,inactive});if(++n>=300)break}}
    const p=j.plist;if(p.StartInterval||p.KeepAlive||(p.WatchPaths&&p.WatchPaths.length)||p.QueueDirectories||p.StartOnMount||(p.RunAtLoad&&!e.length))periodic.push(j)}
  for(const c of cronJobs()){if(c.disabled||c.special)continue;let n=0;for(const d of cronRuns(c,now,until)){items.push({d,name:c.cmd,src:'cron',inactive:false});if(++n>=300)break}}
  items.sort((a,b)=>a.d-b.d);const shown=items.slice(0,1500);const groups=new Map();
  for(const it of shown){const k=it.d.toDateString();if(!groups.has(k))groups.set(k,[]);groups.get(k).push(it)}
  $('#tab-timeline').innerHTML=`<div class="toolbar"><b>未來</b><select id="tl-range" style="width:auto">${[[24,'24 小時'],[72,'3 天'],[168,'7 天'],[720,'30 天']].map(([v,t])=>`<option value="${v}" ${S.range===v?'selected':''}>${t}</option>`).join('')}</select>
    <label class="chk"><input type="checkbox" id="tl-loaded" ${S.onlyLoaded?'checked':''}> 只顯示已載入的</label><span class="sub">共 ${items.length} 次${items.length>shown.length?'（只顯示前 1500 次）':''}；灰色＝未載入或已停用，不會真的執行</span></div>
   ${shown.length?[...groups.entries()].map(([k,arr])=>{const d=arr[0].d;return`<div class="tl-day">${fmtWhen(d).split(' ')[0]} <span class="sub">${d.getMonth()+1}/${d.getDate()}（週${WD[d.getDay()]}）· ${arr.length} 次</span></div><div class="card">${arr.map(it=>`<div class="tl-item ${it.inactive?'inactive':''}" ${it.path?`data-path="${esc(it.path)}"`:'data-gocron="1"'}><span class="tm">${pad(it.d.getHours())}:${pad(it.d.getMinutes())}</span><span style="word-break:break-all">${esc(it.name)}</span><span class="badge ${it.src==='cron'?'orange':'blue'}">${it.src}</span></div>`).join('')}</div>`}).join(''):'<div class="card box muted">這段期間沒有定時排程。</div>'}
   <h3 style="margin-top:28px">週期性／事件觸發（無法預測確切時間）</h3>
   <div class="card">${periodic.length?periodic.map(j=>`<div class="tl-item ${!j.loaded||j.disabledOverride?'inactive':''}" data-path="${esc(j.path)}"><span class="tm">—</span><span>${esc(j.label)} <span class="sub">${esc(describeSchedule(j.plist).join('、'))}</span></span><span class="badge blue">launchd</span></div>`).join(''):'<div class="box muted">無</div>'}</div>`;
}

/* ---------- cron ---------- */
const MON={jan:1,feb:2,mar:3,apr:4,may:5,jun:6,jul:7,aug:8,sep:9,oct:10,nov:11,dec:12},DOW={sun:0,mon:1,tue:2,wed:3,thu:4,fri:5,sat:6};
const MACRO={'@yearly':'0 0 1 1 *','@annually':'0 0 1 1 *','@monthly':'0 0 1 * *','@weekly':'0 0 * * 0','@daily':'0 0 * * *','@midnight':'0 0 * * *','@hourly':'0 * * * *'};
function cronField(s,min,max,names){const set=new Set();
  const num=v=>names&&names[v]!==undefined?names[v]:(/^\d+$/.test(v)?parseInt(v,10):NaN);
  for(let part of s.toLowerCase().split(',')){let step=1;const si=part.indexOf('/');if(si>=0){step=parseInt(part.slice(si+1),10);part=part.slice(0,si);if(!(step>0))throw'間隔錯誤'}
    let a,b;if(part==='*'){a=min;b=max}else if(part.includes('-')){[a,b]=part.split('-').map(num)}else{a=num(part);b=si>=0?max:a}
    if(isNaN(a)||isNaN(b)||a<min||b>max||a>b)throw`「${s}」超出範圍 ${min}-${max}`;
    for(let i=a;i<=b;i+=step)set.add(i)}
  return set}
function parseCron(line){
  let disabled=false,t=line;if(/^#DISABLED#\s*/.test(t)){disabled=true;t=t.replace(/^#DISABLED#\s*/,'')}
  t=t.trim();if(!t)return{type:'blank'};if(t.startsWith('#'))return{type:'comment'};
  if(/^[A-Za-z_][A-Za-z0-9_]*\s*=/.test(t))return{type:'env',text:t,disabled};
  let f,cmd,expr;
  if(t.startsWith('@')){const m=t.split(/\s+/)[0];cmd=t.slice(m.length).trim();if(m==='@reboot')return{type:'job',special:'reboot',expr:m,cmd,disabled,fields:null};
    if(!MACRO[m])return{type:'invalid',err:'未知的巨集 '+m,text:t};f=MACRO[m].split(' ');expr=m}
  else{const p=t.split(/\s+/);if(p.length<6)return{type:'invalid',err:'需要 5 個時間欄位 + 指令',text:t};f=p.slice(0,5);cmd=t.replace(/^(\S+\s+){5}/,'');expr=f.join(' ')}
  try{const dw=cronField(f[4],0,7,DOW);if(dw.has(7)){dw.delete(7);dw.add(0)}
    return{type:'job',fields:f,expr,cmd,disabled,min:cronField(f[0],0,59),hour:cronField(f[1],0,23),dom:cronField(f[2],1,31),mon:cronField(f[3],1,12,MON),dow:dw,domStar:f[2].startsWith('*'),dowStar:f[4].startsWith('*')}}
  catch(e){return{type:'invalid',err:String(e),text:t}}}
function cronJobs(){return S.cronText.split('\n').map((l,i)=>Object.assign(parseCron(l),{idx:i,raw:l})).filter(x=>x.type==='job')}
function* cronRuns(c,from,until){const day=new Date(from);day.setHours(0,0,0,0);const hs=[...c.hour].sort((a,b)=>a-b),ms=[...c.min].sort((a,b)=>a-b);
  while(day<=until){const dO=c.dom.has(day.getDate()),wO=c.dow.has(day.getDay());
    if(c.mon.has(day.getMonth()+1)&&((c.domStar||c.dowStar)?(dO&&wO):(dO||wO)))for(const h of hs)for(const m of ms){const d=new Date(day);d.setHours(h,m,0,0);if(d>from&&d<=until)yield d}
    day.setDate(day.getDate()+1)}}
function describeCron(c){if(c.special==='reboot')return'開機時';const[mi,ho,dm,mo,dw]=c.fields;let time;
  if(/^\d+$/.test(mi)&&/^\d+$/.test(ho))time=pad(ho)+':'+pad(mi);
  else if(/^\d+$/.test(mi)&&ho==='*')time='每小時第 '+mi+' 分';
  else if(/^\*\/\d+$/.test(mi)&&ho==='*')time='每 '+mi.slice(2)+' 分鐘';
  else if(/^\*\/\d+$/.test(mi))time=ho+' 點間每 '+mi.slice(2)+' 分鐘';
  else if(mi==='*')time=(ho==='*'?'每分鐘':ho+' 點間每分鐘');else time=`分[${mi}] 時[${ho}]`;
  let d='';if(mo!=='*')d+=mo+' 月 ';if(dm!=='*')d+='每月 '+dm+' 日 ';
  if(dw!=='*'){const u=[...c.dow].sort((a,b)=>a-b);d+=(dm!=='*'?'或 ':'')+wdText(u)+' '}
  if(!d&&/^\d+$/.test(ho))d='每天 ';return(d+time).trim()}
async function loadCron(){try{const r=await api('/api/cron');if(!r.ok){toast(r.error,'err',9000);return}S.cronText=r.text;S.cronOrig=r.text;S.cronExists=r.exists}catch(e){toast(e.error||'讀取 crontab 失敗','err')}}
function renderCron(){
  const lines=S.cronText.split('\n');const parsed=lines.map((l,i)=>Object.assign(parseCron(l),{idx:i,raw:l}));
  const rows=parsed.filter(x=>x.type==='job'||x.type==='invalid'||x.type==='env');const dirty=S.cronText!==S.cronOrig;const now=new Date(),far=new Date(now.getTime()+400*864e5);
  $('#tab-cron').innerHTML=`<div class="banner">cron 是傳統的排程方式，Apple 建議改用 launchd（上方「排程工作」）：launchd 能在睡眠喚醒後補跑、可設定日誌，也更好除錯。cron 在 Mac 睡眠時錯過的不會補跑。</div>
   <div class="toolbar"><button class="btn primary" data-cron="add">＋ 新增 cron 工作</button><button class="btn" data-cron="raw">${S.cronRaw?'切換到表格':'直接編輯原始內容'}</button>
    <button class="btn ${dirty?'primary':''}" data-cron="save" ${dirty?'':'disabled'}>💾 儲存到 crontab</button>${dirty?'<button class="btn" data-cron="revert">還原</button><span class="sub" style="color:var(--orange)">● 有未儲存的變更</span>':''}
    <span class="sub">${S.cronExists?'':'目前沒有 crontab'}</span></div>
   ${S.cronRaw?`<textarea id="cron-raw" class="mono" rows="18" spellcheck="false" style="white-space:pre">${esc(S.cronText)}</textarea><div class="help">格式：分 時 日 月 星期 指令。以 #DISABLED# 開頭的行代表在本工具中「停用」。</div>`:
   `<div class="tablewrap"><table><thead><tr><th>狀態</th><th>排程</th><th>說明</th><th>下次執行</th><th>指令</th><th></th></tr></thead><tbody>
   ${rows.length?rows.map(c=>{
     if(c.type==='env')return`<tr><td><span class="pill gray">環境變數</span></td><td colspan="4"><code>${esc(c.text)}</code></td><td class="acts"><button class="icon" data-crondel="${c.idx}" title="刪除">✕</button></td></tr>`;
     if(c.type==='invalid')return`<tr><td><span class="pill red">格式錯誤</span></td><td colspan="4"><code>${esc(c.text)}</code><div class="bad sub">${esc(c.err)}</div></td><td class="acts"><button class="btn sm" data-cronedit="${c.idx}">編輯</button> <button class="icon" data-crondel="${c.idx}">✕</button></td></tr>`;
     const nx=c.special?null:cronRuns(c,now,far).next().value;
     return`<tr><td>${c.disabled?'<span class="pill gray">已停用</span>':'<span class="pill green">啟用</span>'}</td><td><code>${esc(c.expr)}</code></td><td>${esc(describeCron(c))}</td>
      <td>${nx&&!c.disabled?`${fmtWhen(nx)}<div class="sub">${fmtRel(nx)}</div>`:'<span class="muted">—</span>'}</td><td><code style="word-break:break-all">${esc(c.cmd)}</code></td>
      <td class="acts"><button class="btn sm" data-crontog="${c.idx}">${c.disabled?'啟用':'停用'}</button> <button class="btn sm" data-cronedit="${c.idx}">編輯</button> <button class="icon" data-crondel="${c.idx}" title="刪除">✕</button></td></tr>`}).join(''):'<tr><td colspan="6" class="empty">沒有 cron 工作</td></tr>'}
   </tbody></table></div>`}
   <h3>cron 時間格式速查</h3><div class="card"><table class="cheat"><tbody>
    <tr><td><code>30 7 * * *</code></td><td>每天 07:30</td><td><code>*/15 * * * *</code></td><td>每 15 分鐘</td></tr>
    <tr><td><code>45 8 * * 1-5</code></td><td>平日 08:45</td><td><code>0 */2 * * *</code></td><td>每 2 小時整點</td></tr>
    <tr><td><code>0 9 1 * *</code></td><td>每月 1 日 09:00</td><td><code>@reboot</code></td><td>開機時</td></tr></tbody></table></div>`;
}
function setCronLine(idx,text){const ls=S.cronText.split('\n');if(idx===null||idx===undefined){if(ls.length&&ls[ls.length-1]==='')ls.splice(ls.length-1,0,text);else ls.push(text)}else if(text===null)ls.splice(idx,1);else ls[idx]=text;S.cronText=ls.join('\n');renderCron()}
async function editCron(idx){
  const cur=idx!=null?parseCron(S.cronText.split('\n')[idx]):null;const f=cur&&cur.fields?cur.fields:['0','9','*','*','*'];const isReboot=cur&&cur.special==='reboot';
  const cmd=cur?(cur.cmd||cur.text||''):'';
  const p=modal(idx!=null?'編輯 cron 工作':'新增 cron 工作',`
   <div class="row" style="margin-bottom:10px">${[['每天 09:00','0 9 * * *'],['平日 08:45','45 8 * * 1-5'],['每小時','0 * * * *'],['每 5 分鐘','*/5 * * * *'],['每週日 22:00','0 22 * * 0'],['每月 1 日','0 9 1 * *'],['開機時','@reboot']].map(([t,v])=>`<button class="btn sm" data-preset="${v}">${t}</button>`).join('')}</div>
   <div class="row" style="flex-wrap:nowrap">${['分','時','日','月','星期'].map((t,i)=>`<div style="flex:1"><div class="sub">${t}</div><input id="cf${i}" value="${esc(isReboot?'':f[i])}" ${isReboot?'disabled':''} class="mono"></div>`).join('')}</div>
   <label class="chk" style="margin:8px 0"><input type="checkbox" id="cf-reboot" ${isReboot?'checked':''}> 開機時執行（@reboot）</label>
   <div class="sub">指令（請用絕對路徑；建議加上 <code>&gt;&gt; /tmp/xxx.log 2&gt;&amp;1</code> 保存輸出）</div>
   <textarea id="cf-cmd" rows="3" class="mono">${esc(cmd)}</textarea>
   <div id="cf-prev" class="help" style="margin-top:8px"></div>`,[{t:'取消',v:false},{t:'確定',v:true,cls:'primary'}]);
  const build=()=>{const c=$('#cf-cmd').value.trim().replace(/\n/g,' ');return $('#cf-reboot').checked?`@reboot ${c}`:[0,1,2,3,4].map(i=>$('#cf'+i).value.trim()||'*').join(' ')+' '+c};
  const prev=()=>{const r=parseCron(build()+($('#cf-cmd').value.trim()?'':' x'));const el=$('#cf-prev');
    if(r.type!=='job'){el.innerHTML='<span class="bad">'+esc(r.err||'格式錯誤')+'</span>';return}
    if(r.special){el.textContent='開機時執行';return}
    const ns=[];for(const d of cronRuns(r,new Date(),new Date(Date.now()+400*864e5))){ns.push(fmtWhen(d));if(ns.length>=3)break}
    el.innerHTML='<b>'+esc(describeCron(r))+'</b> → 接下來：'+esc(ns.join('、')||'—')};
  $('#modal-body').addEventListener('input',()=>{const rb=$('#cf-reboot').checked;[0,1,2,3,4].forEach(i=>$('#cf'+i).disabled=rb);prev()});
  $$('#modal-body [data-preset]').forEach(b=>b.onclick=()=>{const v=b.dataset.preset;if(v==='@reboot'){$('#cf-reboot').checked=true}else{$('#cf-reboot').checked=false;v.split(' ').forEach((x,i)=>$('#cf'+i).value=x)}$('#modal-body').dispatchEvent(new Event('input'))});
  prev();
  if(!await p)return;const line=build();const r=parseCron(line);
  if(r.type!=='job'||!r.cmd){toast('格式錯誤：'+(r.err||'缺少指令'),'err');return}
  const keepDis=cur&&cur.disabled?'#DISABLED# ':'';setCronLine(idx,keepDis+line);toast('已更新，記得按「儲存到 crontab」','warn');
}
async function saveCron(){if(!await confirmBox('儲存 crontab','將覆寫目前的 crontab（舊內容會自動備份）。確定？','儲存','primary'))return;
  try{const r=await api('/api/cron',{text:S.cronText});if(!r.ok){toast(r.error,'err',12000);return}toast('crontab 已儲存');await loadCron();renderCron()}catch(e){toast(e.error||'失敗','err')}}

/* ---------- system tab ---------- */
function renderSystem(){const s=S.sys;
  $('#tab-system').innerHTML=`<div class="grid2">
   <div class="card box"><h3 style="margin-top:0">系統資訊</h3><dl class="kv">
    <dt>macOS</dt><dd>${esc(s.macos)}${s.demo?' <span class="badge orange">示範模式</span>':''}</dd><dt>使用者</dt><dd>${esc(s.user)}（UID ${s.uid}）${s.euid===0?' <span class="badge red">以 root 執行</span>':''}</dd>
    <dt>家目錄</dt><dd><code>${esc(s.home)}</code></dd><dt>備份資料夾</dt><dd><code>${esc(s.backupDir)}</code><div class="sub">修改前的 plist、刪除的檔案、舊 crontab 都會放這裡</div></dd>
    <dt>可用 Python</dt><dd>${(s.pythons||[]).map(p=>`<div><code>${esc(p)}</code></div>`).join('')||'—'}</dd></dl></div>
   <div class="card box"><h3 style="margin-top:0">launchd 設定檔位置</h3><table><tbody>${Object.entries(s.scopes).map(([k,v])=>`<tr><td><b>${esc(v.name)}</b><div class="sub"><code>${esc(v.dir)}</code></div></td><td>${v.exists?'':'<span class="pill gray">不存在</span>'} ${v.system?'<span class="pill gray">唯讀 (SIP)</span>':v.editable?'<span class="pill green">可寫入</span>':'<span class="pill orange">需 sudo</span>'}</td></tr>`).join('')}</tbody></table>
    <div class="help" style="margin-top:8px">Agent 在你登入後以你的身分執行；Daemon 在開機時以 root 執行，不需登入。個人腳本放「我的 Agent」即可。</div></div>
   </div>
   <div class="card box" style="margin-top:14px"><h3 style="margin-top:0">App 設定</h3>
    <label class="chk"><input type="checkbox" id="pref-appwin" ${s.prefs&&s.prefs.appWindow?'checked':''}> 以獨立視窗開啟（需要 Chrome／Edge／Brave；沒有的話會用預設瀏覽器）</label>
    <div class="help">${s.appMode?'目前由 App 在背景執行：關閉視窗後閒置 15 分鐘會自動結束，也可以按右上角 ⏻ 立即結束。再次開啟 App 會回到同一個背景程式。':'目前是從終端機執行，關閉終端機或按 Ctrl+C 就會結束。'}</div></div>
   <div class="card box" style="margin-top:14px"><h3 style="margin-top:0">定時喚醒／開機（pmset）</h3>
    <p class="sub" style="margin-top:0">Mac 睡眠時排程不會執行。若需要準時跑（例如開盤前），可以設定在排程前幾分鐘自動喚醒：</p>
    <pre class="mono">${esc(s.pmset||'（沒有排程）')}</pre>
    <div class="row" style="margin-top:10px"><span>平日</span><input id="pm-time" value="08:40" style="max-width:90px" class="mono"><select id="pm-days" style="max-width:160px"><option value="MTWRF">週一～五</option><option value="MTWRFSU">每天</option><option value="SU">週末</option></select>
     <select id="pm-type" style="max-width:200px"><option value="wakeorpoweron">喚醒或開機</option><option value="wake">只喚醒</option></select><button class="btn sm" data-ui="pm-gen">產生指令</button><button class="btn sm" data-ui="pm-clear">取消喚醒排程的指令</button></div>
    <pre class="mono" id="pm-out" style="margin-top:10px" hidden></pre></div>
   <div class="grid2" style="margin-top:14px">
   <div class="card box"><h3 style="margin-top:0">常見問題排解</h3><ul class="tips">
    <li><b>結束碼 78 / 127</b>：找不到執行檔。launchd 不會展開 <code>~</code>，PATH 只有 /usr/bin:/bin，請全部用絕對路徑。</li>
    <li><b>手動跑正常、排程跑失敗</b>：多半是環境變數不同（PATH、venv）。直接指定 venv 的 python，或在環境變數設定 PATH。</li>
    <li><b>Operation not permitted</b>：存取「文件／桌面／下載」或外接磁碟被隱私權保護擋下。到「系統設定 › 隱私權與安全性 › 完整磁碟取用權限」加入對應程式（python3、bash 等）。</li>
    <li><b>日誌是空的</b>：Python 輸出被緩衝，請設定 <code>PYTHONUNBUFFERED=1</code> 或在 print 加 <code>flush=True</code>。</li>
    <li><b>Bootstrap failed: 5</b>：已經載入過（先卸載）、被停用（先啟用）、或 plist 格式／權限有誤。</li>
    <li><b>改了 plist 沒生效</b>：launchd 不會自動重讀，要「重新載入」。本工具儲存時預設會自動重新載入。</li>
    <li><b>Mac 睡著時沒跑</b>：StartCalendarInterval 會在喚醒後補跑一次；StartInterval 不補。需要準時請用上方 pmset 喚醒。</li>
    <li><b>「登入項目與延伸功能」跳出通知</b>：macOS 13 以後新增背景項目會通知，這是正常的。</li>
   </ul></div>
   <div class="card box"><h3 style="margin-top:0">launchctl 速查</h3><table class="cheat"><tbody>
    <tr><td><code>launchctl bootstrap gui/${s.uid} 檔案.plist</code></td><td>載入</td></tr>
    <tr><td><code>launchctl bootout gui/${s.uid}/Label</code></td><td>卸載</td></tr>
    <tr><td><code>launchctl kickstart -k gui/${s.uid}/Label</code></td><td>立即（重新）執行</td></tr>
    <tr><td><code>launchctl enable / disable gui/${s.uid}/Label</code></td><td>啟用／停用</td></tr>
    <tr><td><code>launchctl print gui/${s.uid}/Label</code></td><td>詳細狀態</td></tr>
    <tr><td><code>launchctl list | grep -v com.apple</code></td><td>列出已載入項目</td></tr>
    <tr><td><code>plutil -lint 檔案.plist</code></td><td>檢查格式</td></tr>
    <tr><td><code>log show --last 1h --predicate 'subsystem == "com.apple.xpc.launchd"' | grep Label</code></td><td>launchd 系統日誌</td></tr>
   </tbody></table><div class="help" style="margin-top:8px">Mac 排程管理器 v${esc(s.version)} · 只監聽 127.0.0.1</div></div></div>`;
}

/* ---------- events ---------- */
function switchTab(t){S.tab=t;$$('#tabs button').forEach(b=>b.classList.toggle('on',b.dataset.tab===t));['jobs','timeline','cron','system'].forEach(k=>$('#tab-'+k).hidden=k!==t);
  if(t==='timeline')renderTimeline();if(t==='cron')renderCron();if(t==='system')renderSystem();$('#btn-new').hidden=t==='cron'}
document.addEventListener('click',async e=>{
  const t=e.target;let el;
  if((el=t.closest('#tabs button')))return switchTab(el.dataset.tab);
  if((el=t.closest('[data-act]'))){e.stopPropagation();return act(el.dataset.path,el.dataset.act)}
  if((el=t.closest('.stat'))){S.status=el.dataset.st;$('#st-filter').value=S.status;return renderJobs()}
  if((el=t.closest('.chip[data-scope]'))){const k=el.dataset.scope;S.scopes.has(k)?S.scopes.delete(k):S.scopes.add(k);return renderJobs()}
  if((el=t.closest('#jobs-body tr[data-path]'))||(el=t.closest('.tl-item[data-path]')))return openJob(el.dataset.path);
  if(t.closest('[data-gocron]'))return switchTab('cron');
  if(t.closest('#d-close')||t.id==='drawer-bg')return closeDrawer();
  if((el=t.closest('[data-dtab]'))){const nt=el.dataset.dtab;if(S.dtab==='xml'&&S.xmlDirty&&nt!=='xml'){if(!await xmlToForm(false)){toast('XML 格式錯誤，請先修正','err');return}}
    if(nt==='xml'&&S.edDirty&&!S.xmlDirty)await lintNow();S.dtab=nt;return renderDrawer()}
  if((el=t.closest('[data-calop]')))return calOp(el.dataset.calop);
  if((el=t.closest('[data-calrm]'))){S.calRows.splice(+el.dataset.calrm,1);writeCal();$('#cal-block').innerHTML=calEditorHTML();calPreview();S.edDirty=true;return scheduleLint()}
  if((el=t.closest('[data-ui]'))){e.preventDefault();const u=el.dataset.ui;
    if(u==='save')return saveJob();
    if(u==='revert'){if(await confirmBox('還原變更','放棄所有未儲存的修改？','還原')){S.edDirty=false;S.xmlDirty=false;return openJob(S.sel.path,S.dtab)}return}
    if(u==='helper')return applyHelper();
    if(u==='dup'){const p=clone(S.sel.job.plist||{});p.Label=(p.Label||'job')+'.copy';const nl={Label:p.Label};Object.assign(nl,p);return openNew(nl)}
    if(u==='reveal'){const r=await api('/api/reveal',{path:S.sel.path});return r.ok?toast(S.sys.demo?'（示範模式）會在 Finder 中顯示':'已在 Finder 中顯示'):toast(r.error,'err')}
    if(u==='gologs'){S.dtab='logs';return renderDrawer()}
    if(u==='log-refresh')return loadLog();
    if(u==='log-console'){const r=await api('/api/reveal',{path:$('#log-src').value,app:'Console'});return r.ok?null:toast(r.error||'無法開啟','err')}
    if(u==='status-refresh')return renderStatus();
    if(u==='xml-check'){const r=await api('/api/lint',{xml:$('#xml-ta').value,path:S.sel.path,scope:S.sel.job.scope});$('#xml-msg').innerHTML=r.ok?lintHTML(r.warnings):`<div class="lw error">${esc(r.error)}</div>`;return}
    if(u==='xml-apply'){if(await xmlToForm(false)){S.dtab='edit';renderDrawer();toast('已套用到表單')}return}
    if(u==='xml-copy')return copyText($('#xml-ta').value);
    if(u==='pm-gen'){const tm=$('#pm-time').value.trim();if(!/^\d{1,2}:\d{2}$/.test(tm))return toast('時間格式 HH:MM','warn');const o=$('#pm-out');o.hidden=false;o.textContent=`sudo pmset repeat ${$('#pm-type').value} ${$('#pm-days').value} ${tm}:00`;return copyText(o.textContent)}
    if(u==='pm-clear'){const o=$('#pm-out');o.hidden=false;o.textContent='sudo pmset repeat cancel';return copyText(o.textContent)}
  }
  if((el=t.closest('[data-cron]'))){const c=el.dataset.cron;
    if(c==='add')return editCron(null);
    if(c==='raw'){if(S.cronRaw&&$('#cron-raw'))S.cronText=$('#cron-raw').value;S.cronRaw=!S.cronRaw;return renderCron()}
    if(c==='save'){if(S.cronRaw&&$('#cron-raw'))S.cronText=$('#cron-raw').value;return saveCron()}
    if(c==='revert'){S.cronText=S.cronOrig;return renderCron()}}
  if((el=t.closest('[data-cronedit]')))return editCron(+el.dataset.cronedit);
  if((el=t.closest('[data-crondel]'))){if(await confirmBox('刪除','刪除這一行？（按「儲存到 crontab」後才會生效）','刪除'))setCronLine(+el.dataset.crondel,null);return}
  if((el=t.closest('[data-crontog]'))){const i=+el.dataset.crontog;const l=S.cronText.split('\n')[i];setCronLine(i,/^#DISABLED#/.test(l)?l.replace(/^#DISABLED#\s*/,''):'#DISABLED# '+l);return}
});
document.addEventListener('input',e=>{
  if(e.target.id==='q'){S.q=e.target.value.trim();return renderJobs()}
  if(e.target.id==='xml-ta'){S.xmlDirty=true;const m=$('#dirty-mark');if(m)m.textContent='● 有未儲存的變更';return}
  if(e.target.id==='cron-raw'){S.cronText=e.target.value;const b=$('[data-cron=save]');if(b)b.disabled=false;return}
  onEdInput(e)});
document.addEventListener('change',async e=>{const id=e.target.id;
  if(id==='st-filter'){S.status=e.target.value;return renderJobs()}
  if(id==='apple-toggle'){S.apple=e.target.checked;return loadJobs()}
  if(id==='tl-range'){S.range=+e.target.value;return renderTimeline()}
  if(id==='tl-loaded'){S.onlyLoaded=e.target.checked;return renderTimeline()}
  if(id==='log-src'||id==='log-n')return loadLog();
  if(id==='pref-appwin'){const r=await api('/api/prefs',{appWindow:e.target.checked});S.sys.prefs=r.prefs;return toast('已儲存，下次開啟 App 時生效')}
  if(id==='log-auto'){stopLogTimer();if(e.target.checked)S.logTimer=setInterval(()=>{if(!$('#log-pre'))return stopLogTimer();loadLog()},3000);return}
  if(e.target.matches('select[data-t],select[data-cal],input[type=checkbox][data-t]'))return;  // handled by input
  if(e.target.closest('#ed-form'))onEdInput(e)});
document.addEventListener('keydown',e=>{if(e.key==='Escape'){if($('#modal').classList.contains('show'))return;if(document.body.classList.contains('drawer-open'))closeDrawer()}
  if((e.metaKey||e.ctrlKey)&&e.key==='s'&&document.body.classList.contains('drawer-open')&&!$('#df').hidden){e.preventDefault();saveJob()}});
$('#btn-refresh').onclick=async()=>{await loadJobs();await loadCron();if(S.tab==='cron')renderCron();if(S.tab==='system'){await loadSys();renderSystem()}toast('已重新整理')};
$('#btn-new').onclick=newJobDialog;
$('#btn-quit').onclick=async()=>{if(!await confirmBox('結束程式','結束背景程式？之後可以再從 App 開啟。','結束'))return;
  try{await api('/api/shutdown',{})}catch(e){}clearInterval(pingT);
  document.body.innerHTML='<div style="padding:60px;text-align:center;font-family:-apple-system,sans-serif"><h2>已結束 Mac 排程管理器</h2><p style="color:#888">可以關閉這個視窗了。排程本身由 macOS 管理，不受影響。</p></div>';setTimeout(()=>window.close(),800)};
let pingFail=0;const pingT=setInterval(async()=>{try{await api('/api/ping');pingFail=0;$('#conn-lost').hidden=true}catch(e){if(++pingFail>=2)$('#conn-lost').hidden=false}},30000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)api('/api/ping').then(()=>{$('#conn-lost').hidden=true;pingFail=0}).catch(()=>{$('#conn-lost').hidden=false})});
setInterval(()=>{if(!document.hidden&&S.tab==='jobs')loadJobs(true)},15000);
(async()=>{try{await loadSys();await Promise.all([loadJobs(),loadCron()])}catch(e){document.body.innerHTML='<div style="padding:40px"><h2>無法連線</h2><p>'+esc(e.error||e)+'</p><p>請確認終端機中的程式仍在執行，並使用完整網址開啟。</p></div>'}})();
</script></body></html>"""


# ---------------------------------------------------------------- main
def main():
    global DEMO, DEMO_SIM, PORT, APP_MODE, SERVER
    ap = argparse.ArgumentParser(description="Mac 排程管理器（launchd / cron 圖形介面）")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="不要自動開啟瀏覽器")
    ap.add_argument("--demo", action="store_true", help="示範模式：使用假資料，不動到系統")
    ap.add_argument("--launch", action="store_true", help=argparse.SUPPRESS)   # .app 入口
    ap.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)    # .app 背景伺服器
    ap.add_argument("--idle", type=int, default=900, help=argparse.SUPPRESS)  # 閒置幾秒後自動結束
    a = ap.parse_args()
    if a.launch:
        launch(["--demo"] if a.demo else [])
        return
    APP_MODE = a.serve
    DEMO = a.demo or not IS_MAC
    if DEMO:
        if not IS_MAC and not a.demo:
            print("偵測到非 macOS 系統，自動進入示範模式。")
        root = tempfile.mkdtemp(prefix="macsched-demo-")
        init_scopes(root)
        DEMO_SIM = DemoSim(root)
    else:
        init_scopes()
    for port in range(a.port, a.port + 30):
        try:
            SERVER = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            PORT = port
            break
        except OSError:
            continue
    if not SERVER:
        alert("找不到可用的埠號")
        sys.exit(1)
    url = f"http://127.0.0.1:{PORT}/?t={TOKEN}"
    print("=" * 60)
    print(f"  Mac 排程管理器 v{APP_VERSION}{'（示範模式）' if DEMO else ''}  {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"  網址：{url}")
    print("  按 Ctrl+C 結束" if not APP_MODE else f"  App 模式：閒置 {a.idle} 秒後自動結束")
    print("=" * 60, flush=True)
    if APP_MODE:
        write_state()
        LAST_SEEN[0] = time.time()
        threading.Thread(target=watchdog, args=(a.idle,), daemon=True).start()
    if not a.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        SERVER.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        clear_state()
        print("已結束。", flush=True)


if __name__ == "__main__":
    main()
