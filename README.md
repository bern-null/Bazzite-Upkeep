# Bernal's Upkeep Launcher

*Tactical Upkeep Action*

Keeps a couch-gaming PC working: it updates the system, your apps, Decky and your Decky
plugins, notices when one of them breaks, works out which one did it, and puts it back.

> **Designed specifically for Bazzite, built to be compatible with SteamOS.**
> The first time you open the panel it asks which one you have (it detects it for you).

It runs at the lowest CPU and disk priority, waits while a game is open, and never uses
the graphics card. No AI is involved when it runs.

## What it looks like

![Five pages of the panel: All clear, Alert, the list of updates, Equipment and Do it yourself](screenshots/panel.png)

*The panel, in Decky's Quick Access menu. Five of its pages, drawn with sample data.*

![The rescue screen saying All clear](screenshots/rescue-screen.png)

*The rescue screen, which works when Decky is down.*

## What it does

**Keeps things up to date**
- The **system** (`rpm-ostree` on Bazzite, `steamos-update` on SteamOS)
- **Flatpak** apps, and the shared parts they run on
- **Decky Loader**
- **Decky store plugins**
- **GitHub plugins** (the ones that aren't in the store): it tells you about a new release
  and installs it only when you pick it yourself
- Update everything, or choose exactly which things. Keep a plugin on its version with one switch.
- Anything it couldn't check is listed as **Not checked**, never as up to date.

**Finds what broke, and why**
- A check after every start, after Steam or Decky restarts, and after every update: is Decky
  running, did its menu load inside Steam, did every plugin load, is each plugin's
  background part alive.
- It reads Steam's and Decky's own logs, so it also sees a plugin whose screen crashed
  inside Steam without Decky noticing.
- It compares what you have now with the last time everything worked, and names the cause
  with a confidence from **Unlikely** to **Confirmed**. When two things changed together it
  says it isn't sure instead of guessing.
- Steam and Decky have to fit each other. It knows which pairs crash, learns new ones from
  your own PC, and never offers a version that is known not to fit. A Decky that doesn't
  fit your Steam is shown as "is out", with the reason, and can't be picked.

**Puts it back**
- **Save points**: every time everything works, it keeps a copy of Decky, each plugin,
  each plugin's settings and Steam's own program files. They sit on the same disk, so on
  Bazzite they take almost no extra space.
- Go back **one plugin**, **a set of plugins**, **Decky**, or **Steam and Decky together**.
- Every fix makes a save point first, so **Undo the last fix** works. It is offered for two weeks.
- A plugin that one of Upkeep's own updates broke is put back by itself, when it clearly is the cause.
- After a fix it keeps watching for a minute, and says plainly whether it worked.

**Tells you how to do the rest yourself**
- What it can't undo (a system update, a PC that won't reach Game Mode) has a
  **Do it yourself** page with the exact steps for your system, and says which steps were
  really tried.

**Still works when Decky is down**
- A full-screen **rescue screen** that doesn't need Decky. It opens by itself when Decky's
  menu is down, and it is in your Steam library. Controller, keyboard, mouse and touch all work.
- Everything is also a typed command, for Desktop Mode.

## Light on the PC

Measured next to 18 other Decky plugins:

- **The panel's code is about 88 KB** (other plugins: 9 KB to 2.4 MB), and its whole folder
  is the smallest of the 19.
- **Its background part uses about 24 MB of memory**, which is what any Decky plugin with a
  background part uses.
- **With the menu closed it checks in once a minute**, and each check takes a fraction of a
  thousandth of a second. Its page, its animations and its one-second updates only exist
  while you are looking at them.
- **The rescue screen** draws 5 pictures a second while its radar turns, 2 when nothing
  moves, and 1 when another program is in front of it.
- Everything that does real work (updates, checks, save points) runs at the lowest
  priority, and nothing that restarts Decky or Steam happens while a game is open.

## Status: early build

This is new, and it changes your system. Try it on a PC you can afford to troubleshoot.

- **Built and tested on one PC:** Bazzite 45 with Decky Loader 3.3.1.
- **In use on that PC:** installed with the installer, the first look and the first save
  point made, the panel driven with a controller, the rescue screen added to the library,
  and Flatpak updates installed through the panel (13 apps and the shared parts they run
  on), with everything working afterwards.
