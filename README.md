# OmarchySwickedCodex

Codex Adaptive Model Router 1.1 is the Codex companion to [OmarchySwickedDesktop](https://github.com/Swicked86/OmarchySwickedDesktop). It keeps a small global startup policy, a sourced model catalog, and local recommendations for matching models and reasoning effort to work. It defaults to ChatGPT Plus, Standard speed, and user-controlled model selection.

## Install

Python 3.10 or newer is required. On an Omarchy installation with multiple Codex homes, pass the desired account home explicitly.

```sh
python3 install.py
# For a nondefault account:
python3 install.py --codex-home /path/to/codex-home
```

The installer backs up existing global guidance before appending its marked instructions. It refuses to overwrite an installed router. Next, from the installed router directory under your selected Codex home:

```sh
python3 scripts/route.py discover
python3 scripts/quota.py read
python3 scripts/refresh.py
python3 scripts/status.py
python3 scripts/route.py complex --new-session
python3 scripts/validate.py
python3 -m unittest discover -s tests
```

Picker and quota commands use Codex app-server metadata requests without submitting inference. The catalog distinguishes public availability from a local picker observation. Use `/model` to act on a recommendation and `/status` to confirm it. Account state, logs and backups are initialized locally. Run `python3 scripts/quota.py set --window weekly --remaining 42` for manual data entry.

## Schedule and maintain

On Omarchy or another systemd Linux desktop, place the following units under your user's systemd configuration directory, normally `~/.config/systemd/user`. Replace the script path for a nondefault Codex home.

```ini
# codex-model-router.service
[Unit]
Description=Verify public Codex model intelligence when due

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 "%h/.codex/model-router/scripts/refresh.py" --if-due
TimeoutStartSec=2min
NoNewPrivileges=yes
UMask=0077
```

```ini
# codex-model-router.timer
[Unit]
Description=Check the 14-day Codex model intelligence deadline

[Timer]
OnCalendar=*-*-* 09:15:00
Persistent=true

[Install]
WantedBy=timers.target
```

```sh
systemctl --user daemon-reload
systemctl --user enable --now codex-model-router.timer
systemctl --user list-timers codex-model-router.timer
```

The timer checks the calendar deadline daily and fetches public sources only when due. The reviewer uses conditional requests and publishes validated estimates atomically. Review pending source changes in `research/latest.md`. Lifecycle, promotions, benchmark methodology, and recommendation changes require interpretation. After reviewing and validating updated records, clear individual flags with `python3 scripts/refresh.py --acknowledge models pricing`. Use `python3 scripts/refresh.py --rollback-catalog SNAPSHOT.json` with a snapshot from `research/history` to restore a prior catalog.

Edit `config.json` to adjust policy thresholds and model preferences, then run validation. Routing and outcome logging are opt-in. Project templates are available when existing documentation does not cover the same ground.

To remove startup integration, run `python3 scripts/integration.py remove`. If scheduling is enabled, disable the timer with `systemctl --user disable --now codex-model-router.timer` and stop `codex-model-router.service`. Archive the installed directory to retain backups and local state.
