# NetLink Zone

A community stand-in for the online lobby of the Sega Saturn NetLink games (Daytona USA CCE NetLink Edition,
Sega Rally Championship Plus, Saturn Bomberman, Duke Nukem 3D, Virtual On). The original service at `www.sega.com/netlink/lobby/...` shut down long ago.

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

The bridge needs `"netlink_zone": "http://<server IPv4>:<HTTP port>"` in its `data/config.json`.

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
type their name once at the top of the lobby (1 to 16 letters, digits, `-` or `_`; two players can't have the same one).
The zone knows a player by their internet address: it keeps the name for a day after their last page, until it restarts,
and two Saturns behind one public address share it. Whoever picks a game's Dial or Wait link has it for 2 minutes; the
others are told that it is taken.

After a race, keep the same roles and use **Wait** and **Dial** in the game's own menu: for an hour from the race's
start, the zone connects the same two players again. Loading a lobby page ends that, for both.

How it works: the link sends a 1368-byte program (`saturn_wait.c`), which the game's browser runs. It starts Wait from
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

A disc can also be patched to take any player name, on the Japanese and the US modem alike. Then every player does the
same: choose a name, pick challenge. The disc calls `000xx`, and stays on the line until the zone has an opponent for the
same game `xx`; the zone tells one bridge to ring (`RING`) and the other to make its player the caller (`DIAL`), so the
players need not agree on anything. Any number can wait at once, and are paired in the order they came. The bridge must
know `DIAL` (ESP-SaturnModem-bridge of the same date or later). In Puzzle Bobble 3, two real Saturns, one with a Japanese
modem and one with a US modem, played this way without losing data, and were paired again when they dialed a second time.
Virtua Fighter Remix was played between two emulators only.

Not built yet: original discs, without a patch. US discs already work that way, as the lobby page sends the console a
program, but a SegaNet game has no browser to open a page. The bridge does answer its first call, so the zone could act as
Sega's matching server and tell one console to wait and the other to call, or send a patch during that call if the game
accepts one. How these games talk to that server is not known here. To start, it takes a disc image of one game to study,
and a recording of what the original disc dials and sends first.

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

## Run

```sh
python3 netlink_zone.py --ip <public IPv4 of this machine>
```

- HTTP uses port 80: run as root, or `sudo setcap cap_net_bind_service=+ep $(readlink -f $(which python3))`,
  or `--http-port 8080` behind a port forward. IRC uses 6667, the game relay UDP 20000 (`--relay-port`). Open
  all three in the firewall.
- `--ip` goes into the chat links, so it must be an address the Saturns can reach. The browser formats the
  chat server as `a.b.c.d:port`, so use an IPv4 address, not a name.
- Options: `--rooms` (always listed, default `#daytona,#rally,#bomber,#duke,#virtualon`), `--max-clients` (200),
  `--max-per-ip` (4), `--verbose` (also logs chat and every line sent).
- Fixed limits, at the top of `netlink_zone.py`: 200 open games (4 per address), 200 web connections (16 per
  address, closed after 30 s of silence), and per chat client 10 rooms and 2 commands a second after the first 20.
  A chat client more than 500 lines behind on reading is dropped.
- The log never contains `PASS`: the browser sends the player's stored login password there.

## Control page

`http://127.0.0.1:8090/`, on the machine running the zone, shows the games being played (addresses, bytes relayed),
open games and who dialed them, chat users, web connections, the settings and the last 200 log lines, every 2 seconds.
It can end a game, close an open one and disconnect a chat user (who can come back). Ending a game stops its relay: the
bridges hang up after 30 s of silence. Settings are changed with the options above and a restart.

- From another machine, the safe way is a tunnel: `ssh -L 8090:127.0.0.1:8090 <server>`, then the same address.
- Or let your network reach it, with a password (any user name):
  `NETLINK_ZONE_PASSWORD=... python3 netlink_zone.py --control-host 0.0.0.0 ...`. The password travels unencrypted, so
  don't open this port to the internet.
- `--control-port` changes the port; `0` turns the page off.

## Point a Saturn at it

On the bridge, in `data/config.json`:

```json
"netlink_zone": "http://<server IPv4>:<HTTP port>"
```

The bridge then sends `www.sega.com` to the zone and asks it about each number dialed.

Then in the game: NetLink, NetLink Zone.

## Not known yet

How the original lobby page started the chat: the browser takes `pwchat://` links, and builds its own room
list page with `pwchat://<room>`, but the link on Sega's page is lost. The lobby page uses the first format
from `chat_links()`; `test.html` lists all of them. Open it from the Saturn, try each, and check the log for
`IRC ... connected`. Then put the working one first in `chat_links()`.

## Test

```sh
python3 -m unittest -v
```