- **Tested in a practice copy of that PC** (real systemd, the real Decky program, copies of
  the real plugins, running as root): a first install, a first install that was interrupted
  and run again, an update from the first release (0.1.0), the first save point, a plugin
  that broke by updating itself and was put back, a Decky that doesn't fit Steam being
  noticed and the old one put back, a Steam update being noticed, a store plugin update,
  the rescue screen driven with button presses only, and a restart.
- **Every button of the panel was pressed in a hidden browser**, and what each one asks for
  was checked against what the program accepts.
- **Not tested yet on a real system:** the rescue screen on a real TV, putting an old Steam
  back with the button inside Game Mode (the same steps were done by hand), a system update
  under this version, and waking the PC from sleep for an update.
- **Never run on SteamOS.** It was written for it from Valve's documentation.

Found a problem? Open an issue with `~/upkeep/latest.txt` and the output of
`journalctl -u 'upkeep-*' --since today`. Look them over first: they can contain the names
of your plugins and apps.

## Install

You need Decky Loader already installed.

1. Switch to **Desktop Mode** and open **Konsole**. On SteamOS, if you never set a
   password, set one first with `passwd`.
2. Get the project and run the installer. It asks for your password once.
   ```bash
   git clone https://github.com/bern-null/Bazzite-Upkeep.git
   cd Bazzite-Upkeep
   bash install.sh
   ```
   Prefer a download? On the GitHub page press **Code → Download ZIP**, unpack it, and run
   `bash install.sh` in that folder.
3. Go back to Game Mode and open the Quick Access menu (**…** button) → Decky →
   **Bernal's Upkeep Launcher**. Confirm your system on the first screen.
4. Press **Add the rescue screen** once. That puts it in your library, so it can open by
   itself when Decky is down.

About two minutes after installing, it looks everything over and makes the first save point.

Good to know:
- The installer checks that the new copy is complete and starts on your PC before it
  replaces anything. If it stops halfway, run it again: it picks up where it was.
- A first install switches on a nightly run at 4:00 AM. Change or stop it in the panel
  under **Settings → Update by itself**. Switching the schedule on never starts an update
  on the spot.
- On Bazzite, if its own auto-updater (`uupd`) is on, the installer offers to turn it off
  so the two don't both update the system.
- Installing restarts Decky, which reloads Steam's menus. If a game is open, the installer
  asks before it goes on, and stops if nobody answers.
- If Upkeep is in the middle of something, the installer waits for it (five minutes at most).
- On SteamOS the programs go to `~/homebrew/upkeep/`, because the system folders are
  read-only there. Use `~/homebrew/upkeep/upkeep` wherever this page says `upkeep`.
- `bash install.sh --distro steamos` (or `bazzite`) forces the system, and
  `bash install.sh --no-panel` leaves the Decky panel alone.

**To update Upkeep itself**, get the new version the same way and run `bash install.sh`
again. Your settings, your schedule and your save points stay.

## The panel

| Page | What it is for |
|---|---|
| Main page | **All clear**, **Caution** or **Alert**, a radar of what's installed, and the cause when something is broken |
| **Answer the call** | What happened, the best fix first, and what each fix will do before you confirm it |
| **Evidence** | Who is blamed, who is ruled out and why, and the log lines behind it |
| **Equipment** | Everything it looks after, in groups: Steam and Decky, Decky store plugins, GitHub plugins, system and apps. Update, hold, turn off or go back one item |
| **Save points** | Go back to a moment when everything worked, completely or only the items you pick |
| **Do it yourself** | The steps for what Upkeep can't undo, written for your system |
| **Settings** | The schedule, what is updated by itself, the rescue screen, the last report |
| **Something else not working?** | For a plugin that misbehaves without leaving an error: tell Upkeep, and it looks for the cause |

**B** always goes back one page. Nothing is changed before you press **Go ahead**.
What you picked under **Check for updates** stays picked when it looks again.
If you'd rather have no moving parts, switch on **Settings → Plain look**.

## When things happen by themselves

