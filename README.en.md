<p align="center"><img src="assets/icon.png" width="128" alt="Mac Scheduler icon"></p>

<h1 align="center">Mac Scheduler</h1>

<p align="center">
A GUI to view, create and debug macOS <b>launchd</b> and <b>cron</b> jobs.<br>
Single Python file · zero dependencies · runs locally only.
</p>

<p align="center"><a href="README.md">繁體中文</a></p>

![Overview](docs/screenshots/jobs.png)

> The interface is currently in **Traditional Chinese**. Translations are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Why

macOS schedules background jobs with launchd, but Apple ships no GUI for it. Running a script every morning means hand-writing XML plists and memorising `launchctl bootstrap gui/501 …`. When a job fails, all you get is an exit code like `78`.

Mac Scheduler turns all of this into a GUI and flags the usual mistakes for you: `~` in paths, the wrong Python or venv, missing logs, and TCC privacy blocks.

## Features

- **Overview**: every launchd job (user, global and Apple), with status, triggers, next run, PID and last exit code explained.
- **Actions**: load, unload, reload, run now, restart, stop, enable, disable, duplicate and delete.
- **Editor**
  - A form for every common plist key, plus a raw XML editor; the two stay in sync.
  - A visual calendar-interval builder with a live preview of upcoming runs.
  - Templates for common setups.
- **Live lint**: catches bad paths, missing executables, venv and TCC pitfalls as you edit.
- **Logs**: stdout and stderr viewer with error highlighting and auto-refresh.
- **Status**: the full `launchctl print` output.
- **Timeline**: upcoming runs from both launchd and cron.
- **Cron**: a table editor or raw mode, with next-run times.
- **System tools**: a `pmset` wake-schedule helper and a troubleshooting guide.
- **Safety**
  - Binds to `127.0.0.1` only, protects the API with a random token and checks the Host header.
  - Backs up files automatically before changing or deleting them.
  - Never runs root actions itself; it gives you the `sudo` commands to run instead.

## Install

Requires macOS 11+ and Python 3.8+. The built-in `/usr/bin/python3` works.

```bash
# One-liner (curl downloads are not quarantined, so Gatekeeper won't block it)
curl -fsSL https://raw.githubusercontent.com/<OWNER>/mac-scheduler/main/scripts/install.sh | bash

# Or build from source
git clone https://github.com/<OWNER>/mac-scheduler.git && cd mac-scheduler && ./scripts/build_app.sh --install

# Or just run it
python3 src/mac_scheduler.py            # add --demo for fake data
```

If you download the zip from Releases and the build is not notarized, allow it under **System Settings › Privacy & Security › Open Anyway**, or run `xattr -dr com.apple.quarantine /Applications/MacScheduler.app`.

## License

[MIT](LICENSE)
