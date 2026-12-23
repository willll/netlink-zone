# NetLink Zone

A community stand-in for the online lobby of the Sega Saturn NetLink games (Daytona USA CCE NetLink Edition,
Sega Rally, Saturn Bomberman). The original service at `www.sega.com/netlink/lobby/...` shut down long ago.

One Python file, standard library only. It runs two servers:

- **Lobby pages** (HTTP): `/netlink/lobby/<game>/index.html`, the page the game's NetLink Zone menu opens, and
  `/netlink/lobby/<game>/test.html`, which offers every candidate chat link format.
- **Chat** (IRC): the browser on the game disc is an IRC client. It sends `PASS`, `NICK`, `USER`, waits for
  the user `MODE` line, lists rooms with `LIST`, then `JOIN`, `NAMES` and `PRIVMSG`. Its chat page has **Dial**
  and **Wait** links that start the game's direct modem call.

The race itself is still modem to modem: with the
[ESP-SaturnModem-bridge](https://github.com/willll/ESP-SaturnModem-bridge), one player dials the other's bridge or a match server
code. Wait needs a ring signal that a bridge can't make: the waiting player dials `0` instead.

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
"dns_override": ["www.sega.com=<server IPv4>"]
```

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