| What | When |
|---|---|
| A look after Steam or Decky started | About two minutes after each start. Changes nothing: if something is broken it shows **Alert** and offers the fix |
| A look after the PC started | Two minutes after start-up. Starts Decky again if it isn't running, with a fresh copy of the same version if needed. Never changes a version |
| Updates, then a check | On your schedule. Waits while a game is open, and leaves Decky and plugins for later if a game was opened meanwhile |
| The rescue screen opening | When Decky's menu is down, no game is open, and you added it to your library |

Sleep: the schedule can wake the PC for its run. If the PC woke only for that and nobody
touched it, it goes back to sleep afterwards (`SLEEP_AFTER_WAKE`). If it was asleep with a
game open, the run is skipped and the PC sleeps again after three minutes. A PC that you
woke yourself is never put to sleep.

It never restarts Decky or Steam while a game is open, never rolls the system back by
itself, and never installs a Decky that is known not to fit your Steam.

## Typed commands

For Desktop Mode → Konsole, or over SSH.

| Command | What it does |
|---|---|
| `upkeep show` | Print the latest report |
| `upkeep manual` | Print the do-it-yourself steps for this system |
| `sudo upkeep scan` | Look for problems now and say what caused them |
| `sudo upkeep check` | See what could be updated. Installs nothing |
| `sudo upkeep run --manual` | Update everything now |
| `sudo upkeep run --manual --only ITEM...` | Update only what you name |
| `sudo upkeep saves` | List the save points |
| `sudo upkeep save` | Make a save point now |
| `sudo upkeep load ID [ITEM...]` | Go back to a save point, completely or only these items. `last` is the newest one that worked |
| `sudo upkeep undo` | Undo the last fix |
| `sudo upkeep off PLUGIN...` / `on PLUGIN...` | Turn plugins off, and on again |
| `sudo upkeep good` | Say that everything works again |
| `sudo upkeep restart-decky` | Restart Decky |
| `sudo upkeep reinstall-decky` | A fresh copy of the Decky version you have. Never a newer one |
| `sudo upkeep rollback-decky` | Go back one Decky version (`sudo upkeep rollback-info` shows where to) |
| `sudo upkeep hold-steam` / `release-steam` | Stop Steam from updating itself, or let it again |
| `upkeep version` | Print the version |

`--only` takes `system`, `decky`, `runtimes` (the shared parts), `plugin:<folder>`,
`flatpak:<system|user>:<app id>`. `load` takes `steam`, `decky`, `plugin:<folder>`.

## Settings: `/etc/upkeep.conf`

Most of these have a switch in the panel. The rest are edited here, with `sudo`.

| Setting | What it does |
|---|---|
| `UPDATE_SYSTEM`, `UPDATE_FLATPAKS`, `UPDATE_DECKY`, `UPDATE_PLUGINS` | `no` means only report what is available |
| `HOLD_PLUGINS` | Plugins to keep on their version, as `Name One, Name Two`. For plugins you changed by hand |
| `GITHUB_PLUGINS` | Where plugins that aren't in the store come from, as `Name=owner/repo, ...` |
| `FIX_SCRIPTS` | Your own script that puts your changes to a plugin back after an update, as `Name=/full/path/to/script`. Runs as you, never as root |
| `RESCUE_SCREEN` | `no` stops the rescue screen from opening by itself |
| `SLEEP_AFTER_WAKE` | Put the PC back to sleep if it woke up only to update |
| `GAME_WAIT_HOURS` | How long a scheduled run waits for a game to close |
| `KEEP_REPORTS_DAYS`, `KEEP_BACKUPS` | How long reports are kept, and how many save points |
| `STORE_DIR` | Where save points live. Blank means `.upkeep` beside your home folder |

## Where things are

- `~/upkeep/latest.txt`: the latest report. `~/upkeep/reports/`: older ones.
- `~/upkeep/status.json`: what the panel and the rescue screen show.
- `.upkeep` beside your home folder (`/var/home/.upkeep` on Bazzite, `/home/.upkeep` on
  SteamOS): save points, kept Decky and Steam versions, and the history. Only root can
  change it, so nothing else on the PC can tamper with what gets restored.
