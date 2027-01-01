# NetLink Zone

A community stand-in for the online lobby of the Sega Saturn NetLink games, and a way to play the Japanese SegaNet games and Doom
over the modem: see the [supported games](#supported-games). The original service at `www.sega.com/netlink/lobby/...` shut down long ago.

```sh
python3 netlink_zone.py --ip <IPv4 address of this machine, as the Saturns reach it>
```

| Guide | For |
|---|---|
| [Deploying](docs/deploy.md) | a server of your own: ports, service, bridges, control page |
| [Patching discs](patch/README.md) | the Japanese SegaNet games, a page for each, and the program sent to a waiting Saturn |
| [Patching Doom](docs/doom.md) | Doom over the modem, for 2 to 8 players |
| [Debugging](docs/debug.md) | calls that don't meet, freezes, the log |
| [Architecture](docs/architecture.md) | changing the code; `make docs` makes its documentation |

## Supported games

16 discs. Four games are in both lists: their US and Japanese discs don't play with each other.

**US NetLink discs**: the original disc, no patch, 2 consoles. Players meet in the [lobby](#games) that the game's own browser opens.

| Game | Tried |
|---|---|
| Daytona USA CCE NetLink Edition | **raced on two real Saturns** |
| Duke Nukem 3D | **played on two real Saturns** |
| Saturn Bomberman | **played on two real Saturns** |
| Sega Rally Championship Plus | two real Saturns connected; a whole race is not confirmed |
| Virtual On | not tried |

**Japanese SegaNet discs**: a patched copy, 2 consoles. No lobby: [Challenge](#japanese-seganet-games) finds the other player. Each
game's page tells how to patch it.

| Game | Number | Tried |
|---|---|---|
| [Virtua Fighter Remix](docs/seganet/virtua-fighter-remix.md) | 81 | connected in two emulators; no match played to its end |
| [Puzzle Bobble 3](docs/seganet/puzzle-bobble-3.md) | 82 | **played on two real Saturns**, Japanese and US modem |
| [Daytona USA Circuit Edition](docs/seganet/daytona-usa-circuit-edition.md) | 83 | connected in two emulators; no match played to its end |
| [DecAthlete](docs/seganet/decathlete.md) | 84 | connected in two emulators; no match played to its end |
| [Virtual On](docs/seganet/virtual-on.md) | 85 | connected in two emulators; no match played to its end |
| [Puyo Puyo Sun](docs/seganet/puyo-puyo-sun.md) | 86 | connected in two emulators; no match played to its end |
| [Saturn Bomberman](docs/seganet/saturn-bomberman.md) | 87 | connected in two emulators; no match played to its end |
| [Sega Rally Championship Plus](docs/seganet/sega-rally-championship-plus.md) | 88 | connected in two emulators; no match played to its end |
| [Sega Worldwide Soccer '98](docs/seganet/sega-worldwide-soccer-98.md) | 89 | two emulators, up to the kick-off |
| [Shadows of the Tusk](docs/seganet/shadows-of-the-tusk.md) | 90 | two emulators, up to the players' names |

**Japanese Doom disc**: a patched copy, 2 to 8 consoles, with a [lobby](#doom-2-to-8-players) on the Saturn's screen.

| Game | Number | Tried |
|---|---|---|
| [Doom](docs/doom.md) | 91 | **played on two real Saturns**, Japanese and US modem, with an emulated third; 4 to 8 players in emulators only |

Not supported: Japanese SegaNet discs without the patch, and Sega Touring Car, which has no XBAND files to patch.

## The server

Python, standard library only. `netlink_zone.py` runs three servers:

- **Lobby pages** (HTTP): `/netlink/lobby/<game>/index.html`, the page the game's NetLink Zone menu opens, and
  `/netlink/lobby/<game>/test.html`, which offers every candidate chat link format. The path names the game;
  any other page gets the list of lobbies.
- **Chat** (IRC): the browser on the game disc is an IRC client. It sends `PASS`, `NICK`, `USER`, waits for
  the user `MODE` line, lists rooms with `LIST`, then `JOIN`, `NAMES` and `PRIVMSG`. Its chat page has **Dial**
  and **Wait** links that start the game's direct modem call.
- **Game relay** (UDP 20000): carries the games between the players, who never reach each other directly.

## Games

The game itself is a modem call, carried over the internet by the
[ESP-SaturnModem-bridge](https://github.com/willll/ESP-SaturnModem-bridge) for a real Saturn, or by
`emulator_modem.py` for an emulator, and relayed by the zone:

One player is the **caller** (the chat page's **Dial**), the other **waits** (**Wait**): the game needs one of each.
On a real Saturn, the chat's Wait answers only a phone line that rings, which the bridge can't do: in Daytona, it waits
with the lobby page's own link instead, see [below](#waiting-on-a-real-saturn-daytona). The steps for a waiting emulator:

1. Both players enter the chat from the same game's lobby.
2. One presses **Wait** there. Then the other presses **Dial** and dials whatever short number is in the box, except
   `0` (a Saturn needs one digit; the game remembers it).
3. The caller's modem side asks `GET /netlink/dial?number=...`. The zone opens a game with a 4-digit ID, which the room
   hears of, and answers `relay 20000 <token>`. Any other call gets 404: an internet call.
4. The caller sends `HELLO <token>` to UDP 20000 every second. The zone rings the others from that chat room (up to 4,
   for 10 minutes after they left it) on TCP 65432, as a NetLink Revival caller would. With the first to answer, it
   sends the caller `MATCH` and from then on forwards each datagram to the other player.

The zone must reach the waiting emulator: on the zone's own machine or network, or with TCP 65432 and UDP 20001
forwarded to it. It carries one such game at a time, on UDP 20002.

A game can also be opened on the lobby page (**Open a game**): its caller then presses **Dial** there. The
zone remembers which game's page each player opened, so any short number means that game; its ID always works. Two calls
to one ID are connected to each other too, for programs that need no waiting side. Until someone dials it, a game makes
room for a newer one once its player has 4 open.

The bridge needs the zone's address, [see](docs/deploy.md#point-the-bridges-at-it).

The pages look like the original Zone's: the US game discs hold its logo and menu bars, and the browser takes them from
the player's own disc (`file://zone.gif`). None of Sega's pictures are here. A PC can't read them from a disc: to see them
there too, copy `ZONE.GIF`, `GAMESMAL.GIF`, `HOME_B.GIF`, `TIP_B.GIF` and `CHAT_B.GIF` from a disc of yours to a folder
`pictures` next to `netlink_zone.py` and restart the server. Without them, PCs get the pages without pictures.

### Waiting on a real Saturn (Daytona)

Two real Saturns raced each other this way, and a Saturn that waited raced an emulator that dialed. It needs the US disc
of Daytona USA CCE NetLink Edition and a bridge with firmware that knows this call.

1. The player who waits picks **Wait, on a real Saturn** on the Daytona lobby page (not in the chat). It takes about a
   minute until the bridge is on the line: its yellow LED goes off, then on again.
2. The other player picks **Dial, on a real Saturn** on the same page, types any digit except `0` and presses **Dial**.
   Dial in the chat works too, but without the error correction below. Either may come first: a caller waits up to 2
   minutes, a player who waits up to 10.

This Dial calls the first player who waits. To choose one, pick their name in the lobby's list, then **Dial, on a real
Saturn** on their game's page.

The lobby lists each open game with its player's name, and whether they wait on the line now and for how long. Players
choose their name on a page of its own (1 to 16 letters, digits, `-` or `_`; two players can't have the same one); until then
it is the one in their Saturn's memory: its login, if their [bridge](https://github.com/willll/ESP-SaturnModem-bridge) tells the
zone (firmware from January 2027), or else the one it gave the chat. The lobby loads itself again every 30 seconds. **Quick Link** joins the
first open game, or opens one. On a PC or phone, what only works on a Saturn is grey.
The zone knows a player by their internet address: it keeps the name for a day after their last page, until it restarts,
and two Saturns behind one public address share it. Whoever picks a game's Dial or Wait link has it for 2 minutes; the
others are told that it is taken.

After a race, keep the same roles and use **Wait** and **Dial** in the game's own menu: for an hour from the race's
start, the zone connects the same two players again. Loading a lobby page ends that, for both.

How it works: the link sends a 1368-byte program ([`patch/saturn_wait`](patch/README.md)), which the game's browser runs. It starts Wait from
the player's own disc and, in memory only, adds `DT0` to the game's modem setup text. So the game calls `0`, its own
bridge, before it waits. The bridge asks the zone about that call, gets `relay 20000 <token> ring`, and stays on the
line. When the opponent is there it sends the Saturn the word `RING`, the game answers `ata`, the bridge sends
`CONNECT`, and the game goes on as player 2.

- Both links also turn on the modem's error correction (`&Q5`, `\N3`), which the game turns off: a damaged byte on the
  phone line between a Saturn and its bridge makes both games stop for up to 1.4 seconds to synchronize again.
- After a race the game restarts the disc, which would undo the change. Part of the program stays in memory, takes that
  restart's place and loads the menu itself, so the change is there again. Tried in an emulator, not on a console yet.
- After the Wait link, the Dial of the game's own menu calls `0` too, and after the Dial link its Wait waits for a line
  that rings. To change roles, use Back To Web in that menu, then the other link.
- The zone knows the player by address: two Saturns behind one public address can't use it on a zone on the internet.

### Waiting on a real Saturn (the other games)

Every game's lobby has the same **Wait** and **Dial, on a real Saturn** links, with the same program. In Duke Nukem 3D
and in Saturn Bomberman, two real Saturns with US discs played two matches in a row on one call. Dialing again from the
game's own menu, once the call has ended, is not tried yet; if it fails, use the links again.

In Sega Rally, two real Saturns connected and kept exchanging data without a freeze until they were switched off after 3
minutes; a whole race is not confirmed yet. Virtual On: not tried yet. If the console stays black or freezes after the
link, switch it off and on: the program is only in memory.

A disc patched to add `DT0` to the game's modem setup text, as the DreamPi community does, can wait without the link:
open a game on the lobby page or enter the chat, then pick Wait in the chat. The zone takes the call to `0` as that
player waiting. Checked only by the automated tests.

`daytona`, `rally`, `duke` and `bomber` are the lobby names the discs use; `virtualon` is a guess, so its disc may open
a lobby by another name (the log shows it).

### Japanese SegaNet games

An original Japanese disc first calls Sega's matching server, which is gone, and the zone doesn't replace it. Discs patched
by the DreamPi community dial a code instead, and the zone understands it: no lobby, no browser. The player who waits
enters `sp` as the code name, the other `mp#nxx#`, with the game's number from the code name screen; both pick challenge.
The zone joins a call to `#0xx#` with one to `#nxx#` for the same game `xx`, whoever comes first. A game waits 2 minutes at
most. Players of the DreamPi matching service are not on the zone, nor the other way round. US discs patched the same way
work too. Checked only by the automated tests: no such disc has been tried.

A disc can also be [patched to take any player name](patch/README.md), on the Japanese and the US modem alike. Then every player does the
same: choose a name, pick challenge. The disc calls `000xx`, and stays on the line until the zone has an opponent for the
same game `xx`; the zone tells one bridge to ring (`RING`) and the other to make its player the caller (`DIAL`), so the
players need not agree on anything. Any number can wait at once, and are paired in the order they came. The bridge must
know `DIAL` (ESP-SaturnModem-bridge of the same date or later). In Puzzle Bobble 3, two real Saturns, one with a Japanese
modem and one with a US modem, played this way without losing data, and were paired again when they dialed a second time.
The other nine games were tried between two emulators only.

These players have a lobby of their own, at `/netlink/players`, for a phone or PC: who is there, who waits, for which game,
and who plays. Open it with the Lobby link on your bridge's own page to pick an opponent: you then meet only that player.
Pick each other to be sure. If only one of you picks, the other goes to whoever comes first, except that a caller who
picked them, on the line for the same game, has priority for up to 60 seconds. A pick stays until you change it, or until that
player has been gone for an hour. Anyone who can open the page sees the names, but no addresses. The link holds a key that
stands for your bridge until it restarts: don't share it. Checked with the automated tests and two emulators, not on real
Saturns yet.

Not built yet: original discs, without a patch. US discs already work that way, as the lobby page sends the console a
program, but a SegaNet game has no browser to open a page. The bridge does answer its first call, so the zone could act as
Sega's matching server and tell one console to wait and the other to call, or send a patch during that call if the game
accepts one. How these games talk to that server is not known here. To start, it takes a disc image of one game to study,
and a recording of what the original disc dials and sends first.

### Doom, 2 to 8 players

A Japanese Doom disc with the [modem patch](docs/doom.md) dials `00091`. The zone is then not a relay between two players but shows a
lobby on the Saturn's screen: who is connected, and the open games. One player creates a game (number of players, mode,
level, difficulty), others join it, and when its creator presses START it starts for all who are in. The zone is also the
server of that game. If one hangs up, it ends for all. After a game, all are back in the lobby on the same call. Doom
calls are in the log (`DOOM ...`), not on the control page; the zone's first web page shows who is in the lobby. Two real
Saturns, with a Japanese and a US modem, played with an emulated one; more than 3 players were tried in emulators only. Discs from before the lobby have to be built again.

### Two callers (Daytona): experimental

If both players dial, each game expects the other to answer, so the zone plays the waiting side for both until the race
program starts, then only forwards. They connect, but both are player 1: two real Saturns could not see each other's
cars. Two callers in other games get a plain relay.

## Emulators

`emulator_ppp.sh` is the dial-up for an emulated Saturn (Kronos: cartridge Netlink, modem `127.0.0.1`, port
`2323`): `emulator_modem.py` takes each call. Kronos sends the number it dials first (`DIAL <number>`); a game ID
becomes a game through the zone's relay, and other numbers an internet call served by pppd, with
`www.sega.com` pointing at this lobby. The bridge's direct game codes (`0`, `#a*b*c*d#`) work too.

```sh
sudo sh emulator_ppp.sh      # before the emulator; Ctrl-C undoes its firewall rules
```

It needs pppd, dnsmasq and iptables, and opens TCP 65432 and UDP 20001-20002 (direct game codes) while it runs.
`--trace FILE` after the script's name records every byte of each game, with timestamps.

## Not known yet

How the original lobby page started the chat: the browser takes `pwchat://` links, and builds its own room
list page with `pwchat://<room>`, but the link on Sega's page is lost. The lobby page uses the first format
from `chat_links()`; `test.html` lists all of them. Open it from the Saturn, try each, and check the log for
`IRC ... connected`. Then put the working one first in `chat_links()`.

## Test

```sh
make -j3 test
```
