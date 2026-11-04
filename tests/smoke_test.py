#!/usr/bin/env python3
"""冒煙測試：以示範模式啟動伺服器，確認主要 API 都能正常回應。不會動到真實系統。"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src", "mac_scheduler.py")
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def main():
    p = subprocess.Popen([sys.executable, SRC, "--demo", "--no-browser", "--port", "18765"],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        url = None
        t0 = time.time()
        while time.time() - t0 < 15:
            line = p.stdout.readline()
            m = re.search(r"(http://127\.0\.0\.1:\d+)/\?t=(\S+)", line)
            if m:
                base, token = m.group(1), m.group(2)
                break
        else:
            raise SystemExit("伺服器沒有啟動")

        def call(path, body=None, tok=token):
            req = urllib.request.Request(base + path, headers={"X-Token": tok, "Content-Type": "application/json"},
                                         data=json.dumps(body).encode() if body is not None else None)
            with opener.open(req, timeout=10) as r:
                return json.loads(r.read())

        # 權杖保護
        try:
            call("/api/jobs", tok="wrong")
            raise SystemExit("沒有權杖也能存取 API")
        except urllib.error.HTTPError as e:
            assert e.code == 403
        with opener.open(f"{base}/?t={token}", timeout=10) as r:
            assert "Mac 排程管理器" in r.read().decode()

        assert call("/api/ping")["ok"]
        sysinfo = call("/api/system")
        assert sysinfo["demo"] is True
        jobs = call("/api/jobs")["jobs"]
        assert len(jobs) >= 5, jobs
        assert any(j["error"] for j in jobs), "示範資料應包含一個解析失敗的檔案"

        lint = call("/api/lint", {"plist": {"Label": "x", "ProgramArguments": ["~/bin/run.sh"]}})
        assert any(w["level"] == "error" for w in lint["warnings"]), lint

        home = sysinfo["home"]
        new = {"Label": "com.example.smoke", "ProgramArguments": ["/bin/echo", "hi"],
               "StartCalendarInterval": {"Hour": 9, "Minute": 0},
               "StandardOutPath": f"{home}/Library/Logs/smoke/out.log"}
        r = call("/api/save", {"plist": new, "reload": True, "loadAfter": True})
        assert r["ok"] and r["loaded"], r
        path = r["path"]
        assert call("/api/action", {"path": path, "action": "start"})["ok"]
        assert "手動執行" in call(f"/api/log?path={urllib.request.quote(new['StandardOutPath'])}")["text"]
        assert call(f"/api/print?path={urllib.request.quote(path)}")["rc"] == 0
        assert call("/api/action", {"path": path, "action": "delete"})["ok"]

        assert call("/api/cron", {"text": "0 3 * * * /usr/bin/true\n"})["ok"]
        assert "/usr/bin/true" in call("/api/cron")["text"]
        print("✓ 冒煙測試通過")
    finally:
        p.terminate()
        p.wait(timeout=5)


if __name__ == "__main__":
    main()
