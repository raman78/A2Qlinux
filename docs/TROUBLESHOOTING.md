# When something goes wrong

This page lists the messages and symptoms you may meet with Questlog under
A2Qlinux, what causes them and what to do, followed by common questions.

## What can go wrong

| Symptom | Likely cause | What to do |
|---|---|---|
| "No capture bridge: start Questlog with A2Qlinux" in Questlog | Questlog was started some other way | quit it, start "A2Qlinux" from the menu |
| "Capture bridge not reachable" | the status window was closed | start "A2Qlinux" from the menu again; after about 10 seconds it closes that Questlog and starts it with the traffic |
| "Questlog is still running from an A2Qlinux that has ended …" in the status window | the status window of an earlier start was closed, which left Questlog without traffic and without a tray icon | nothing: after about 10 seconds, so that Questlog has saved, A2Qlinux closes it and starts it again |
| Questlog's window is frozen, or stays on screen after a crash | Questlog has hung, or crashed and left parts of itself behind | choose **Quit Questlog** from the tray icon, wait until the status window closes (normally less than a minute), then start "A2Qlinux" from the menu again. If the icon is gone, start "A2Qlinux" right away: it clears the old Questlog first. The game keeps running |
| "Capture bridge closed the connection" | A2Qlinux stopped | read the status window, start again |
| "Aion 2's traffic can't be read" before you log in | harmless, it goes away on its own | log in to a server |
| "Questlog is already running in the game prefix without the capture bridge" | a Questlog started outside A2Qlinux is open | quit it from its own tray icon, start again from the menu |
| "Settings: … line N …" in the status window, or a notification about the settings file | a mistake in `~/.config/a2qlinux/config.toml` | fix that line; until then the setting keeps its default |
| Steam shows AION 2 as running after you closed it | a program the game started is still ending, or the game was started before Questlog and Questlog restarts about 10 seconds after the game; or another Windows program started in the game's environment still runs | wait 30 seconds; the status window says what it ended or which program holds the game; Stop in Steam is safe, it does not touch Questlog |
| Steam keeps saying "launching" after Questlog closes | without the launch option, Steam waits for all programs in the game's Windows environment to exit | a notification names the program after about 10 seconds; save your work there and close it. See [Starting Questlog](USING.md#starting-questlog) |
| Steam keeps saying "launching" while Questlog is open | Steam waits for all programs in the game's Windows environment to exit, and A2Qlinux could not end that wait | give it a minute: A2Qlinux then closes Questlog and reopens it once the game runs. If that does not happen, quit Questlog, then run `a2qlinux --diagnose` (below) and report it. Setting the Steam launch option avoids the wait |
| a microphone icon flickers in the tray for a second or two when Questlog starts (KDE) | Wine checks every sound input once when a program first uses sound, opening each for a moment; KDE shows its microphone indicator each time. Nothing is recorded | nothing to do; it happens once per start |
| two Questlog icons in the tray | hiding Questlog's own icon failed (up to A2Qlinux 0.10.0 this happened every time with GE-Proton on KDE) | update A2Qlinux; otherwise the status window says why. Both icons work, but use A2Qlinux's, the one with the red Q |
| Questlog's text is thin and narrow, headings too | Wine cannot draw Questlog's font in other weights and widths (A2Qlinux 0.11.0 and older did not work around it) | update A2Qlinux; if it stays, look for a line with `variable fonts` in `~/Games/Questlog/proton-stream/questlog.log` and report it |
| clicks in the game open Questlog's window | the click fix did not start | look for lines starting `[a2qlinux]` in `~/Games/Questlog/proton-stream/questlog.log` |
| after starting Questlog again during play, the meter shows no fights and the Tracker Map is empty; Questlog says "Detecting character…" | Questlog learns your character only when you log in or change zone; the same on Windows | change zone (teleport or walk into another area), or go to character select and log back in |
| Black Market Cards never shows in the shop | the overlay is off in Questlog; or Questlog is older than 0.1.59 | see "Black Market Cards and moving overlays (Alt+E)" in [USING.md](USING.md) |
| Black Market Cards shows, but the notes sit beside the cards | the overlay's UI scale size differs from the game's interface size | set them to the same size ("Black Market Cards and moving overlays (Alt+E)" in [USING.md](USING.md)) |
| Alt+E shows only a brief flash, and overlays cannot be moved over the game | Questlog is older than 0.1.59 | see "Black Market Cards and moving overlays (Alt+E)" in [USING.md](USING.md) |
| (KDE) Black Market Cards stays over other programs after Alt+Tab | only half of the KDE overlays is working: the part that hides the cards when the game is not in front did not start | go back to the game and leave the shop; since Questlog 0.1.59 the KDE overlays are not needed: remove them with `a2qlinux-setup --no-kde-overlays` |
| Questlog's **Open Folder** shows "There is no Windows program configured to open this type of file" | the game's Proton environment knows no program for opening folders | run `a2qlinux-setup --open-folders`; see "Questlog's Open Folder buttons" in [USING.md](USING.md) |
| `a2qlinux-setup` ends with "Note: Open Folder: …" | the entry could not be checked or added, for example because the game has never been started from Steam yet; the note says why | start the game once from Steam, then run `a2qlinux-setup` again; everything else is set up |
| `a2qlinux-setup` ends with "Note: KDE overlays: …" | you had asked for the KDE overlays (or set them up earlier), and KDE refused the change or a KDE tool is missing; the note says which | everything else is set up; since Questlog 0.1.59 the KDE overlays are not needed, so `a2qlinux-setup --no-kde-overlays` is the simplest way out |
| "Questlog hung at its start: … Ending it and starting it again." in the status window | Questlog got stuck while starting, a rare fault in Wine | nothing; A2Qlinux has already started it again (see "If Questlog gets stuck while starting" in [USING.md](USING.md#starting-questlog)) |
| notification "Questlog hung at its start 2 times in a row" | the same fault twice in a row, so A2Qlinux stopped trying | press Enter if a status window is open, then start "A2Qlinux" from the menu again. If it keeps happening, report it (below) |
| Questlog's overlays stay over a browser or another Linux program after you switch away from the game | A2Qlinux could not follow which window is in front, or Questlog started without its helper file | the status window, or `~/Games/Questlog/proton-stream/questlog.log`, has a line saying why (lines with `focus:`); report it with `a2qlinux --diagnose --report` |
| the overlays disappear while you use a program on your other monitor | expected: overlays hide whenever a program other than the game is in front (see "Using Questlog while you play" in [USING.md](USING.md)) | nothing; they come back when you click into the game |
| (Hyprland) the game looks blurry behind Questlog's overlays | Hyprland blurs the background even where the overlay is transparent | [turn off blur for floating Questlog windows](#hyprland-on-omarchy) |
| (Hyprland) AION 2 leaves full screen when you open Questlog | Hyprland tiles Questlog's main window beside the game | [make Questlog's window float](#hyprland-on-omarchy) |
| Questlog's main window is black while the game is in front (for example in the desktop's window overview), and shows again as soon as you click into it or switch to it | expected: Questlog stops drawing its window while the game is in front and covers it (see "Using Questlog while you play" in [USING.md](USING.md)) | nothing; move Questlog's window to another monitor if you want it readable during play |
| Questlog's main window stays black when you click into it or switch to it, and the desktop says it is "not responding"; the overlays keep working | not known yet: so far seen on GNOME only | make a report (below) while the window is black, before you close anything, and attach it to an issue |
| Questlog closes half a second after every start ("Questlog has exited (code 1)"), and `questlog.log` ends with `FileNotFoundError` for `appinfo.vdf` | A2Qlinux 0.8.1 or older, which started Questlog through protontricks; protontricks cannot read Steam's newer files | update A2Qlinux ([Updating A2Qlinux itself](UPDATING.md#updating-a2qlinux-itself)) |
| the status window ends at once with "Could not tell which Proton runs AION 2", or with "… runs in Steam Linux Runtime …, which was not found" | AION 2 has not run yet on this Steam, the Proton it last ran on was removed, or that Proton's runtime is not installed | start AION 2 once from Steam, then start A2Qlinux again |
| Questlog closes right after starting | its graphics process failed | send `~/Games/Questlog/proton-stream/questlog.log` with your report |
| notification "Questlog X does not fit this A2Qlinux yet", or the tray menu line "Questlog X not installed: does not fit yet" | the new Questlog changed something A2Qlinux relies on | keep using the current version; hover over the menu line for the reason, and see [When the newest Questlog does not fit yet](UPDATING.md#when-the-newest-questlog-does-not-fit-yet) |
| "Questlog update check failed" in the status window | no internet connection at that moment | nothing; it tries again later |
| the menu entry does nothing visible | A2Qlinux is already running and was asked to show Questlog | look for Questlog's window or open it from the red Q in the tray |
| notification "No terminal for the status window was found" | `show_terminal` is enabled and no supported terminal is installed | install one of the terminals named in the notification, or set `show_terminal = false` in [Settings](USING.md#settings) |
| notification about an unexpected Python error when the status window is disabled | the launcher encountered a Python exception | check the log named in the notification for the traceback. If no path is shown, start `a2qlinux-run` in a terminal to see the error |
| notification "Could not start A2Qlinux" | the desktop entry could not start the launcher without a terminal | check the error in the notification and the traceback in `launcher.log` if a path is shown |
| "AION 2's connection to its server uses …, which A2Qlinux does not capture on" | `interface` in the settings file leaves out the connection the game uses (a VPN, say) | add that connection to `interface`, or empty it so that every connection is used ("Settings" in [USING.md](USING.md)) |
| the game freezes after the VPN was switched off, and the status window says "… which no network interface has any more" | the game's connection to its server was tied to the VPN's address, which is gone | wait for the game to reconnect, or go back to the login screen; switch the VPN off only between play sessions |
| Questlog says "Npcap lists no adapter with this address" | a VPN was switched on or off a moment ago; or `interface` in the settings file leaves out the connection the game uses | wait a few seconds after switching a VPN; if it stays, look in the status window for "AION 2's connection to its server uses …" (the row above) |
| "AION 2's Wine prefix was not found in Steam's libraries" | the game has not been started from Steam yet, Steam is somewhere A2Qlinux does not look, or the game was installed through another launcher (PURPLE, Lutris, Heroic), which A2Qlinux does not support yet | start the game once from Steam; the message lists where A2Qlinux looked |
| "AION 2's Wine session was started by the game, and the container Steam runs it in does not show …" | the game was started first, and Questlog's folder is somewhere the game's sealed-off container does not see | move Questlog into your home folder, `/mnt`, `/opt`, `/srv`, `/run/media` or a Steam library (change `questlog_dir`, then run `a2qlinux-setup`); or set the Steam launch option, so A2Qlinux always starts before the game |
| "Only a Flatpak Steam was found" | Steam is installed from Flatpak | install Steam from your distribution or from Valve instead (see [INSTALL.md](INSTALL.md#what-you-need-before-you-start)) |
| "requires a different Python" when installing with pipx | your Python is older than 3.11 | use a newer distribution release (see [INSTALL.md](INSTALL.md#what-you-need-before-you-start)) |
| "Capture on … ended" or the notification "Capture on … stopped" | you are not yet allowed to capture: not in the `wireshark` group, not logged in again since, or on Debian and Ubuntu capturing is not allowed for the group | run `a2qlinux-setup`: it tries a capture and prints the commands still needed (see "Allowing capture" in [INSTALL.md](INSTALL.md#allowing-capture)) |
| `a2qlinux-setup`: "… already exists and is not an empty folder, but holds no Questlog.exe" | the Questlog folder holds something else, so A2Qlinux does not install into it | move that folder away, or give another one with `--questlog-dir` |
| `a2qlinux-setup`: "Questlog's download information could not be read" or "Questlog X could not be installed" | no internet connection, or the download broke off | run `a2qlinux-setup` again; nothing half-installed is left behind |
| `a2qlinux-setup`: "Questlog X does not fit this A2Qlinux yet, so Y was installed instead" | the newest Questlog changed something A2Qlinux relies on; the setup installed the newest earlier one that works | nothing; the newer version comes with the automatic updates once A2Qlinux works with it ([UPDATING.md](UPDATING.md#when-the-newest-questlog-does-not-fit-yet)) |
| `a2qlinux-setup`: "Questlog X does not fit this A2Qlinux yet … No earlier version was installed instead" | as above, and no earlier version could be installed either (the reason follows) | update A2Qlinux (`pipx upgrade a2qlinux`); if there is no newer A2Qlinux yet, install an earlier Questlog by hand ([UPDATING.md](UPDATING.md#installing-questlog-by-hand)) |
| `a2qlinux-setup` says the tray icon cannot run | see below | see below |

## The tray icon

A2Qlinux shows Questlog's icon in your desktop's system tray; its menu has
Open Questlog and Quit Questlog. `a2qlinux-setup` checks that the icon can
run and prints what stands in the way:

| What it prints | What to do |
|---|---|
| "the desktop has no system tray" | on GNOME, install and switch on the extension "AppIndicator and KStatusNotifierItem Support" (package `gnome-shell-extension-appindicator` on Debian, Ubuntu and Fedora), then log out and in; on other desktops, add the system tray to the panel |
| "xcb-cursor0 or libxcb-cursor0 is needed" | install `libxcb-cursor0` (Debian, Ubuntu, openSUSE) or `xcb-util-cursor` (Fedora, Arch) |
| another message starting with `qt.qpa` | a part of the desktop's graphics libraries is missing; the message names it |

Without a working tray icon, A2Qlinux shows Questlog's own Windows tray
icon instead, which needs a system tray too, and whose menu opens only once
under Proton. Closing the status window does not quit Questlog either; it
only stops the live traffic, until you start "A2Qlinux" from the menu again.
So get the tray icon working before you play.

## Hyprland on Omarchy

These [window rules](https://wiki.hypr.land/0.57.0/configuring/core/rules/window-rules/)
were tested on Omarchy 4.6 with Hyprland 0.57.2 and Questlog on XWayland.
Add the rule you need to `~/.config/hypr/looknfeel.lua`.

**The game looks blurry behind the overlays.** With Glassy on, even a
transparent overlay can blur the whole screen. This rule turns off blur
only for floating Questlog windows.

```lua
hl.window_rule({
  name = "questlog-floating-no-blur",
  match = {
    class = "^steam_proton$",
    title = "^(Questlog|questlog[.]gg)( - .+)?$",
    float = true,
    xwayland = true,
  },
  no_blur = true,
})
```

**AION 2 leaves full screen when you open Questlog.** This rule makes
Questlog's main window float so the game can stay full screen.

```lua
hl.window_rule({
  name = "questlog-float",
  match = { class = "^steam_proton$", title = "^Questlog$" },
  float = true,
})
```

Run `hyprctl reload && hyprctl configerrors`. Hyprland decides whether to
float a window when it first opens. For the second rule, choose **Quit
Questlog** from the tray and wait for A2Qlinux's status window to close
before starting it again. With `show_terminal = false`, check that
`a2qlinux --diagnose` says `A2Qlinux is not running`. During play this
can take about 10 seconds.
Reopening too soon cancels the quit. To undo a rule, remove its block
and repeat these steps.

## Reporting a problem

The quickest way is one command in a terminal:

```
a2qlinux --diagnose --report
```

It checks what A2Qlinux needs and how the game is started from Steam,
without changing anything, and prints one line per check: `ok`, `note`,
or `PROBLEM` with what to do. Often that line already says what is wrong;
`a2qlinux --diagnose` alone gives just these lines.

Its first lines name your system: the distribution, the kernel, the
desktop with its version, whether it runs on Wayland or X11, the
graphics card with its driver, and your screens with their scale. Further
down it names the Proton the game last ran with, and any Proton, Wine or
graphics settings made in the environment Steam and Questlog start with
(rather than in the game's launch option). Many problems show up
only on some of these, so a report from another system can then be
compared with one where things work.

With `--report` it also writes a report file in your home folder and shows
it to you. Besides the lines above, it holds the end of A2Qlinux's own log
and Questlog's output from its last two starts, which shows how Questlog
set up its graphics. A2Qlinux keeps only those two, so make the report
soon after the problem, before you start A2Qlinux twice more.

It also records what each part of Questlog is doing at that moment. If
Questlog misbehaves while it runs (a window that turns black, freezes or
is "not responding"), make the report while the problem is on screen,
before you close anything: that snapshot is then the most useful part.

Before writing the file, it replaces what could identify you: your home
folder, user name, computer name, Steam account number and network
addresses. Read it all the same. Then it asks whether to open a new issue on
GitHub in your browser. If you say yes, the issue opens filled in; you log in
with your GitHub account, drag the report file into it, say what happened
and roughly when, and submit. Nothing is sent until you press Submit, and
the issue is public.

If you prefer to report by hand:

Say which A2Qlinux you have: it is the first, greyed-out line of the tray
icon's menu, the first line of the status window (`A2Qlinux …`), or the
output of `a2qlinux --version`.

A2Qlinux writes its status messages with timestamps to `launcher.log` in
Questlog's `proton-stream` folder, whether or not you open the status
window. The default path is `~/Games/Questlog/proton-stream/launcher.log`.
Send that file and say roughly when the problem happened. The file includes
local network addresses and when Questlog and the game started and ended.
Without a status window it also records unexpected Python tracebacks when
the log is writable. When it reaches 1 MB, it moves to `launcher.log.1`
and a new file starts.

## FAQ

**Q:** Is this against the game's rules?
**A:** Questlog works the same way as on Windows: it reads a copy of the
network traffic and does not touch the game's files or memory. Whether
third-party meters are allowed is up to the game's publisher, NCSOFT. It
has not said so either way, and its rules forbid "unauthorized programs" in
general terms. Using any third-party meter is at your own risk; check the
publisher's current rules.

**Q:** Does it slow the game down?
**A:** Measured with the game running, Questlog and A2Qlinux together used
about a tenth of one CPU core and about 40 MB of graphics memory.
Questlog shows events about 0.1–0.2 seconds after they happen.

**Q:** Can I use another meter, such as NotMeter, at the same time?
**A:** A2Qlinux leaves other programs in the game's Proton environment
alone. Running both at once has not been tried.

**Q:** Is A2Qlinux made by Questlog's authors?
**A:** No. It is an independent project. Questlog is © its authors and is
not included here.
