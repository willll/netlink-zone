#!/usr/bin/env python3
"""NetLink Zone: a community stand-in for the online lobby of Sega Saturn NetLink games.

The games' browser loads `http://www.sega.com/netlink/lobby/<game>/index.html` (the ESP-SaturnModem-bridge sends
www.sega.com here when its netlink_zone is set): the path names the game, and any other page gets the list of
lobbies. The chat is an IRC server: PASS/NICK/USER, waits for the user MODE line, LIST for the room page,
JOIN/NAMES, PRIVMSG.

Games: one player opens a game on the lobby page and gets a game ID, or presses Dial in the chat; the zone rings
the opponent, who waits (the game's Wait on an emulator, the lobby's Wait link on a Saturn: see
patch/saturn_wait). The caller's modem side (the bridge for a Saturn,
emulator_modem.py for an emulator) asks `GET /netlink/dial?number=<what was dialed>` what the call is:
`relay <UDP port> <token>` for a game, with " ring" behind it if this side waits (its bridge sends the
Saturn RING at MATCH), or 404 for an ordinary call. It then sends `HELLO <token>` to the relay
port; once both players are there the relay answers "MATCH" (with " CALL" to the player
who must be the caller, for a disc that dials 000xx) and forwards every datagram to the other side. Two Daytona
callers are joined too, as an experiment: the zone plays the waiting side for each until the race program starts
(TwoCallers), but both are then player 1 and don't share a race.
Players never reach each other directly.

    python3 netlink_zone.py --ip 203.0.113.5      # HTTP on 80 needs root or CAP_NET_BIND_SERVICE

Standard library only. The parts are in zone/, see docs/architecture.md.
"""
import argparse
import ipaddress
import os
import socket
import time

from zone.control import start_control
from zone.log import log
from zone.rules import GAME_OPEN, GAMES_PER_IP, MAX_GAMES, ROOM
from zone.server import Hub, start
from zone.web import WEB_MAX, WEB_PER_IP


def lan_ip():
    """This machine's address on its network."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(('192.0.2.1', 9))  # sends nothing: only picks the outgoing interface
        return s.getsockname()[0]


def main():
    """Reads the options, starts everything, and waits for Ctrl-C."""
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--ip', help="this server's IPv4 address as the Saturn reaches it (default: the LAN address)")
    p.add_argument('--http-port', type=int, default=80)
    p.add_argument('--irc-port', type=int, default=6667)
    p.add_argument('--relay-port', type=int, default=20000, help='UDP port of the game relay')
    p.add_argument('--rooms', default='#daytona,#rally,#bomber,#duke,#virtualon', help='rooms always listed, comma separated')
    p.add_argument('--max-clients', type=int, default=200)
    p.add_argument('--max-per-ip', type=int, default=4)
    p.add_argument('--control-port', type=int, default=8090, help='TCP port of the control page, 0 for none')
    p.add_argument('--control-host', default='127.0.0.1', help='IPv4 address the control page listens on (default: this '
                   'machine only); any other needs a password in the NETLINK_ZONE_PASSWORD environment variable')
    p.add_argument('--verbose', action='store_true', help='also log chat messages and every line sent')
    a = p.parse_args()
    ip = a.ip or lan_ip()
    rooms = [r for r in a.rooms.split(',') if r]
    bad = [r for r in rooms if not ROOM.fullmatch(r)]
    if bad:
        p.error(f'bad room name(s): {" ".join(bad)}')
    password = os.environ.get('NETLINK_ZONE_PASSWORD', '')
    try:
        local = ipaddress.IPv4Address(a.control_host).is_loopback
    except ValueError:
        p.error('--control-host: use an IPv4 address')
    if a.control_port and not local and not password:
        p.error('--control-host: set a password in the NETLINK_ZONE_PASSWORD environment variable first')
    hub = Hub(rooms, max_clients=a.max_clients, max_per_ip=a.max_per_ip, verbose=a.verbose)
    web, _, _ = start(ip, a.http_port, a.irc_port, hub, relay_port=a.relay_port)
    log(f'Lobby: http://{ip}:{a.http_port}/netlink/lobby/<game>/index.html   IRC: {ip}:{a.irc_port}   '
        f'game relay: UDP {a.relay_port}')
    site = ip if a.http_port == 80 else f'{ip}:{a.http_port}'
    log(f'Bridge config.json: "netlink_zone": "http://{site}"')
    if a.control_port:
        start_control(a.control_host, a.control_port, hub, web, {
            'Address given to players': ip, 'Lobby': f'TCP {a.http_port}', 'Chat': f'TCP {a.irc_port}',
            'Game relay': f'UDP {a.relay_port}', 'Rooms always listed': ' '.join(rooms),
            'Chat users': f'up to {a.max_clients}, {a.max_per_ip} per address',
            'Open games': f'up to {MAX_GAMES}, {GAMES_PER_IP} per address, for {GAME_OPEN // 60} minutes',
            'Web connections': f'up to {WEB_MAX}, {WEB_PER_IP} per address',
            'Log': 'everything, chat messages included' if a.verbose else 'normal, without chat messages',
            'Control page': f'{a.control_host}:{a.control_port}, ' + ('password' if password else 'this machine only'),
        }, password)
        log(f'Control page: http://{a.control_host}:{a.control_port}/')
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
