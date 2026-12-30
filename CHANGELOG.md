# Changelog

What changed for players, release by release. Technical details are in
`docs/ARCHITECTURE.md`.

## [0.11.3] — 2026-12-30

### Fixed
- Quit Questlog, or a new start of A2Qlinux, also clears a Questlog that has
  frozen or crashed: no frozen window stays behind, and no second Questlog
  opens beside it.

## [0.11.2] — 2026-12-28

### Added
- A2Qlinux can start without its terminal window: set
  `show_terminal = false` in the settings file. Errors then come as a
  notification and in the log. The terminal stays the default.

### Changed
- Pressing Play in Steam while Questlog is open no longer closes and reopens
  Questlog when the Steam launch option is not set: the game now starts
  beside it.
- With `after_game = "close"`, only Questlog closes after the game. Other
  programs in the game's Windows environment stay open.
- A wrong value in the settings file is shown in the message about it.

### Fixed
- The white strip along the edges of Questlog's window is dark now, like the
  window itself.

## [0.11.1] — 2026-12-27

### Added
- The troubleshooting guide has two window rules for Hyprland: one stops
  the game from looking blurry behind Questlog's overlays, the other keeps
  the game in full screen when Questlog's window opens.

### Fixed
- Questlog's text, in its window and its overlays, has its proper weight and
  width, as on Windows: headings and numbers are bold instead of everything
  being thin and narrow.

## [0.11.0] — 2026-12-22

### Added
- When the game is already running and Questlog's folder is somewhere the
  game's Steam container does not see (outside the home folder, `/mnt`,
  `/opt`, `/srv`, `/run/media` and the Steam libraries), A2Qlinux says so
  and what to do, instead of starting a Questlog that cannot work.
  `a2qlinux-setup` and `a2qlinux --diagnose` note such a folder too.
- The guides say that only AION 2 from Steam is supported; other launchers
  (PURPLE, Lutris, Heroic) are not yet.

### Fixed
- AION 2 starts again from Steam while Questlog runs when the game is
  installed in a Steam library outside the home folder and outside `/mnt`,
  `/opt`, `/srv` and `/run/media` (for example `/game-secondary/SteamLibrary`).
  With 0.10.0 Questlog opened but the game never appeared.
- Questlog's own tray icon no longer flashes at every start: it stays
  hidden from the start, and only A2Qlinux's red Q shows. With GE-Proton on
  KDE it was not hidden at all, so both icons showed; there KDE may still
  list it among its hidden tray icons.

## [0.10.0] — 2026-12-17

### Changed
- A2Qlinux no longer needs protontricks. Questlog now starts on the game's
  own Proton the way Steam starts its own helpers beside a game, so a change
  in Steam's files, like the one of 17 December 2026, no longer stops it.
  protontricks can stay installed or be removed. The status window's line
  "Proton for Questlog" now also names the Steam Linux Runtime Questlog
  runs in.
- `questlog.log` no longer fills with Wine's routine "fixme" messages
  (thousands per session); Wine's error messages stay in it for problem
  reports.

## [0.9.0] — 2026-12-17

### Fixed
- Questlog starts again after Steam's update of 17 December 2026. Steam
  changed where it keeps the information protontricks used to find the
  game's Proton, and protontricks stopped right away, so Questlog closed
  half a second after every start. A2Qlinux now tells protontricks itself
  which Proton runs AION 2: the one Steam is starting the game with, or the
  one that ran it last. Questlog runs on the same Proton as the game,
  whichever one that is. The status window shows which, in a line starting
  with "Proton for Questlog".
- `a2qlinux --diagnose` and `a2qlinux-setup` no longer call a working
  Steam launch option a problem when it is written with `~`, as in
  `~/.local/bin/a2qlinux-steam %command%`. Steam understands `~` there, so
  the game and Questlog always started fine; only the check got it wrong
  and asked for a change.

### Changed
- Black Market Cards and moving overlays with Alt+E now work over the game
  without any extra step, since Questlog 0.1.59. So `a2qlinux-setup` no
  longer offers the KDE overlays on KDE Plasma. Where they were set up
  earlier, it says they can go; `a2qlinux-setup --no-kde-overlays` removes them.
  `a2qlinux-setup --kde-overlays` still sets them up, in case a later
  Questlog needs them again.

