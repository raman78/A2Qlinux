# Using Questlog with A2Qlinux

This guide covers starting Questlog, its tray icon and playing with it, once
it is installed ([INSTALL.md](INSTALL.md)). Updates are in
[UPDATING.md](UPDATING.md), problems in [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## Starting Questlog

There are two ways, and you can use both.

**From the menu or desktop icon.** By default, A2Qlinux opens a small terminal
window, A2Qlinux's status window, and then Questlog. This works with or
without the game: without it, you can look through saved fights, the
database and the map. When you start the game later, Questlog picks up the
traffic by itself. Your character appears in Questlog after you log in or
change zone.

**Together with the game, from Steam.** Once AION 2 has the Steam launch
option (set it up as in
[INSTALL.md](INSTALL.md#starting-questlog-with-the-game-from-steam-optional)),
Play starts Questlog first and the game a few seconds later,
once Questlog runs. If Questlog is already open when you press Play, the game
starts at once and joins it; nothing restarts. `a2qlinux-setup` tells you at
its end whether the launch option is set.

**Play without the launch option, with Questlog open.** Steam waits for
everything in the game's Windows environment to close before starting
the game. A2Qlinux closes Questlog so the game can start. The status
window says `Questlog closed for Steam to start AION 2. Waiting for the
game.` A few seconds after the game starts, Questlog opens again.

Questlog cannot simply run in a Windows environment of its own to avoid
this: it recognises the game by looking for it among the programs running
next to it, and under Proton it only sees the programs in its own
environment.

**To run without the terminal**, set `show_terminal = false` in
`~/.config/a2qlinux/config.toml`, quit Questlog from the red Q in the tray
and start A2Qlinux again. This also applies to the Steam launch option.
The red Q stays available. Read the status messages in
`~/Games/Questlog/proton-stream/launcher.log` or run `a2qlinux-run`
in an existing terminal. Set `show_terminal = true` to bring the window back.

**If the Questlog window freezes**, right-click the red Q and choose
**Restart Questlog**. A2Qlinux gives Questlog time to save, closes its
remaining processes and starts it again. Wait for the red Q to reappear.
A frozen window can take longer to close. One click is enough even if
Questlog crashes just as you choose **Restart Questlog** or A2Qlinux is
still closing its helpers. A2Qlinux waits for the old copy to exit and
any request to show a hidden window to finish before starting a new copy.
If Proton starts slowly, the launcher keeps waiting even when no Questlog
window is visible yet.
If the launcher has already exited, start A2Qlinux from the menu once.
During play you may need to change zone before Questlog recognises your
character again.

If you use the status window, keep it open. It carries the traffic
to Questlog, and it shows what A2Qlinux is doing. The line
`Game traffic is flowing to Questlog.` means everything is connected. The
window closes by itself when Questlog quits. If something fails, it stays
open with the message until you press Enter. Everything it shows is also
kept, with the time, in a file (`launcher.log`), so nothing is lost when it
closes; [TROUBLESHOOTING.md](TROUBLESHOOTING.md#reporting-a-problem) says
where it is and how to send it with a problem report.

If you close the status window yourself, A2Qlinux stops. Questlog may
stay open without the tray icon or any game traffic. Start A2Qlinux from
the menu again with the same Questlog folder. If it recognises the copy
left by the previous run, the status window says `Questlog is still
running from an A2Qlinux that has ended`. A2Qlinux waits about 10 seconds
for it to save, closes it and starts it again. The game keeps running.

Only one A2Qlinux can use the game's Proton environment at a time. If you
have Questlog in two folders, wait for the first copy to finish starting
and quit it before switching folders. A2Qlinux leaves any copy it cannot
recognise alone. This can happen after upgrading from an older A2Qlinux
or changing Questlog folders. See
[Closing a previous copy](TROUBLESHOOTING.md#closing-a-previous-copy).

**If Questlog gets stuck while starting.** Very rarely, Questlog's start
gets stuck inside Wine (the layer that runs Windows programs on Linux): its
tray icon appears, but its window stays empty or never comes, and it counts
no fights. A2Qlinux watches every start of Questlog for this. A healthy
Questlog starts its own helper programs within a second or two; when they
do not come, A2Qlinux ends Questlog and starts it again, usually a few
seconds after the start and at most half a minute after it. The status
window then says `Questlog hung at its start: … Ending it and starting it
again.` The game is not touched, and Questlog loses nothing, because it
has not read any game data yet. If the second start gets stuck too,
A2Qlinux stops instead of trying for ever: a notification says so, and
the status window stays open with the reason. Start "A2Qlinux" from the
menu again; if it keeps happening, send a problem report
([TROUBLESHOOTING.md](TROUBLESHOOTING.md#reporting-a-problem)).

**When the game ends**, Questlog stays with you: look through your fights,
use the database or the map. It also waits for the game: start it again and
the traffic flows to Questlog again, whichever way you start it.

Steam usually shows the game as closed a moment later. Proton's game
helper waits for every program in the game's Windows environment to
close, including Questlog. Steam counts the game as running until then.
A2Qlinux ends the helper once it confirms that the game has closed and
the helper belongs to that game in the same Proton environment.

If the game started first, Questlog needs to leave the game's Windows
session. About 10 seconds after the game ends, once Questlog has saved
the last fight, it briefly closes and reopens in a new session. A pending
request to show the window can add to the wait. Questlog keeps its
previous window state, even if you press **Play** with the Steam launch
option. A pending **Open Questlog** request or a **Restart Questlog**
request during the move brings it back once with its window open.
**Quit Questlog** cancels the return.

To close Questlog after the game, set `after_game = "close"` in the
settings file (next section). Choosing **Restart Questlog** during the
delay cancels the scheduled close. Other programs in the game's Proton
environment stay open.

Tip: to see A2Qlinux's messages in the terminal you are in, instead of a new
window, run `a2qlinux-run`.

## Settings

A2Qlinux reads its settings from `~/.config/a2qlinux/config.toml`, a text
file `a2qlinux-setup` creates with every setting at its default and a line
explaining each. Change a value, save, and start Questlog again; settings
are read when A2Qlinux starts.

| Setting | Default | What it does |
|---|---|---|
| `questlog_dir` | `"~/Games/Questlog"` | folder with Questlog; keep it inside your home folder, `/mnt`, `/opt`, `/srv`, `/run/media` or a Steam library, or Questlog cannot join a game that is already running ([INSTALL.md](INSTALL.md)) |
| `show_terminal` | `true` | open a terminal for launcher messages when starting from the menu or Steam |
| `borderless_window` | `false` | [remove the white frame](#white-window-frame) around Questlog's main window |
| `interface` | `""` | network interfaces to listen on: a name such as `"eth0"`, or a list such as `["eth0", "wg0"]`; empty: all of them, and Questlog follows the game on whichever it uses |
| `after_game` | `"keep"` | after the game: `"keep"` keeps Questlog open, `"close"` closes it |
| `after_game_delay` | `15` | with `"close"`: seconds after the game before Questlog closes; at least 10.5, so that Questlog has saved |
| `auto_update` | `true` | update Questlog automatically ([UPDATING.md](UPDATING.md)) |
| `update_check_hours` | `6` | hours between checks for a new Questlog |

A mistake in the file (an unknown name, a wrong value, a missing quote) does
not stop A2Qlinux: that setting keeps its default, and the status window and
a notification say which line is wrong.

The same can be set for a single start with an option, which wins over the
file: `--close-with-game`, `--no-auto-update`, `--interface <name>` (once
per interface). Put it
after `a2qlinux` in the menu entry's command, or between `a2qlinux-steam` and
`%command%` in Steam's launch option.

### White window frame

If you see thin white strips on the sides and bottom of Questlog, set
`borderless_window = true` in `~/.config/a2qlinux/config.toml`. Choose
**Quit Questlog** from the tray and start A2Qlinux again. The frame may
show briefly during startup. Questlog keeps its own top bar and buttons.
On X11 and XWayland the thin remaining margin follows the colours next
to it, including changes to Questlog's theme. If Wine cannot report the
margin or the X server lacks DAMAGE support, a dark strip may remain.
The setting leaves overlay windows alone.

Wine can report a fixed window size when the frame is gone. On Hyprland
0.57, add `no_max_size = true` to your existing rule for the main window,
or use this rule in your Hyprland Lua configuration if you have none.

```lua
hl.window_rule({
  name = "questlog-resize",
  match = { class = "^steam_proton$", title = "^Questlog$", xwayland = true },
  no_max_size = true,
})
```

Use your desktop's resize shortcut, such as **Super + right mouse drag**
on Omarchy. To restore the original frame, set `borderless_window = false`,
quit and start A2Qlinux again, and remove any rule you added for resizing.

## A VPN or several network connections

You do not need to set anything for a VPN, Wi-Fi next to a cable, or any
other mix of network connections.

**How it works.** Every network connection of your computer has its own
address. When a VPN is on, the game talks to its server from the VPN's
address, and the cable or Wi-Fi only carries an encrypted copy that
Questlog cannot read. So A2Qlinux does not try to guess the right
connection in advance. It listens on all of them at once, and Questlog
looks at the address the game is actually using and reads the connection
that has it, the same way it does on Windows.

Because of that:

- Switching the VPN on or off, or to another server, needs no restart of
  Questlog. A2Qlinux notices the change within a few seconds, and Questlog
  moves over once the game has reconnected through the new connection.
- Changing VPN servers keeps your VPN address, and the game reconnects in a
  moment. Switching the VPN **off** while playing is different: the address
  the game was talking from disappears, and the game freezes until it gives
  up and reconnects, which can take a while. That happens with or without
  A2Qlinux; the status window says "AION 2's connection … still uses …,
  which no network interface has any more". Switch the VPN off between
  play sessions instead.
- Right after the switch, Questlog may show "Npcap lists no adapter with
  this address" for a few seconds. It goes away on its own.
- Listening on a connection the game does not use costs nothing: nothing
  of the game passes there, so nothing is read.

It does not matter which VPN you use. Each VPN program names its
connection in its own way: `wg0` for WireGuard, `tun0` for many OpenVPN
setups, `proton0` for Proton VPN, `tailscale0` for Tailscale, and so on.
A2Qlinux does not look at the name; it listens on every connection that has
an address, whatever it is called.

**What you see.** The status window lists every connection it listens on,
then says which one Questlog follows once the game is connected. With a
VPN on it looks like this, for example (your names and addresses differ):

```
[a2qlinux] Capturing on eth0 (192.168.1.20), TCP port 13328.
[a2qlinux] Capturing on wg0 (10.2.0.2), TCP port 13328.
[a2qlinux] Questlog follows the game's connection on wg0 (10.2.0.2).
[a2qlinux] Game traffic is flowing to Questlog.
```

The first line, for the cable, is normal: A2Qlinux listens there too, in
case the VPN is switched off.

Lines that start with `dumpcap on <name>:` come from `dumpcap`, the
Wireshark program that does the listening. It writes them when it stops
listening on a connection (how many packets it saw, and whether it lost
any), and when something goes wrong, for example a missing capture
permission. Nothing is saved to a file and nothing is sent anywhere: the
packets go straight from `dumpcap` to A2Qlinux and on to Questlog on the
same computer.

**Leaving connections out.** Set `interface` in the settings file only if
you want A2Qlinux to stay off some connections. This command lists your
connections by name, with their addresses:

```
ip -brief address
```

Put the names you want in a list, for example
`interface = ["eth0", "wg0"]`, using the names the command shows on your
computer. If the game later runs through a
connection you left out, the status window and a notification say so.

## The tray icon

While Questlog runs, there is one Questlog icon in your system tray, with a
red Q. It is A2Qlinux's own icon; Questlog's original icon, with a white Q,
is hidden, because under Proton its menu opens only once and then stops
responding.

```
   right-click the icon
   ┌──────────────────────┐
   │  A2Qlinux x.y.z      │   (greyed out: which A2Qlinux runs)
   │  Questlog X …        │   (greyed out, only when there is news
   │                      │    about a newer Questlog)
   ├──────────────────────┤
   │  Open Questlog       │
   │  Restart Questlog    │
   ├──────────────────────┤
   │  Quit Questlog       │
   └──────────────────────┘
```

The first line only shows which A2Qlinux you have; it does nothing when
clicked. The same number appears when you hover over the icon, as the first
line of the status window, and from `a2qlinux --version` in a terminal.
Mention it when you report a problem.

A second greyed-out line appears when there is news about a newer Questlog:
"Questlog X installs at the next start", or "Questlog X not installed: does
not fit yet". Hover over it, or over the icon, for the whole message: why
the version does not fit, and what to do (usually nothing, or updating
A2Qlinux). The line stays until that news no longer holds. See
[When the newest Questlog does not fit yet](UPDATING.md#when-the-newest-questlog-does-not-fit-yet).

| You do | What happens |
|---|---|
| left-click the icon, or **Open Questlog** | raises an existing window or asks the running Questlog to show it |
| **Restart Questlog** | closes and reopens Questlog on the same connection to A2Qlinux, leaving the game running |
| close Questlog's window (X) | what Questlog's own setting for closing says: it hides to the background and keeps running, it quits, or (the default) it asks you which; the setting is in Questlog's settings, or is remembered when you tick "remember" in that question |
| **Quit Questlog** | the icon disappears. Questlog usually closes within a second or, during play, about 10 seconds later once it has saved. The status window then closes |
| start "A2Qlinux" again with the same Questlog folder | the running launcher opens Questlog's window |

**Why quitting can take 10 seconds.** Questlog writes what it learns from the
game to disk within 10 seconds. The command A2Qlinux uses to close it under
Proton skips its last save. So A2Qlinux waits until 10 seconds have passed
since the last game data reached Questlog. Without the game (or a while after
closing it) that is already the case and Questlog ends at once; while you
play, it is hidden first and ended when the 10 seconds are up. The game is
not touched.

**Changed your mind?** If you start "A2Qlinux" from the menu during
that wait, or press Play in Steam, the quit is called off: the icon
comes back and Questlog keeps running. If it had already ended, a fresh
Questlog starts.

## Using Questlog while you play

- Overlays (the meter, alerts, the tracker map) appear over the game and let
  clicks pass through to it, as on Windows. When you switch to another
  program, a browser or a terminal, they hide, and they come back when you
  return to the game.

  The idea: on Windows the overlays would slip behind that program. On a
  Linux desktop they cannot, because the desktop always draws them on top.
  So while a Linux program is in front, A2Qlinux tells Questlog that the
  game is minimized, and Questlog hides its overlays, as it does when you
  minimize the game on Windows. The game itself is not minimized and does
  not notice. Questlog's own window, and other Windows programs started in
  the game's environment, count as the game here: switching to them does
  not hide the overlays.

  With two monitors this means the overlays also hide while you use a
  program on the other monitor.
- With Questlog's full window open behind the game, clicks in the game stay
  in the game. To work in Questlog's window, switch to it with Alt+Tab, the
  taskbar or the tray icon.
- While the game is in front and its screen covers Questlog's window,
  Questlog stops drawing that window, and it turns black. You see this in
  the desktop's window overview and Alt+Tab previews. This is how Questlog
  itself works, not a fault, and the overlays keep working. As soon as
  you switch to the window or click into it, its contents come back. On
  another monitor the window stays readable during play.
- You can quit Questlog during play and start it again from the menu; the
  game keeps running. After such a restart the **Tracker Map** overlay stays
  empty, and the meter shows no fights, until you change zone or log in
  again. Questlog learns who and where your character is only from what the
  game sends at those moments, and it says so itself: "Detecting
  character…" with "Change zone or log in so the meter knows who you are."
  This is how Questlog works on Windows too.
- Questlog's alerts work in the overlay. Its desktop pop-up notifications do
  not work under Proton.
- **Black Market Cards**, and moving overlays with Alt+E, work over the
  game since Questlog 0.1.59; see the next section.
- Questlog's **Open Folder** buttons need a small fix too; see "Questlog's
  Open Folder buttons" below.

### Black Market Cards and moving overlays (Alt+E)

Black Market Cards is the Questlog overlay that writes its notes straight
onto the cards of the in-game Black Market shop: your pet's level and souls,
what an item unlocks or completes, the deals worth taking and how rare an
item is. It appears when you open a shop tab, while the game's mouse cursor
is visible. Once the cursor goes away, back in the game world, the notes
hide until you open a tab again.

**On Linux it works without extra steps since Questlog 0.1.59.** The cards
now come in a window of their own. Questlog's overlay editing mode (Alt+E),
and the small overlay-controls icon, are drawn in one transparent window
that covers the whole screen; with older Questlog versions, desktops kept
the full-screen game above that window, so the cards stayed hidden and
Alt+E showed only a brief flash. Since 0.1.59 that window stays above the
game too. When you switch to another program, the cards and the editing
window hide, and they come back when you return to the game.

| Questlog version | Black Market Cards | Alt+E (moving overlays) |
|---|---|---|
| 0.1.59 and later | shown over the shop while the game is in front | works over the game |
| older | hidden behind the game, except on KDE Plasma 6 with the KDE overlays (below) | a brief flash, except as for the cards |

Checked on KDE Plasma 6.8 (Wayland). On GNOME, Alt+E was reported to work;
the cards were not checked there.

To use the cards:

1. In Questlog's overlay list, turn on **Black Market Cards**. If you had
   saved your overlay list before this overlay existed, it is off: Questlog
   does not add new overlays to a list you saved.
2. In the overlay's options, set **UI scale size** to the size of the
   game's interface: 1 = 75 %, 2 = 80 %, 3 = 85 %, 4 = 90 %, 5 = 100 %.
   Questlog places the notes where the cards are at that size, so with the
   wrong value they land beside the cards.
3. Open a tab in the Black Market. The notes appear on the cards.

**The KDE overlays.** For older Questlog versions, A2Qlinux could add a KDE
window rule and a small KDE script (the "KDE overlays") that kept that
full-screen window above the game on KDE Plasma 6. They are no longer
needed, and `a2qlinux-setup` no longer offers them. If you set them up
earlier, `a2qlinux-setup` says they can go; remove them with:
```
a2qlinux-setup --no-kde-overlays
```
It takes out exactly what was added and leaves the rest of your KDE
settings as they were. Should a later Questlog version hide the cards
behind the game again, `a2qlinux-setup --kde-overlays` sets them up once
more.

### Questlog's Open Folder buttons

Some Questlog pages have an **Open Folder** button, for example the list of
recordings in the Combat Meter. Questlog asks Windows to open the folder in
its file browser. The Windows environment the game runs in (Wine, inside
the game's Proton environment) has no program registered for that, so
instead of a folder you get the message "There is no Windows program
configured to open this type of file".

A2Qlinux can add the missing piece: one entry in the game's Proton
environment that passes such folders on to your Linux desktop. The folder
then opens in your usual file manager (Dolphin, Files, …), as a normal
window of your desktop. It is offered during `a2qlinux-setup`, which
explains it and asks before changing anything.

To set it up:

1. Start the game from Steam once, if you never have: the game's Proton
   environment is made at its first start, and the entry goes in there.
2. In a terminal, run `a2qlinux-setup`.
3. When it explains the Open Folder fix and asks `Set this up now? [Y/n]`,
   press Enter. It answers `Open Folder: set: folders now open through
   winebrowser.exe …`.
4. In Questlog, click **Open Folder**. The folder opens in your file
   manager. Questlog does not need to be restarted.

If you said no earlier, this sets it up without asking:
```
a2qlinux-setup --open-folders
```

Running `a2qlinux-setup` again later does not ask again: it only says
`Open Folder: Questlog's folders open in the file manager.` The same
shows as `Open Folder: set up` in `a2qlinux --diagnose` (see "Reporting a
problem" in [TROUBLESHOOTING.md](TROUBLESHOOTING.md)). A change made in
the last half minute may not show there yet.

The entry holds for the whole Proton environment, not only for Questlog:
another Windows program in it that opens a folder the same way also gets
your file manager instead of the same error. If another program has
already registered one, A2Qlinux leaves it alone and says so
(`the prefix already has a command for opening folders`). To take the
entry out again, run `a2qlinux-setup --no-open-folders`; it removes only
the entry A2Qlinux added.
