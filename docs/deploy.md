# Deploying the zone

The zone needs Python 3.9 or later (tried with 3.14), nothing else, and an IPv4 address that the players' bridges can reach. It keeps
everything in memory: there is no database and no file to back up, and a restart forgets names and open games.

## Ports

| Port | For | Open it to |
|---|---|---|
| TCP 80 (`--http-port`) | lobby pages, and the bridges' question about each dialed number | everybody |
| TCP 6667 (`--irc-port`) | chat | everybody |
| UDP 20000 (`--relay-port`) | the games themselves | everybody |
| TCP 8090 (`--control-port`) | control page | nobody: this machine only |

## Try it by hand

```sh
git clone https://github.com/willll/netlink-zone.git
cd netlink-zone
python3 netlink_zone.py --ip 192.168.1.50 --http-port 8080
```

`--ip` goes into the chat links, so it must be the address the Saturns can reach: the public one on the internet, the LAN
one at home. The browser on the game discs needs an IPv4 address there, not a name. Port 80 needs root, or
`sudo setcap cap_net_bind_service=+ep $(readlink -f $(which python3))`, which lets every Python program use low ports; the
service below needs neither.

Take the whole folder, not only `netlink_zone.py`: it needs `zone/` and `patch/saturn_wait/saturn_wait.bin`.

## As a service (systemd)

```sh
sudo git clone https://github.com/willll/netlink-zone.git /opt/netlink-zone
sudo cp /opt/netlink-zone/deploy/netlink-zone.service /etc/systemd/system/
sudo systemctl edit --full netlink-zone     # put your address after --ip
sudo systemctl enable --now netlink-zone
journalctl -u netlink-zone -f               # its log
```

It runs as a user of its own that can write nowhere. For the firewall, with ufw:

```sh
sudo ufw allow 80/tcp && sudo ufw allow 6667/tcp && sudo ufw allow 20000/udp
```

At home behind a router, forward the same three ports to the machine.

## Check it

From another machine:

```sh
curl -s http://<address>/netlink/lobby/duke/index.html | head -3      # the lobby page
curl -s "http://<address>/netlink/dial?number=00081"; echo            # relay 20000 <token> ring
```

The second is what a bridge asks for a game. UDP is what is most often blocked, and only a call shows it: dial from two
Saturns or emulators, and look for `RELAY game ...` in the log ([debug.md](debug.md)).

## Point the bridges at it

On the **Bridge** tab of each bridge's page, or in its `data/config.json`; [bridge.md](bridge.md) has all the steps for the players:

```json
"netlink_zone": "http://<address>:<HTTP port>"
```

The bridge then sends `www.sega.com` to the zone and asks it about each number dialed. In the game: NetLink, NetLink Zone.

## Options

- `--rooms`: chat rooms always listed, default `#daytona,#rally,#bomber,#duke,#virtualon`.
- `--max-clients` (200) and `--max-per-ip` (4): chat users, in all and from one address.
- `--verbose`: also logs chat messages and every line sent.
- Other limits are constants with a comment each: `zone/rules.py` (200 open games, 4 per address), `zone/web.py` (200
  connections, 16 per address, 30 s of silence) and `zone/irc.py` (10 rooms, 2 commands a second after the first 20, 500
  lines behind).

## Control page

`http://127.0.0.1:8090/`, on the machine running the zone, shows the games being played (addresses, bytes relayed),
open games and who dialed them, chat users, web connections, the settings and the last 200 log lines, every 2 seconds.
It can end a game, close an open one and disconnect a chat user (who can come back). Ending a game stops its relay: the
bridges hang up after 30 s of silence.

- From another machine, the safe way is a tunnel: `ssh -L 8090:127.0.0.1:8090 <server>`, then the same address.
- Or let your network reach it, with a password (any user name):
  `NETLINK_ZONE_PASSWORD=... python3 netlink_zone.py --control-host 0.0.0.0 ...`. The password travels unencrypted, so
  don't open this port to the internet.
- `--control-port` changes the port; `0` turns the page off.

## Update

A restart cuts the games being played: look at the control page first.

```sh
cd /opt/netlink-zone && sudo git pull && sudo systemctl restart netlink-zone
```

## Before you open it to the internet

- Nothing is encrypted, as the Saturn's browser can't do it. The log never contains `PASS`, the login password that
  browser sends with every chat login, but it crosses the network in the clear.
- Don't put a reverse proxy on the same machine in front of the HTTP port. The zone knows players by their address, and
  would see all of them as this machine, which may also name any player with `?ip=` (for the emulator).
- The log has the players' addresses. Keep it no longer than you need.