## [0.8.1] — 2026-11-28

### Fixed
- Questlog 0.1.58 is installed again. A2Qlinux had refused it ("it uses
  Electron 44.11.3, not yet checked") because Questlog moved to a newer
  version of the framework it is built on; the parts A2Qlinux relies on
  (hiding Questlog's own tray icon, quitting it) work with it as before.
  Players get it at the next update check after updating A2Qlinux.

## [0.8.0] — 2026-11-18

### Added
- A newer Questlog that A2Qlinux cannot install yet no longer goes
  unnoticed once its notification has gone: the tray icon's menu shows a
  line such as "Questlog 0.1.56 not installed: does not fit yet" for as
  long as that holds (hovering over it shows the reason), and
  `a2qlinux-setup` names the installed Questlog and what is known about a
  newer one. A version ready for the next start shows there too.
- When Questlog has just released a version A2Qlinux cannot work with yet,
  `a2qlinux-setup` on a new machine no longer stops with an error: it
  installs the newest earlier Questlog that works and says so; the newer
  version follows by itself once A2Qlinux works with it.

### Fixed
- Questlog 0.1.56 is installed again. A2Qlinux had refused it, as it had
  0.1.55 ("a second start no longer simply shows its window"), although
  Open Questlog works with it as before. Players on 0.1.54 get the newest
  version at the next update check after updating A2Qlinux, and a new
  installation with `a2qlinux-setup` works again.

## [0.7.3] — 2026-11-14

### Fixed
- Questlog's overlays (meter, timers, tracker, map) no longer stay drawn
  over another program, such as a browser, after switching to it from the
  game: they hide while it is in front and come back with the game. With
  two monitors they also hide while a program on the other monitor is in
  use.
- Questlog 0.1.54 is installed again. A2Qlinux had refused it ("its capture
  worker calls no libpcap functions any more; a second start no longer
  simply shows its window"), but nothing it relies on changed: Questlog
  only packs its code differently. Players on 0.1.53 get 0.1.54 at the next
  update check after updating A2Qlinux.
- New Questlog versions now also reach players who start Questlog with the
  game and close it with the game (`after_game = "close"`). The download
  used to wait until the game was closed, and by then A2Qlinux had closed
  too, so the update was almost never fetched. It now runs during play,
  slowed to about 1 MB per second, and installs at the next start as before.
  During play, "Questlog X is ready" shows only in the status window, not
  as a desktop notification.
- A Questlog version that an older A2Qlinux refused is checked again after
  A2Qlinux is updated, instead of staying refused until the next Questlog
  version.
- The GitHub issue that `a2qlinux --diagnose --report` opens shows the end
  of A2Qlinux's own log again under "launcher.log"; since 0.7.2 it showed
  part of the new process snapshot there instead. The report file itself
  was complete.

## [0.7.2] — 2026-11-13

### Changed
- `a2qlinux --diagnose --report` also records what each part of Questlog
  is doing at that moment. When a Questlog window turns black or is "not
  responding", a report made while it is on screen shows what it waits for.

## [0.7.1] — 2026-11-13

### Fixed
- Starting **A2Qlinux** again after its status window was closed no longer
  stops with "Questlog is already running and fed by another A2Qlinux".
  The Questlog left behind, which got no game traffic and had no tray icon
  to quit it from, is closed once it has saved, and started again; the
  game keeps running.
- Clicking the **A2Qlinux** menu entry while A2Qlinux runs from a
  terminal (`a2qlinux-run`) opens Questlog's window, as it does when
  A2Qlinux was started from the menu.
- The problem report names the exact Proton build the game last ran with
  (for example GE-Proton11-12), not only a version number several builds
  share.

### Changed
- `a2qlinux --diagnose` also names the graphics card and its driver, the
  screens and their scale, and Proton, Wine or graphics settings made
  outside the game's launch option. The problem report also carries
  Questlog's own output from its last two starts.
- Questlog's output from the start before the last one is kept, so
  starting A2Qlinux again after a problem no longer erases what shows it.

## [0.7.0] — 2026-11-13

### Changed
- After updating, run `a2qlinux-setup` once and answer yes to its
  question about Questlog's Open Folder buttons; without that step they
  keep showing Wine's error (see Fixed below).
- `a2qlinux --diagnose` (and so the problem report) also names the
  distribution, the kernel, the desktop with its version, Wayland or X11,
  and the Proton the game last ran with, so a report shows on which
  system a problem happened.

### Fixed
- Questlog's **Open Folder** buttons (for example the recordings in the
  Combat Meter) open the folder in the desktop's file manager instead of
  showing "There is no Windows program configured to open this type of
  file". `a2qlinux-setup` explains the fix and asks first; it adds one
  entry to the game's Proton environment, and
  `a2qlinux-setup --no-open-folders` takes it back out.

## [0.6.0] — 2026-11-12

### Changed
- The menu entry, the desktop shortcut and the tray icon are called
  **A2Qlinux** instead of "Questlog (AION 2)", and their icon is Questlog's
  Q in red, so they are told apart from Questlog's own icon. Searching the
  menu for "Questlog" still finds the entry. Existing entries are renamed
  on the next start, keeping any options added to them by hand.

### Fixed
- A Questlog that gets stuck while starting (its window stays empty and it
  counts no fights, because of a rare fault in Wine) is noticed, usually
  within a few seconds, ended and started again, without touching the game.
  Only if the second start gets stuck too does A2Qlinux stop and say so.

## [0.5.0] — 2026-11-10

### Added
- `a2qlinux --diagnose` checks what A2Qlinux needs and how AION 2 is
  started from Steam, without changing anything, and prints one line per
  check: `ok`, `note`, or `PROBLEM` with what to do. It notices, for
  example, a missing Steam launch option, one that keeps the game from
  starting, and a Questlog that was started outside A2Qlinux, which the
  game would wait for.
- `a2qlinux --diagnose --report` also writes a report file with that
  diagnosis and A2Qlinux's recent messages, with the home folder, user
  name, computer name, Steam account number and network addresses
  replaced, shows it, and on request opens a filled-in GitHub issue in
  the browser. Nothing is sent until the issue is submitted.
- Which A2Qlinux runs is shown as the first, greyed-out line of the tray
  icon's menu, when hovering over the icon, as the first line of the
  status window, and by `a2qlinux --version`.
- Everything the status window shows is also kept, with the time, in
  `launcher.log` in the `proton-stream` folder inside Questlog's folder,
  so it is still there after the window has closed. At most 2 MB are
  kept.

### Changed
- At its end, `a2qlinux-setup` says whether AION 2's Steam launch option
  is set, and prints the line to paste only when it is not. A launch
  option that keeps the game from starting (without `%command%`, or
  pointing at a file that is gone) is listed as a problem.
- The terminal no longer shows the lines `Capturing on '…'` and
  `File: -`, which looked like a file being sent somewhere. Messages
  from the capture program now appear in the status window marked
  `dumpcap on <connection>:`.

## [0.4.0] — 2026-11-09

### Added
- After updating on KDE Plasma 6, run `a2qlinux-setup` once more to make
  two Questlog features work that stayed hidden behind the full-screen game
  on Linux:
  - the **Black Market Cards** overlay, which writes Questlog's notes onto
    the cards of the in-game Black Market shop (your pet's level and souls,
    what an item unlocks or completes, the deals worth taking, how rare an
    item is);
  - moving and resizing overlays with **Alt+E**, which until now showed only
    a brief flash over the game.
  The setup explains the change and asks (Enter means yes); these then show
  while the game is in front and hide when another program is.
  `a2qlinux-setup --no-kde-overlays` takes it back out.
  **Tested and working on KDE Plasma 6.8.2 (Wayland).** Other Plasma 6
  versions may behave differently; on other desktops nothing is changed and
  these two features are not guaranteed to work. If they do not work,
  nothing else is affected.

### Fixed
- **Quit Questlog** in the tray while AION 2 was running froze the game,
  which then had to be ended. The game now keeps running, and Questlog can
  be started again from the menu during play; its meter and Tracker Map
  show the game again after the next zone change.

## [0.3.0] — 2026-11-08

### Added
- Playing through a VPN needs no setting. A2Qlinux listens on all network
  connections at once (cable, Wi-Fi, VPN), and Questlog reads the game on
  whichever one it uses. A VPN changing servers during play is picked up
  within seconds, without a restart.
- When the VPN is switched off during play, the status window and a
  notification say that the game's connection has lost its network and the
  game has to reconnect.
- A warning in the status window and a notification when the game runs
  through a connection that `interface` in the settings file leaves out.
- `interface` can name several connections, as a list:
  `interface = ["eth0", "wg0"]`.

### Changed
- A2Qlinux no longer refuses to start when the computer has more than one
  network connection, for example with a VPN on.
- The status window no longer prints a line every time Questlog reconnects
  to the game traffic, which it does on every zone change. It names the
  connection Questlog follows, once, and again only when that changes;
  problems are still reported as before.

## [0.2.1] — 2026-11-05

### Fixed
- `a2qlinux-setup --questlog-dir <folder>` now always takes effect: the
  folder is written into the settings file even when that file already
  exists, and the other settings in it stay as they were.

### Changed
- Installing from the source code is one command, `install-from-source.sh`,
  which builds, installs and sets up. The build looks for Wine's files where
  the distributions in the install guide keep them, and names missing build
  tools with the command that installs them.

## [0.2.0] — 2026-11-05

### Changed
- A2Qlinux is now installed and updated from PyPI: `pipx install a2qlinux`,
  then `pipx upgrade a2qlinux` for new versions. After updating from 0.1.0,
  which was installed from a downloaded file, switch over once: quit
  Questlog, then run `pipx uninstall a2qlinux && pipx install a2qlinux`. The
  menu entry, the Steam launch option and the settings stay as they are.
- Play in Steam (with the launch option) starts Questlog first and the game
  a few seconds later, once Questlog runs, instead of the other way round.
  That is what lets the game end without disturbing Questlog.
- Quit Questlog ends it at once when no game data is waiting to be saved
  (without the game, or a while after closing it); while playing, it still
  waits until the last data is saved, at most about 10 seconds.
- The status window opens in the terminal the desktop has (GNOME Terminal,
  Ptyxis, the Xfce or MATE terminal, Debian's default terminal or xterm),
  not only in Konsole. Without any, a notification says which to install.

### Added
- `a2qlinux-setup` installs Questlog when it is not there yet: it downloads
  the newest version from Questlog's authors, checks it and puts it in
  place. Installing Questlog by hand is no longer needed.
- `a2qlinux-setup` checks everything A2Qlinux needs, including that
  capturing the game's traffic is allowed and that the tray icon can run on
  the desktop, and for anything missing prints the exact command for the
  distribution in use.
- A settings file, `~/.config/a2qlinux/config.toml`, created by
  `a2qlinux-setup`: Questlog's folder, what happens after the game (Questlog
  stays or closes, and after how long it closes), and automatic updates.
  Mistakes in it are reported with their line, and the default is used
  meanwhile.
- The install guide covers Debian, Ubuntu, Fedora and openSUSE besides
  Arch, in numbered steps with one package command per distribution, and
  says what A2Qlinux needs from the desktop and from Steam.

### Fixed
- Steam no longer shows AION 2 as running after the game is closed while
  Questlog stays open: a moment after the game ends, Steam shows Play again,
  and Questlog keeps running untouched. Only when the game was started
  before Questlog does Questlog restart, about 10 seconds after the game, as
  it was (window open or only in the tray).
- AION 2's Proton environment is found wherever Steam is installed, not
  only in its default folder. A Steam from Flatpak, which A2Qlinux cannot
  work with, is named as the reason.

## [0.1.0] — 2026-10-18

First release.

### Added
- Questlog Desktop runs next to AION 2 on Linux, inside the game's Proton
  environment, with live game traffic: the damage meter, boss HP and alerts
  work as on Windows.
- Questlog can be started before, after or together with the game; with the
  Steam launch option it starts with the game, and pressing Play while
  Questlog is open lets the game join it.
- Clicks in the game stay in the game while Questlog's window is open behind
  it.
- A tray icon with Open and Quit that works every time, in place of
  Questlog's own, whose menu opens only once under Proton.
- Quitting Questlog waits until it has saved its data, without touching the
  game; opening it again within those seconds keeps it running.
- Questlog is kept up to date: new versions are downloaded in the background
  (never while the game runs), checked, installed at the next start, and
  rolled back if they do not start.
- Installation with pipx; `a2qlinux-setup` creates the "Questlog (AION 2)"
  menu entry, which keeps itself pointing at the installed program.
