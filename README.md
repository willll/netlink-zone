# NetLink Zone

A community stand-in for the online lobby of the Sega Saturn NetLink games (Daytona USA CCE NetLink Edition,
Sega Rally, Saturn Bomberman). The original service at `www.sega.com/netlink/lobby/...` shut down long ago.

Python, standard library only. `netlink_zone.py` runs two servers:

- **Lobby pages** (HTTP): `/netlink/lobby/<game>/index.html`, the page the game's NetLink Zone menu opens, and
  `/netlink/lobby/<game>/test.html`, which offers every candidate chat link format.
- **Chat** (IRC): the browser on the game disc is an IRC client. It sends `PASS`, `NICK`, `USER`, waits for
  the user `MODE` line, lists rooms with `LIST`, then `JOIN`, `NAMES` and `PRIVMSG`. Its chat page has **Dial**
  and **Wait** links that start the game's direct modem call.

## Races

The race itself is modem to modem, tunneled over the internet by the
[ESP-SaturnModem-bridge](https://github.com/willll/ESP-SaturnModem-bridge) for a real Saturn, or by
`emulator_modem.py` for an emulator. The lobby page sets it up, so nobody types an address:

1. On an emulator, pick **Open a race**, then **Wait for your opponent**: the game waits for a call. The race
   shows in the lobby for 2 minutes.
2. The opponent picks **Race <name>** on the lobby page, then **Start the race**, and on the game's **Dial An
   Opponent** screen: on a Saturn, type `1` (the game remembers it) and press **Dial**; on an emulator, press
   **Dial**. The browser can't hand the game a number, and the bridge only hears a call once a digit is dialed.
3. The caller's modem side asks `GET /netlink/dial` what that call is, and gets `#a*b*c*d#`: the waiting
   player's address. There, `emulator_modem.py` takes the call and rings the emulator, whose game answers.

Only an emulator can open a race: the game's Wait mode answers when the modem rings, and a bridge can't ring a
Saturn. A Saturn joins races. The zone knows each player by the address its requests come from.

The waiting player's side must be reachable on TCP 65432 and UDP 20001: `emulator_ppp.sh` opens them on its
PC, and a router in between needs a port forward. The bridge needs
`"netlink_zone": "http://<server IPv4>:<HTTP port>"` in its `data/config.json`.

The browser's own chat page also has **Dial** and **Wait** links, but they start the game with no opponent.

## Emulators

`emulator_ppp.sh` is the dial-up for an emulated Saturn (Kronos: cartridge Netlink, modem `127.0.0.1`, port
`2323`): each call is a race, through `emulator_modem.py`, or an internet call served by pppd, with
`www.sega.com` pointing at this lobby. The helper rings the emulator on the next port, `2324`, where Kronos
answers when `2323` is taken.

```sh
sudo sh emulator_ppp.sh      # before the emulator; Ctrl-C undoes its firewall rules
```

It needs pppd, dnsmasq and iptables, and opens TCP 65432 and UDP 20001-20002 while it runs.

## Run

```sh
python3 netlink_zone.py --ip <public IPv4 of this machine>
```

- HTTP uses port 80: run as root, or `sudo setcap cap_net_bind_service=+ep $(readlink -f $(which python3))`,
  or `--http-port 8080` behind a port forward. IRC uses 6667. Open both in the firewall.
- `--ip` goes into the chat links, so it must be an address the Saturns can reach. The browser formats the
  chat server as `a.b.c.d:port`, so use an IPv4 address, not a name.
- Options: `--rooms` (always listed, default `#daytona,#segarally,#bomberman`), `--max-clients` (200),
  `--max-per-ip` (4), `--verbose` (also logs chat and every line sent).
- The log never contains `PASS`: the browser sends the player's stored login password there.

## Point a Saturn at it

On the bridge, in `data/config.json`:

```json
"dns_override": ["www.sega.com=<server IPv4>"],
"netlink_zone": "http://<server IPv4>"
```

With the lobby on another port, redirect instead:
`"dns_override": ["http://www.sega.com=http://<server IPv4>:8080"]`.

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