- Logs: `journalctl -u 'upkeep-*'`

## Uninstall

First, with no game open: turn back on any plugin you turned off through Upkeep
(**Equipment**, or `sudo upkeep on NAME`), because they stay off otherwise.

Then, in Desktop Mode → Konsole:

```bash
sudo upkeep release-steam        # only if Upkeep is holding Steam back and you want it to update again
sudo systemctl disable --now upkeep-run.timer upkeep-boot.timer upkeep-watch.path upkeep-watch.service upkeep-request.socket
sudo systemctl stop upkeep-run.service upkeep-boot.service upkeep-job.service 'upkeep-request@*.service'
sudo rm -rf /etc/systemd/system/upkeep-*
sudo find /etc/systemd/system -name 'upkeep-*' -type l -delete
sudo rm -f /var/lib/systemd/timers/stamp-upkeep-*.timer /etc/upkeep.conf /etc/upkeep.first-install
sudo systemctl daemon-reload
sudo systemctl reset-failed 'upkeep*'
sudo rm -f /usr/local/bin/upkeep /usr/local/bin/upkeep-rescue      # Bazzite
sudo rm -rf ~/homebrew/upkeep                                      # SteamOS
sudo rm -rf ~/homebrew/plugins/Upkeep ~/homebrew/plugins/.upkeep-panel-new ~/homebrew/plugins/.upkeep-staging
sudo rm -rf ~/homebrew/settings/Upkeep ~/homebrew/logs/Upkeep /run/upkeep /run/upkeep.lock /run/upkeep.sock
sudo systemctl restart plugin_loader
rm -f ~/.config/environment.d/98-upkeep-steam.conf
sudo systemctl enable --now uupd.timer                             # Bazzite: its own auto-updater back on
```

Some of these say that a unit isn't loaded or that nothing matched. That is fine.

That leaves your reports in `~/upkeep` and your save points in `.upkeep` beside your home
folder. To delete those too:

```bash
sudo rm -rf ~/upkeep
sudo rm -rf "$(dirname "$(realpath ~)")/.upkeep"
```

If you set `STORE_DIR`, the save points are in that folder instead.

Then remove **Bernal's Upkeep Launcher** from your Steam library like any other non-Steam game.

## Do it yourself

The panel's **Do it yourself** page and `upkeep manual` show these with the details filled
in for your PC.

| Problem | What to do |
|---|---|
| Decky's menu is gone | Open **Bernal's Upkeep Launcher** from your Steam library, or in Desktop Mode run `sudo upkeep scan`, then `upkeep show` |
| Go back to when it worked | `sudo upkeep load last` |
| A Steam update broke Decky | The panel offers **Put Steam … back** when it has a copy. By hand: `upkeep manual` prints the one command |
| Let Steam update itself again | `sudo upkeep release-steam`, then restart Steam and update Decky right after |
| A system update broke something (Bazzite) | `rpm-ostree rollback`, then restart. Or press Esc once while the PC starts and pick the second entry |
| A system update broke something (SteamOS) | Hold **…** while pressing power, and choose the entry that says Previous |
| Game Mode doesn't come up at all | Connect a keyboard, press Ctrl + Alt + F3, log in, and run `sudo upkeep load last` |
| Stop the automatic updates without Decky | `sudo systemctl disable --now upkeep-run.timer` |
| Watch what it is doing | `journalctl -fu upkeep-run -u upkeep-job` |

## For people changing the code

- `upkeep.py` is the whole engine (Python 3, standard library only). `upkeep-rescue` is
  the TV screen (Python, GTK 3 and cairo, both already on Bazzite and SteamOS).
- The panel is in `decky-plugin/` and ships already built. After editing `src/`, run
  `bash decky-plugin/install-plugin.sh --rebuild` (it builds with pnpm, Homebrew, or a
  temporary container that leaves nothing behind).
- Tests: `python3 -m unittest discover -s tests`. They run on a pretend PC in a temporary
  folder, without a network and without root.
- Keep it light: the panel may only do work while its page is open. With the menu closed,
  the one thing that runs is the check-in in `src/api.ts` (`pace()`).
