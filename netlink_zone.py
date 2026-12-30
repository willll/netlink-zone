#!/usr/bin/env python3
"""NetLink Zone: a community stand-in for the online lobby of Sega Saturn NetLink games.

The games' browser loads http://www.sega.com/netlink/lobby/<game>/index.html (the ESP-SaturnModem-bridge sends
www.sega.com here when its netlink_zone is set): the path names the game, and any other page gets the list of
lobbies. The chat is an IRC server: PASS/NICK/USER, waits for the user MODE line, LIST for the room page,
JOIN/NAMES, PRIVMSG.

Games: one player opens a game on the lobby page and gets a game ID, or presses Dial in the chat; the zone rings
the opponent, who waits (the game's Wait on an emulator, the lobby's Wait link on a Saturn: see
saturn_wait.c). The caller's modem side (the bridge for a Saturn,
emulator_modem.py for an emulator) asks GET /netlink/dial?number=<what was dialed> what the call is:
"relay <UDP port> <token>" for a game, with " ring" behind it if this side waits (its bridge sends the
Saturn RING at MATCH), or 404 for an ordinary call. It then sends "HELLO <token>" to the relay
port; once both players are there the relay answers "MATCH" (with " CALL" to the player
who must be the caller, for a disc that dials 000xx) and forwards every datagram to the other side. Two Daytona
callers are joined too, as an experiment: the zone plays the waiting side for each until the race program starts
(TwoCallers), but both are then player 1 and don't share a race.
Players never reach each other directly.

    python3 netlink_zone.py --ip <this server's public IPv4>      # HTTP on 80 needs root or CAP_NET_BIND_SERVICE

Standard library only.
"""
import argparse
import base64
import hmac
import html
import ipaddress
import json
import os
import queue
import re
import secrets
import select
import socket
import socketserver
import struct
import threading
import time
import urllib.parse
from collections import Counter, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GAME = re.compile(r'[a-z0-9_-]{1,16}')  # lobby path: /netlink/lobby/<game>/
NICK = re.compile(r'[A-Za-z\[\]\\`_^{|}][A-Za-z0-9\[\]\\`_^{|}-]{0,15}')
ROOM = re.compile(r'[#&][^\x00\x07\r\n ,:]{1,31}')
CODE = re.compile(r'#(\d)(\d\d)#', re.A)  # what discs patched by the DreamPi community dial: role, game
AUTO = re.compile(r'000\d\d', re.A)  # what discs patched to take any name dial: the zone tells who waits and who calls
NAME = re.compile(r'[A-Za-z0-9_-]{1,16}')  # what a player may be called in the lobby
MAX_LINE = 512  # RFC 1459, CR LF included
GAME_OPEN = 600  # seconds an opened game waits for both players to dial its ID
CALL_WAIT = 120  # seconds a dialed call waits on the relay for its opponent
ANSWER_TIME = 60  # seconds from dialing until the modems are connected and the first HELLO comes
WAIT_TCP, WAIT_UDP, CALL_UDP = 65432, 20001, 20002  # NetLink Revival ports: of a waiting player, and of its caller
HELLO_LOST = 4  # seconds without a HELLO that mean a waiting call was hung up
RELAY_IDLE = 60  # seconds without a datagram that end a relayed call
TWO_CALLERS_GAME = 'daytona'  # shortcut: the only game whose exchange TwoCallers knows; others need a recording
HOLD = 120  # seconds a game is kept for who picked its Dial or Wait link: the program loads, a digit is typed
NAME_KEPT, MAX_NAMES = 86400, 5000  # seconds an address keeps its name after its last page, and names in all
WAIT_AGAIN = 3600  # seconds after its Wait link in which a Saturn's call to 0 means it waits
# What the Wait link sends a real Saturn, built from saturn_wait.c (made for Daytona's disc and its
# browser; Duke's, Bomberman's and Rally's run it unchanged, so every lobby offers it)
WAIT_GAME, WAIT_TYPE = 'daytona', 'application/x-planetweb-app-segasaturn'
WAIT_PROGRAM = base64.b64decode('''
0CXUJk8iQAsACUARjzlkA9Aj5//WI0AL5QBAFYsx0SLWImcScZxlEjZwiwPRIGcS0SBlEtIg0SHUITEoQSFBIWMTQRGNAXMB4wFDEI8f4ADR
F9IcIXLRF9cbIVLREiFicZwhIuEI0hlBEAN8MgwiMI/5cAGRD2AQyxAhANEJQQsACdETYRJBCwAJr/4ACWFGIhKv2nIE/pIGBqnsBgEuLAYG
r0QAKAAABgADAAYAWAAGAFwwBgBcNAYAWAAGAFx8BgEA3AYAWqgGAQDUBgACEAYAAmwIUmljaGFyZNEXYhLRFzIQjyVx3GIS0RYyEIsg0RVi
EtEVMhCPG+EA1hTiCGATQCHTEzAMB20zHCNxQhCP9nEC0xDhNNIQQRBnNCJwj/tyAdEF0g4hIpEGYBDLECEA0QxgEkArAAn+kgYCtrwGAr7A
L4Yv5gYCvtwGAGEQBgBcOAYCvpwGAFxIBgK+rAYCvqAGAFww0wbSB2ExYR1gEyFIjwQgSUIQi/cACwAJAAvgASWJAAgALcbAL4bgAS+WL6Yv
ti/GL9ZPIln30Rcgm90XYAfcFyEB2xctQeQB2BbaFyxRK2EocUoLAAkgCIsJ6P9gg08mbfZs9mv2avZp9gALaPZi0WHBYbHRDWiBISnSDDEg
jexojSmYjetgg0oLZJMgCIvlr+To/yWJAAgliQAYJYkAHCWJACAliQAkBgBYjAAA/wAvhucAL5bmAC+m5QAvtuoAL8bpQC/WkXdPIthBf/yU
dEgLLxKUcucA5gDlAEgLL6KUbecAL5LmAEgL5QCI/48K5wDgAH8ETyZt9mz2a/Zq9mn2AAto9pRbL5LmAEgL5QCI/43u5wCUVC+S5gBIC+UA
iP+N5ucYlk2VTZRNSAsvooj/jd/gANkn2ifbKOwA7QCUQ+cAL9LmAOUASAt8ATygjQE9A4n0QBWPy+EClDbnAS8S5gBIC+UAiP+NwmGTnC6S
IjycY7JCECEyj/txBOEAlBznAC8S5gBIC+UAiP+NsGnD0RM8EIvR0Q5iEtERMhCLp9ERYhLRETIQi6LREGIS0RAyEK+eACkCAHUABgBI/GAA
MAAAgAtDEIBRAGMACAAGAFiwICgAAAADDUAlgYAAICjAAOEA0AMgKAp0QBGJAyAoBHgAUmlj0QZgEMgBj/ziASEg0gQiQGAQyAGL/AALAAkA
CSAQAGMgEAAfL4YvlmlDL6ZqUy+2L8bRQk8iYhAiKIlvYBDI/ItshBGIUo9pcQFxA2IS0TwyEItjkW1BDtE66ADSOuQD2zohInGwIYJx4CGC
ceAhguGcIYLhjCGC4gGRWyEgSwsACUsL5AfRMtAyIYHRMiGBQAsACSAIjUHiANEw3DCbSiEgZINgwuUAQAt4ATiwj/lkg9ss6EBgsmSD5QBA
C3gBYIOIYI/35QDRJ+T/YhLRJyEi0SdiEtEnISLRJ2IS0SchItEnYhLRJyEi0SdiEtEnISLRJ2IS0SchItEnYhLRJyEi0SdgEkALAAmRFeUA
5ABgEMsQIQDQI0ALAAnRImWjZJNgEk8mbPZr9mr2afZAK2j2APD+EACA/pIACQYAAhBoYXJkJf4AoAAAv/8GAFqEJdAABAYAWTwl+AAABgAM
zAYAAxAGAFwwBgAAEAYABBAGAAAUBgAEFAYAABgGAAQYBgAAHAYABBwGAAAgBgAEIAYAACQGAAQkBgAAKAYABCgGAANAACgAAAYAXDQAAAAB
AAAAAQALAAnQAQALAAkACQYCvqxBVCAmRjAmRDAmUTUmUzFFMFYxJkMxVzJMM00xczc9NTBzOD0xXE4zRFQwDQAAAAAAAAAA''')
# The Dial link's: launch code 7 in place of 8, and no call to 0. What stays: the modem's error correction, off in the game.
DIAL_PROGRAM = WAIT_PROGRAM.replace(b'\x08Ric', b'\x07Ric').replace(b'DT0\r\0', b'\r\0\0\0\0')
RING_MAX = 4  # waiting players one call rings at once
MAX_GAMES, GAMES_PER_IP = 200, 4  # games waiting for players: in all, and opened from one address
WEB_TIMEOUT = 30  # seconds a web client may stay silent
WEB_MAX, WEB_PER_IP = 200, 16  # web connections at once
MAX_ROOMS = 10  # chat rooms one client may be in
BURST, PER_SECOND = 20, 2  # chat commands a client may send at once, then per second: faster ones wait
OUT_LINES = 500  # lines a chat client may be behind on reading before it is dropped
PING_AFTER = 120  # seconds of silence before the server pings; as long again without an answer drops the client

log_lock = threading.Lock()
recent = deque(maxlen=200)  # the last log lines, for the control page


def log(msg):
    line = time.strftime('%Y-%m-%d %H:%M:%S ') + msg
    with log_lock:
        recent.append(line)
        print(line, flush=True)


# ---------------------------------------------------------------------------------------------------- IRC


class Hub:
    """Everything the IRC clients share. Rooms in `rooms` are listed even when empty; others live while used."""

    def __init__(self, rooms=(), name='netlink.zone', max_clients=200, max_per_ip=4, verbose=False):
        self.name, self.max_clients, self.max_per_ip, self.verbose = name, max_clients, max_per_ip, verbose
        self.lock = threading.Lock()
        self.clients = set()
        self.per_ip = Counter()
        self.nicks = {}  # nick.lower() -> Client, once registered
        self.permanent = {r.lower() for r in rooms}
        self.first_room = rooms[0] if rooms else '#lobby'
        self.last_game = {}  # client IP -> game of the lobby page it last loaded
        self.rooms = {r.lower(): {'name': r, 'members': set(), 'topic': 'NetLink Zone'} for r in rooms}
        self.games = {}  # game ID (4 digits) -> {'game', 'nick', 'by': opener, 'at', 'calls': {player: [tokens]},
        # 'held': (player who picked its link, time)}
        self.names = {}  # client IP -> (the name it gave in the lobby, time of its last page)
        self.tokens = {}  # relay token -> {'id': game ID, 'player', 'at': last heard, 'addr': its UDP address once
        # it said HELLO, 'since': when it first did}
        self.pairs = {}  # UDP address -> [the other side's address, time of the last datagram, call]: both sides share
        # call = {'id', 'game', 'at': start, 'bytes': {UDP address: relayed from it}}
        self.pending = {}  # player -> (game ID, time): the game whose page it opened last
        self.waiting = {}  # client IP -> time it got WAIT_PROGRAM: its game calls 0 to wait
        self.rivals = {}  # player -> (whom it raced last, time): their games' own menus bring them together again
        self.chatted = {}  # client IP -> (room key, nick, time last heard there): who can dial from the chat

    # -- games: a player is who dials, as the zone sees it (its bridge, or an emulator's PPP address)

    def nick_of(self, ip):  # lock held
        if ip in self.names:
            return self.names[ip][0]
        nick = self.chatted.get(ip, ('', 'a player'))[1]
        return nick if nick != 'a player' else next((c.nick for c in self.nicks.values() if c.ip == ip), nick)

    def visit(self, ip, name=None):
        """ip loads a page, with the name it gives or its browser remembers: what is wrong with the name, or ''."""
        now = time.time()
        with self.lock:
            for i, (_, t) in list(self.names.items()):
                if now - t > NAME_KEPT:
                    del self.names[i]
            if name:
                if not NAME.fullmatch(name):
                    return 'Use 1 to 16 letters and digits, no spaces.'
                if any(n.lower() == name.lower() and i != ip for i, (n, _) in self.names.items()):
                    return 'Another player has that name.'
                if ip not in self.names and len(self.names) >= MAX_NAMES:
                    return 'Too many players, try again later.'
                self.names[ip] = (name, now)
                for g in self.games.values():
                    if g['by'] == ip:
                        g['nick'] = name
            elif ip in self.names:
                self.names[ip] = (self.names[ip][0], now)
        return ''

    @staticmethod
    def _free(g, player, now):
        """Whether player may join g: nobody else took it, or picked its link just now."""
        held, since = g.get('held', (player, 0))
        return player in g['calls'] or len(g['calls']) < 2 and (
            player in (g['by'], held) or now - since > HOLD)

    def take(self, player, game, gid):
        """player picks the Dial or Wait link of game gid's page: False if somebody else was faster."""
        now = time.time()
        with self.lock:
            self._prune(now)
            g = self.games.get(gid)
            if not g or g['game'] != game or not self._free(g, player, now):
                return False
            for other in self.games.values():  # one at a time: nobody keeps all the games from the others
                if other.get('held', ('',))[0] == player:
                    del other['held']
            if player != g['by']:
                g['held'] = (player, now)
            self.pending[player] = (gid, now)
            return True

    def _prune(self, now):  # lock held
        for gid, g in list(self.games.items()):
            if now - g['at'] > GAME_OPEN:
                del self.games[gid]
        for t, c in list(self.tokens.items()):
            if now - c['at'] > CALL_WAIT:
                del self.tokens[t]
        for p, (gid, t) in list(self.pending.items()):
            if gid not in self.games or now - t > GAME_OPEN:
                del self.pending[p]
        for ip, (_, t) in list(self.rivals.items()):  # shortcut: counted from the race's start, not its end
            if now - t > WAIT_AGAIN:
                del self.rivals[ip]
        for ip, (_, _, t) in list(self.chatted.items()):
            if now - t > GAME_OPEN and ip not in self.rivals:
                del self.chatted[ip]
        for ip, t in list(self.waiting.items()):
            if now - t > WAIT_AGAIN:
                del self.waiting[ip]
        for a, p in list(self.pairs.items()):
            if now - p[1] > RELAY_IDLE:
                del self.pairs[a]

    def leave_rival(self, player):
        """player is back on the web pages: it and whom it raced last may meet anybody again."""
        with self.lock:
            rival = self.rivals.pop(player, ('',))[0]
            if self.rivals.get(rival, ('',))[0] == player:
                del self.rivals[rival]

    def expect(self, player, gid):
        """player opened game gid's page: its next game call is that game, whatever the dial box holds."""
        with self.lock:
            self.pending[player] = (gid, time.time())

    def create_game(self, ip, game):
        """A new game ID, 4 digits: short to type on a pad, and no phone number. Returns it, or None if the zone
        is full. Past GAMES_PER_IP, it replaces the oldest game ip opened that nobody dialed yet."""
        with self.lock:
            self._prune(time.time())
            nick = self.nick_of(ip)
            gid, members = self._new_game(ip, game, nick)
        self._announce(members, game, f'{nick} opened game {gid}: join it from the lobby page')
        return gid

    def _new_game(self, ip, game, nick):  # lock held
        """(its ID, or None if the zone is full; the chat clients to tell)"""
        mine = [i for i, g in self.games.items() if g['by'] == ip]
        again = len(mine) >= GAMES_PER_IP
        if again:
            old = next((i for i in mine if not self.games[i]['calls']), None)
            if not old:
                return None, ()
            del self.games[old]
        if len(self.games) >= MAX_GAMES:
            return None, ()
        gid = next(g for g in (str(secrets.randbelow(9000) + 1000) for _ in iter(int, 1)) if g not in self.games)
        self.games[gid] = {'game': game, 'nick': nick, 'by': ip, 'at': time.time(), 'calls': {}}
        # not announced past the limit: reloading the page must not flood the chat
        return gid, () if again else set(self.rooms.get('#' + game, {}).get('members', ()))

    def _announce(self, members, game, text):
        for p in members:  # the browser shows PRIVMSG; NOTICE it may not
            p.send(f':Zone!zone@netlink PRIVMSG #{game} :{text}')

    def saw(self, c):
        """Chat client c did something: remembered, for the call it makes after leaving the chat."""
        with self.lock:
            if c.room in c.rooms:
                self.chatted[c.ip] = (c.room, c.nick, time.time())

    def wait(self, ip, game, waits=True, gid=None):
        """A Saturn at ip gets WAIT_PROGRAM from game's lobby: its game then calls 0 to wait for an opponent. Or
        DIAL_PROGRAM (not waits): it then dials any short number, as from the chat. gid: the game it took, if any."""
        now = time.time()
        with self.lock:
            self._prune(now)
            self.waiting.pop(ip, None)
            if not gid:
                self.pending.pop(ip, None)  # the lobby's own link: whatever game's page ip opened before
            if waits:
                self.waiting[ip] = now
            nick = self.nick_of(ip)
            self.chatted[ip] = ('#' + game, nick, now)  # as if it had chatted: a caller from the room finds it

    def _chat_game(self, player, now, waits=False):  # lock held
        """player presses Dial after chatting: (game ID, chat clients to tell). The game of someone from the same
        room who is on the line or has opened one, else a new one; None if player wasn't in a game's room.
        One who waits only joins a caller: two who wait would both be player 2. After a race, only the same two meet.
        shortcut: else pairs whoever dials first; to choose, open a game's page in the lobby."""
        rival = self.rivals.get(player, (None,))[0]
        room, nick = self.chatted.get(player, ('',))[0], self.nick_of(player)
        game = room[1:]
        if room[:1] != '#' or not GAME.fullmatch(game):
            return None, ()
        ringing = {c['id'] for c in self.tokens.values() if c['player'] != player and not (waits and c.get('waits')) and
                   now - c['at'] <= (HELLO_LOST if c['addr'] else ANSWER_TIME)}
        here = [(gid, g) for gid, g in self.games.items()
                if g['game'] == game and self.chatted.get(g['by'], ('',))[0] == room and self._free(g, player, now) and
                (g['by'] in (player, rival) or not rival and g['by'] not in self.rivals)]
        for gid, g in here:
            if gid in ringing and (len(g['calls']) < 2 or player in g['calls']):
                return gid, ()
        for gid, g in here:  # opened but not dialed yet, or player's own from its last try
            if not set(g['calls']) - ({player} if g['by'] == player else set()):
                return gid, ()
        gid, members = self._new_game(player, game, nick)
        if gid:
            log(f'GAME {player} opened {game} game {gid} from the chat')
        return gid, members

    def _code_game(self, player, game, now, waits):  # lock held
        """The same for a disc patched to dial a code: with whoever dialed it in the other role, no lobby needed."""
        ringing = {c['id'] for c in self.tokens.values() if bool(c.get('waits')) != waits and
                   now - c['at'] <= (HELLO_LOST if c['addr'] else ANSWER_TIME)}
        here = [(gid, g) for gid, g in self.games.items() if g['game'] == game]
        for gid, g in here:
            if gid in ringing and len(g['calls']) < 2:
                return gid, ()
        for gid, g in here:
            if g['by'] == player and not set(g['calls']) - {player}:
                return gid, ()
        return self._new_game(player, game, self.nick_of(player))

    def open_games(self, game, player=None):
        """Games player may join: [(id, nick, 'waits', 'calls' or '' for nobody on the line, minutes there)], who waits
        first."""
        now, out = time.time(), []
        with self.lock:
            self._prune(now)
            for gid, g in self.games.items():
                if g['game'] != game or len(g['calls']) >= 2 or not self._free(g, player, now):
                    continue
                live = [c for c in self.tokens.values() if c['id'] == gid and
                        now - c['at'] <= (HELLO_LOST if c['addr'] else ANSWER_TIME)]
                state = 'waits' if any(c.get('waits') for c in live) else 'calls' if live else ''
                out.append((gid, g['nick'], state, int(now - min((c['since'] for c in live), default=now)) // 60))
        return sorted(out, key=lambda o: ('waits', 'calls', '').index(o[2]))

    def dial(self, player, number):
        """A call to number: its relay token if number is an open game ID, or anything but a phone number (7 digits
        or more) from a player with a game pending: whatever the game's dial box holds, even nothing or an old
        "#a*b*c*d#" code; or a short number from a player who was just in the chat (_chat_game); else None (an
        ordinary call: the browser dials its full phone number). 0 is a Saturn that waits, if it got WAIT_PROGRAM or
        plays another game than WAIT_GAME (from a disc patched to call 0): its token has 'waits'. So has #0xx#, which
        meets a caller of #nxx#, n not 0 (discs patched by the DreamPi community; xx: the game). The same player
        dialing again is the game redialing, or a second player behind the same address: hello() tells them apart."""
        now, members = time.time(), ()
        if AUTO.fullmatch(number):
            return self._auto_call(player, number, now)
        with self.lock:
            self._prune(now)
            phone = number.isdigit() and len(number) >= 7
            game = (self.games[self.pending[player][0]]['game'] if player in self.pending else
                    self.chatted.get(player, ('',))[0][1:])
            waits = number in ('0', '00') and (player in self.waiting or game not in ('', WAIT_GAME))
            code = CODE.fullmatch(number)
            if code:
                waits = code[1] == '0'
            elif waits:
                if player in self.waiting:
                    self.waiting[player] = now
                if player in self.chatted:
                    self.chatted[player] = (*self.chatted[player][:2], now)
            if number not in self.games and not phone and player in self.pending:
                number = self.pending[player][0]
            elif code:
                number, members = self._code_game(player, 'code-' + code[2], now, waits)
            elif number not in self.games and not phone and number.isdigit() and (waits or number not in ('0', '00')):
                number, members = self._chat_game(player, now, waits)  # not a direct call's code: that one is meant
            g = self.games.get(number)
            if not g or not self._free(g, player, now):
                return None
            calls = g['calls'].setdefault(player, [])
            if len(calls) >= 4:
                self.tokens.pop(calls.pop(0), None)
            token = secrets.token_hex(8)
            calls.append(token)
            self.tokens[token] = {'id': number, 'player': player, 'at': now, 'addr': None, 'since': now, 'waits': waits}
        self._announce(members, g['game'], f'{g["nick"]} is waiting: leave the chat with Dial to play (game {number})'
                       if waits else f'{g["nick"]} is dialing: leave the chat with Wait to play (game {number})')
        return token

    def _auto_call(self, player, number, now):
        """The token of a call to 000xx (xx: the game). Every caller waits on the line for the ring, until
        hello() pairs two of them, who waits longest first; the one who came last is told to be the caller."""
        with self.lock:
            self._prune(now)
            for t in [t for t, c in self.tokens.items() if c['player'] == player and AUTO.fullmatch(c['id'])][:-3]:
                del self.tokens[t]
            token = secrets.token_hex(8)
            self.tokens[token] = {'id': number, 'player': player, 'at': now, 'addr': None, 'since': now, 'waits': True}
        return token

    def waits(self, token):
        with self.lock:
            return self.tokens.get(token, {}).get('waits', False)

    def is_caller(self, addr):
        with self.lock:
            return addr in self.pairs and self.pairs[addr][2].get('caller') == addr

    def hello(self, token, addr):
        """A HELLO on the relay: returns the opponent's address once both sides of the game are there."""
        now = time.time()
        with self.lock:
            c = self.tokens.get(token)
            if not c:  # a HELLO repeated after the match still gets its MATCH
                return self.pairs[addr][0] if addr in self.pairs else None
            old = self.pairs.pop(addr, None)  # a new call from the address of an old one
            if old:
                self.pairs.pop(old[0], None)
            if not c['addr']:
                c['since'] = now
            c['addr'], c['at'] = addr, now
            # A call says HELLO every second: one gone quiet was hung up. From the same player, only one still heard
            # since this one began: an older one is what it redialed.
            live = [o for t, o in self.tokens.items() if t != token and o['id'] == c['id'] and o['addr'] and
                    o['addr'] != addr and now - o['at'] <= HELLO_LOST and
                    (o['player'] != c['player'] or o['at'] >= c['since'])]
            auto = AUTO.fullmatch(c['id'])
            other = min(live, key=lambda o: o['since'], default=None) if auto else max(live, key=lambda o: o['at'], default=None)
            if not other:
                return None
            game = 'code-' + c['id'][3:] if auto else self.games.get(c['id'], {}).get('game', '?')
            call = {'id': c['id'], 'game': game, 'at': now,
                    'bytes': {addr: 0, other['addr']: 0}}
            if auto:
                call['caller'] = addr
            if call['game'] == TWO_CALLERS_GAME and not (c.get('waits') or other.get('waits')):
                call['two'] = TwoCallers(addr, other['addr'])
            p, q = c['player'], other['player']
            if p != q and call['game'] != '?' and not call['game'].startswith('code-'):  # a code needs no memory
                for one, two in ((p, q), (q, p)):
                    self.rivals[one] = (two, now)
                    self.chatted[one] = ('#' + call['game'], self.nick_of(one), now)
            self.pairs[addr] = [other['addr'], now, call]
            self.pairs[other['addr']] = [addr, now, call]
            for t in [t for t, o in self.tokens.items() if (o is c or o is other if auto else o['id'] == c['id'])]:
                self.pending.pop(self.tokens.pop(t)['player'], None)
            self.games.pop(c['id'], None)  # matched: the ID is used up
            log(f'RELAY game {c["id"]}: {addr[0]}:{addr[1]} <-> {other["addr"][0]}:{other["addr"][1]}')
            return other['addr']

    def to_ring(self, token):
        """On a call's first HELLO: the addresses from its game's chat room, last heard first, where a player may wait."""
        with self.lock:
            c = self.tokens.get(token)
            g = c and self.games.get(c['id'])
            if not g or c.get('rung') or c.get('waits'):
                return []
            c['rung'] = True
            room = sorted((-t, ip) for ip, (key, _, t) in self.chatted.items() if key == '#' + g['game'])
            rival = self.rivals.get(c['player'], (None,))[0]
            return [ip for _, ip in room if (ip == rival if rival else ip != c['player'])][:RING_MAX]

    def answer(self, token, player=None):
        """Whether the call token still waits for an opponent; given the player who answers it, that player's token."""
        now = time.time()
        with self.lock:
            c = self.tokens.get(token)
            if not c or now - c['at'] > HELLO_LOST:
                return None
            if not player:
                return token
            g = self.games.get(c['id'])
            if not g or set(g['calls']) - {c['player']}:
                return None  # closed, or somebody dialed it meanwhile
            t = secrets.token_hex(8)
            g['calls'][player] = [t]
            self.tokens[t] = {'id': c['id'], 'player': player, 'at': now, 'addr': None, 'since': now, 'waits': True}
            return t

    def relay_to(self, addr, size=0):
        """Where a datagram of size bytes from addr goes, or None."""
        now = time.time()
        with self.lock:
            p = self.pairs.get(addr)
            if not p:
                return None
            if now - p[1] > RELAY_IDLE:  # both directions idle that long: the call is over
                self.pairs.pop(addr, None)
                self.pairs.pop(p[0], None)
                return None
            p[1] = now
            p[2]['bytes'][addr] += size
            other = self.pairs.get(p[0])
            if other:
                other[1] = now
            return p[0]

    def two_callers(self, addr):
        """The TwoCallers of the call with the side addr, or None: a plain relay."""
        with self.lock:
            p = self.pairs.get(addr)
            return p and p[2].get('two')

    # -- for the control page

    def status(self):
        """Everything going on, as plain data; ages in seconds."""
        now = time.time()
        with self.lock:
            self._prune(now)
            calls = {id(p[2]): (p[2], p[1]) for p in self.pairs.values()}.values()
            return {
                'calls': [{'id': c['id'], 'game': c['game'], 'age': now - c['at'], 'idle': now - last,
                           'sides': [{'addr': '%s:%d' % a, 'bytes': n} for a, n in c['bytes'].items()]}
                          for c, last in calls],
                'games': [{'id': gid, 'game': g['game'], 'by': g['by'], 'nick': g['nick'], 'left': GAME_OPEN - now + g['at'],
                           'dialed': [{'player': t['player'], 'waiting': bool(t['addr']) and now - t['at'] <= HELLO_LOST}
                                      for t in self.tokens.values() if t['id'] == gid]}
                          for gid, g in self.games.items()],
                'chat': [{'peer': c.peer, 'nick': c.nick, 'age': now - c.since,
                          'rooms': sorted(self.rooms[k]['name'] for k in list(c.rooms) if k in self.rooms)}
                         for c in sorted(self.clients, key=lambda c: c.since)],
            }

    def close_game(self, gid):
        """Withdraws an open game; its waiting calls find no opponent. False if there is none."""
        with self.lock:
            if not self.games.pop(gid, None):
                return False
            for t in [t for t, c in self.tokens.items() if c['id'] == gid]:
                del self.tokens[t]
            return True

    def end_call(self, addr):
        """Stops relaying the call with the side addr, "ip:port": both sides then hear nothing and hang up."""
        with self.lock:
            a = next((a for a in self.pairs if '%s:%d' % a == addr), None)
            if not a:
                return False
            self.pairs.pop(self.pairs.pop(a)[0], None)
            return True

    def kick(self, peer):
        with self.lock:
            c = next((c for c in self.clients if c.peer == peer), None)
        if c:
            c.drop()
        return bool(c)

    def members(self, room):
        with self.lock:
            r = self.rooms.get(room.lower())
            return set(r['members']) if r else set()

    def leave(self, c):
        """Removes c everywhere; returns who shared a room with it."""
        with self.lock:
            self.clients.discard(c)
            self.per_ip[c.ip] -= 1
            if not self.per_ip[c.ip]:
                del self.per_ip[c.ip]
            if self.nicks.get(c.nick.lower()) is c:
                del self.nicks[c.nick.lower()]
            peers = set()
            for key in c.rooms:
                self._part(c, key)
                peers |= self.rooms[key]['members'] if key in self.rooms else set()
            c.rooms.clear()
            return peers

    def _part(self, c, key):  # lock held
        r = self.rooms[key]
        r['members'].discard(c)
        if not r['members'] and key not in self.permanent:
            del self.rooms[key]


class Client(socketserver.BaseRequestHandler):
    def setup(self):
        self.hub = self.server.hub
        self.ip = self.client_address[0]
        self.peer = '%s:%d' % self.client_address
        self.since = time.time()
        self.nick, self.user, self.welcomed = '*', None, False
        self.rooms = set()  # lower-case keys of hub.rooms
        self.room = ''  # the one joined last
        self.out = queue.Queue(OUT_LINES)  # to send, by its own thread: a client that stops reading stalls only itself
        self.reader, self.writer = threading.current_thread(), threading.Thread(target=self.write, daemon=True)
        self.writer.start()

    def finish(self):
        try:
            self.out.put(None, timeout=5)
        except queue.Full:
            pass  # stuck: the socket closing ends the writer
        self.writer.join(5)

    def write(self):
        try:
            while data := self.out.get():
                self.request.sendall(data)
        except OSError:
            self.drop()

    def drop(self):
        try:
            self.request.shutdown(socket.SHUT_RDWR)  # wakes its reader, which cleans up
        except OSError:
            pass  # already closed

    @property
    def prefix(self):
        return f':{self.nick}!{self.user or "saturn"}@netlink'

    def send(self, line):
        if self.hub.verbose:
            log(f'IRC {self.peer} < {line}')
        data = line.encode('latin1', 'replace')[:MAX_LINE - 2] + b'\r\n'
        try:  # its own long replies wait for it to read; nobody else does
            self.out.put(data, threading.current_thread() is self.reader, PING_AFTER)
        except queue.Full:
            self.drop()

    def reply(self, num, text):
        self.send(f':{self.hub.name} {num} {self.nick} {text}')

    def handle(self):
        hub = self.hub
        with hub.lock:
            full = len(hub.clients) >= hub.max_clients or hub.per_ip[self.ip] >= hub.max_per_ip
            if not full:
                hub.clients.add(self)
                hub.per_ip[self.ip] += 1
        if full:
            log(f'IRC {self.peer} refused: too many connections')
            self.send('ERROR :Too many connections')
            return
        log(f'IRC {self.peer} connected')
        why = 'Connection closed'
        try:
            why = self.serve()
        except (OSError, ValueError):
            pass
        finally:
            for p in hub.leave(self):
                p.send(f'{self.prefix} QUIT :{why}')
            log(f'IRC {self.peer} {self.nick} left: {why}')

    def serve(self):
        self.request.settimeout(PING_AFTER)
        buf, pinged = b'', False
        credit, last = BURST, time.monotonic()
        while True:
            try:
                data = self.request.recv(4096)
            except socket.timeout:
                if pinged:
                    return 'Ping timeout'
                pinged = True
                self.send(f'PING :{self.hub.name}')
                continue
            if not data:
                return 'Connection closed'
            pinged = False
            *lines, buf = (buf + data).split(b'\n')
            if len(buf) > MAX_LINE:
                buf = b''  # an overlong line: its tail arrives as one junk command
            for raw in lines:
                now = time.monotonic()
                credit, last = min(BURST, credit + (now - last) * PER_SECOND) - 1, now
                if credit < 0:
                    time.sleep(-credit / PER_SECOND)
                # no stray CR: other clients could take what follows it for a line of its own
                line = raw[:MAX_LINE].translate(None, b'\r\0').decode('latin1')
                if line and self.command(line) == 'quit':
                    return 'Quit'

    def command(self, line):
        if line.startswith(':'):
            line = line.partition(' ')[2]
        head, _, trailing = line.partition(' :')
        cmd, *args = head.split() or ['']
        cmd = cmd.upper()
        if self.hub.verbose or cmd not in ('PRIVMSG', 'NOTICE'):
            # the browser sends its stored login password as PASS: never log it
            log(f'IRC {self.peer} > {"PASS ***" if cmd == "PASS" else line!r}')
        if trailing or ' :' in line:
            args.append(trailing)
        self.hub.saw(self)
        handler = getattr(self, 'do_' + cmd, None) if cmd.isalpha() else None
        if cmd == 'QUIT':
            self.send(f'ERROR :Closing link ({self.nick})')
            return 'quit'
        if not self.welcomed and cmd not in ('PASS', 'NICK', 'USER', 'PING', 'PONG'):
            self.reply('451', ':You have not registered')
        elif handler:
            handler(args)
        else:
            self.reply('421', f'{cmd} :Unknown command')
        if not self.welcomed and self.user and self.nick != '*':
            self.welcome()

    def welcome(self):
        self.welcomed = True
        for num, text in (('001', f':Welcome to the NetLink Zone, {self.nick}'),
                          ('002', f':Your host is {self.hub.name}'), ('003', ':This server was created for the Saturn'),
                          ('004', f'{self.hub.name} netlink-zone i nt'),
                          ('375', f':- {self.hub.name} Message of the day -'),
                          ('372', ':- To race, one player presses Dial, the other Wait.'), ('376', ':End of /MOTD command')):
            self.reply(num, text)
        self.send(f':{self.nick} MODE {self.nick} :+i')  # the browser waits for ":%s MODE %s" before going on

    # -- commands; args already split, trailing parameter last

    def do_PASS(self, args):
        pass

    def do_NICK(self, args):
        if not args:
            return self.reply('431', ':No nickname given')
        new = args[0]
        if not NICK.fullmatch(new):
            return self.reply('432', f'{new} :Erroneous nickname')
        with self.hub.lock:
            other = self.hub.nicks.get(new.lower())
            if other and other is not self:
                taken = True
            else:
                taken = False
                if self.welcomed or self.nick != '*':
                    self.hub.nicks.pop(self.nick.lower(), None)
                self.hub.nicks[new.lower()] = self
        if taken:
            return self.reply('433', f'{new} :Nickname is already in use')
        old = self.prefix
        self.nick = new
        if self.welcomed:
            peers = {self}
            for key in list(self.rooms):
                peers |= self.hub.members(key)
            for p in peers:
                p.send(f'{old} NICK :{new}')

    def do_USER(self, args):
        if self.welcomed:
            return self.reply('462', ':You may not reregister')
        if len(args) < 3:
            return self.reply('461', 'USER :Not enough parameters')
        # a browser with no user name set sends "USER  <ip> <server> :<name>", one parameter short
        name = args[0] if len(args) > 3 else ''
        self.user = re.sub(r'[^A-Za-z0-9_-]', '', name)[:10] or 'saturn'

    def do_PING(self, args):
        self.send(f':{self.hub.name} PONG {self.hub.name} :{args[-1] if args else self.hub.name}')

    def do_PONG(self, args):
        pass

    def do_LIST(self, args):
        with self.hub.lock:
            rooms = [(r['name'], len(r['members']), r['topic']) for r in self.hub.rooms.values()]
        self.reply('321', 'Channel :Users  Name')
        for name, n, topic in sorted(rooms):
            self.reply('322', f'{name} {n} :{topic}')
        self.reply('323', ':End of /LIST')

    def do_JOIN(self, args):
        if not args:
            return self.reply('461', 'JOIN :Not enough parameters')
        for name in args[0].split(','):
            if name == '(null)':  # the browser's link named no room: the lobby page it came from has one
                with self.hub.lock:
                    game = self.hub.last_game.get(self.ip)
                name = '#' + game if game else self.hub.first_room
            if not ROOM.fullmatch(name):
                self.reply('403', f'{name} :No such channel')
                continue
            key = name.lower()
            if key in self.rooms:
                continue
            if len(self.rooms) >= MAX_ROOMS:
                self.reply('405', f'{name} :You have joined too many channels')
                continue
            with self.hub.lock:
                r = self.hub.rooms.setdefault(key, {'name': name, 'members': set(), 'topic': ''})
                r['members'].add(self)
                g = self.hub.games.get(self.hub.pending.get(self.ip, ('',))[0])
                if g and '#' + g['game'] != key:  # it opened another game's page before: this room is what it wants now
                    del self.hub.pending[self.ip]
                name, topic = r['name'], r['topic']
            self.rooms.add(key)
            self.room = key
            self.hub.saw(self)
            for p in self.hub.members(key):
                p.send(f'{self.prefix} JOIN {name}')  # no ':' before the room: the Saturn's browser reads it so
            self.reply('332', f'{name} :{topic}') if topic else self.reply('331', f'{name} :No topic is set')
            self.do_NAMES([name])

    def do_NAMES(self, args):
        if not args or not args[0].strip():  # the browser asks "NAMES " after joining: the rooms it is in
            with self.hub.lock:
                mine = [self.hub.rooms[key]['name'] for key in self.rooms if key in self.hub.rooms]
            if not mine:
                return self.reply('366', '* :End of /NAMES list')
            args = [','.join(mine)]
        for name in args[0].split(','):
            nicks = ' '.join(sorted(p.nick for p in self.hub.members(name)))
            if nicks:
                self.reply('353', f'= {name} :{nicks}')
            self.reply('366', f'{name} :End of /NAMES list')

    def do_PART(self, args):
        if not args:
            return self.reply('461', 'PART :Not enough parameters')
        for name in args[0].split(','):
            key = name.lower()
            if key not in self.rooms:
                self.reply('442', f'{name} :You\'re not on that channel')
                continue
            for p in self.hub.members(key):
                p.send(f'{self.prefix} PART {name}')
            self.rooms.discard(key)
            with self.hub.lock:
                self.hub._part(self, key)

    def do_PRIVMSG(self, args, cmd='PRIVMSG'):
        if len(args) == 1 and len(self.rooms) == 1:  # "PRIVMSG   :hi": the browser's room name is empty
            with self.hub.lock:
                key = next(iter(self.rooms))
                args = [self.hub.rooms[key]['name'] if key in self.hub.rooms else key] + args
        if len(args) < 2 or not args[1]:
            return self.reply('412', ':No text to send')
        for target in list(dict.fromkeys(args[0].split(',')))[:4]:  # not the same one 100 times
            if target[:1] in '#&':
                if target.lower() not in self.rooms:
                    self.reply('404', f'{target} :Cannot send to channel')
                    continue
                dest = self.hub.members(target) - {self}
            else:
                with self.hub.lock:
                    other = self.hub.nicks.get(target.lower())
                if not other:
                    self.reply('401', f'{target} :No such nick')
                    continue
                dest = {other}
            for p in dest:
                p.send(f'{self.prefix} {cmd} {target} :{args[1]}')

    def do_NOTICE(self, args):
        self.do_PRIVMSG(args, 'NOTICE')

    def do_MODE(self, args):
        if not args:
            return self.reply('461', 'MODE :Not enough parameters')
        if args[0][:1] in '#&':
            self.reply('324', f'{args[0]} +nt')
        else:
            self.reply('221', '+i')

    def do_TOPIC(self, args):
        name = args[0] if args else ''
        with self.hub.lock:
            r = self.hub.rooms.get(name.lower())
            topic = r['topic'] if r else ''
        self.reply('332', f'{name} :{topic}') if topic else self.reply('331', f'{name} :No topic is set')

    def do_WHO(self, args):
        self.reply('315', f'{args[0] if args else "*"} :End of /WHO list')


# ---------------------------------------------------------------------------------------------------- web


def chat_links(ip, irc_port, game):
    """Ways a lobby page might have started the chat; the browser accepts one of them (to be found with the
    test page). pwchat://<room> is what the browser itself links to on its room list page."""
    room = '#' + game
    return [
        (f'pwchat://{ip}:{irc_port}', 'server:port'),
        (f'pwchat://{ip}:{irc_port}/{room}', 'server:port/#room'),
        (f'pwchat://{ip}:{irc_port}/%23{game}', 'server:port/%23room'),
        (f'pwchat://{ip}:{irc_port}/{game}', 'server:port/room'),
        (f'pwchat://{ip}', 'server, default port'),
        (f'pwchat://{room}', '#room (server from the browser settings)'),
        (f'pwchat://{game}', 'room'),
    ]


PAGE = '''<HTML><HEAD><TITLE>{title}</TITLE></HEAD>
<BODY BGCOLOR="#000040" TEXT="#FFFFFF" LINK="#FFFF00" VLINK="#FFCC00">
<CENTER><FONT SIZE=6>{title}</FONT></CENTER>
{body}
<P><A HREF="file://netlink.htm">Back to the game's NetLink menu</A></P>
</BODY></HTML>
'''


WAIT_LINK = '''<P><A HREF="wait"><FONT SIZE=5>Wait, on a real Saturn</FONT></A></P>
<P>The game starts and waits up to 10 minutes for its opponent, who dials. After a race, the Wait of the game's own menu
works too, but not its Dial: to dial, come back to these pages. The chat's own Wait is for emulators.</P>'''
DIAL_LINK = '''<P><A HREF="dial"><FONT SIZE=5>Dial, on a real Saturn</FONT></A></P>
<P>Fewer freezes in the race than with the chat's Dial. Type any digit but 0, then press Dial. After a race, the Dial of the
game's own menu works too: it calls the same opponent.</P>'''


def lobby_page(game, ip, irc_port, players, games=(), note='', name=''):
    url = chat_links(ip, irc_port, game)[0][0]
    lines = ''
    for i, nick, state, minutes in games:
        since = f' for {minutes} min' if minutes else ''
        how = f'<B>{state} now{since}</B>' if state else 'not on the line yet'
        lines += f'<LI><A HREF="join?id={i}">Play {html.escape(nick)}</A>: {how} (game {i})\n'
    lines = f'<UL>\n{lines}</UL>' if lines else '<P>Nobody has opened a game yet.</P>'
    return PAGE.format(title=f'NetLink Zone: {html.escape(game)}', body=f'''{note and f'<P><B>{note}</B></P>'}
<FORM ACTION="name" METHOD="GET">Your name, for the other players:
<INPUT TYPE="text" NAME="n" SIZE="16" MAXLENGTH="16" VALUE="{html.escape(name)}">
<INPUT TYPE="submit" VALUE="Save"></FORM>
<P>To play, join a game, or open one for your opponent to join.</P>
{lines}
<P><A HREF="index.html">Refresh</A></P>
<P><A HREF="create"><FONT SIZE=5>Open a game</FONT></A></P>
{WAIT_LINK}{DIAL_LINK}
<P>This Dial calls the first player who waits. To choose one, pick their name above.</P>
<P><A HREF="{html.escape(url)}"><FONT SIZE=5>Enter the chat</FONT></A> ({players} online)</P>
<P><A HREF="test.html">Chat does not open? Try other link formats</A></P>''')


def game_page(game, gid, text, state=''):
    """How to start game gid: its caller dials, and the zone rings who waits. state: what the opponent does."""
    links = {'waits': DIAL_LINK, 'calls': WAIT_LINK, '': DIAL_LINK + WAIT_LINK}[state]
    links = links.replace('HREF="dial"', f'HREF="dial?id={gid}"').replace('HREF="wait"', f'HREF="wait?id={gid}"')
    return PAGE.format(title=f'NetLink Zone: {html.escape(game)}', body=f'''<P>{text}</P>
<P><FONT SIZE=6>Game ID: {gid}</FONT></P>
<P>One player dials, the other waits: if both Dial, each races alone.</P>
{links}
<P>On an emulator:</P>
<P><A HREF="file://xs028000.exe" mpathlaunch="7"><FONT SIZE=5>Dial</FONT></A></P>
<P>On the Dial An Opponent screen, press Dial. With an empty box on a Saturn, type any digit but 0 first (the game
remembers it).</P>''')


def games_page(rooms):
    """For a page request the zone can't tie to a game: the lobbies it has."""
    links = ''.join(f'<LI><A HREF="/netlink/lobby/{html.escape(r[1:])}/index.html">{html.escape(r[1:])}</A>\n'
                    for r in rooms)
    return PAGE.format(title='NetLink Zone', body=f'<P>Pick your game:</P>\n<UL>\n{links}</UL>')


def test_page(game, ip, irc_port):
    links = ''.join(f'<LI><A HREF="{html.escape(u)}">{chr(65 + i)}: {html.escape(why)}</A><BR>'
                    f'<FONT SIZE=2>{html.escape(u)}</FONT>\n' for i, (u, why) in enumerate(chat_links(ip, irc_port, game)))
    return PAGE.format(title=f'NetLink Zone link test: {html.escape(game)}', body=f'''
<P>Try each link and come back. The server log shows which one reaches the chat.</P>
<OL>
{links}</OL>
<P>Game launch links, as on the browser's own chat page:</P>
<UL><LI><A HREF="file://xs028000.exe" mpathlaunch="7">Dial (mpathlaunch 7)</A>
<LI><A HREF="file://xs028000.exe" mpathlaunch="8">Wait (mpathlaunch 8)</A></UL>''')


def web_handler(ip, irc_port, hub, relay_port):
    class Lobby(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.0'
        timeout = WEB_TIMEOUT
        server_version = 'NetLinkZone'

        def do_GET(self):
            log(f'HTTP {self.client_address[0]} {self.command} {self.path!r} Host={self.headers.get("Host")!r} '
                f'UA={self.headers.get("User-Agent")!r}')
            path, _, query = self.path.partition('?')
            query = urllib.parse.parse_qs(query)
            parts = path.split('/')  # '', 'netlink', 'lobby', game, page
            page = parts[4] if len(parts) == 5 else None
            client = self.client_address[0]
            if path == '/netlink/dial':
                return self.dial(client, query)
            if path in ('/', '/index.html', '/netlink/', '/netlink/index.html', '/netlink/lobby/'):
                body = games_page(sorted(r['name'] for r in hub.rooms.values() if r['name'].startswith('#')))
                return self.answer(200, 'text/html', body.encode())
            if parts[1:3] == ['netlink', 'lobby'] and len(parts) in (4, 5) and GAME.fullmatch(parts[3]) and \
                    page in (None, '', 'index.html', 'test.html', 'create', 'join', 'wait', 'dial', 'name'):
                game, gid = parts[3], query.get('id', [''])[0]
                hub.leave_rival(client)
                note = hub.visit(client, query.get('n', [''])[0] if page == 'name' else None)
                if page in ('wait', 'dial'):
                    if not gid or hub.take(client, game, gid):
                        hub.wait(client, game, page == 'wait', gid)
                        return self.answer(200, WAIT_TYPE, WAIT_PROGRAM if page == 'wait' else DIAL_PROGRAM)
                    note = 'Another player just took that game. Pick another one.'
                with hub.lock:
                    players = len(hub.nicks)
                    hub.last_game[client] = game  # shortcut: one entry per address, never pruned
                    name = hub.names.get(client, ('',))[0]
                body = None
                if page == 'test.html':
                    body = test_page(game, ip, irc_port)
                elif page == 'create':
                    gid = hub.create_game(client, game)
                    if gid:
                        hub.expect(client, gid)
                        log(f'GAME {client} opened {game} game {gid}')
                        body = game_page(game, gid, 'Your game is open: give its ID to your opponent.')
                    note = 'Too many open games: join one, or try again later.'
                elif page == 'join':
                    one = next((o for o in hub.open_games(game, client) if o[0] == gid), None)
                    if one:
                        hub.expect(client, gid)
                        how = {'waits': ', who waits for your call', 'calls': ', who calls: you wait', '': ''}[one[2]]
                        body = game_page(game, gid, f'You play {html.escape(one[1])}{how}.', one[2])
                    note = 'That game is gone, or another player took it.'
                if not body:
                    body = lobby_page(game, ip, irc_port, players, hub.open_games(game, client), note, name)
                body = body.encode()
                self.send_response(200)
            else:
                body = PAGE.format(title='Not found', body='<P>No such page on the NetLink Zone.</P>').encode()
                self.send_response(404)
            self.send_header('Content-Type', 'text/html')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)

        do_HEAD = do_POST = do_GET

        def answer(self, code, kind, body):
            self.send_response(code)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)

        def dial(self, client, query):
            """The modem side asks what a call to ?number= is. An emulator's helper on this host names its
            player with ?ip=."""
            player = client
            if ipaddress.ip_address(client).is_loopback:
                player = query.get('ip', [client])[0]
            number = query.get('number', [''])[0]
            token = hub.dial(player, number) if re.fullmatch(r'[0-9*#]{0,32}', number) else None
            log(f'CALL {player} dials {number!r}: {"game" if token else "not a game"}')
            if not token:
                return self.answer(404, 'text/plain', b'')
            self.answer(200, 'text/plain', f'relay {relay_port} {token}{" ring" if hub.waits(token) else ""}'.encode())

        def log_message(self, *args):  # logged in do_GET
            pass

    return Lobby


class Web(ThreadingHTTPServer):
    """One thread per connection, up to WEB_MAX in all and WEB_PER_IP per address; more are closed at once."""
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, *args):
        self.busy, self.busy_lock = Counter(), threading.Lock()
        super().__init__(*args)

    def verify_request(self, request, addr):
        with self.busy_lock:
            if self.busy[addr[0]] >= WEB_PER_IP or sum(self.busy.values()) >= WEB_MAX:
                return False
            self.busy[addr[0]] += 1
            return True

    def process_request_thread(self, request, addr):
        try:
            super().process_request_thread(request, addr)
        finally:
            with self.busy_lock:
                self.busy[addr[0]] -= 1
                if not self.busy[addr[0]]:
                    del self.busy[addr[0]]


# ---------------------------------------------------------------------------------------------------- control


CONTROL_PAGE = '''<!DOCTYPE html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>NetLink Zone control</title><style>
:root{color-scheme:light dark}
body{font-family:system-ui,sans-serif;max-width:62em;margin:1em auto;padding:0 1em}
h1{margin:0}h2{font-size:1.1em;margin:1.6em 0 .4em}
.t{overflow-x:auto}table{border-collapse:collapse;width:100%}
th,td{text-align:left;padding:.35em .6em;border-bottom:1px solid #8886;vertical-align:top;white-space:nowrap}
th{font-size:85%}.none,#up{opacity:.75}#up.bad{opacity:1;font-weight:bold}
pre{border:1px solid #8886;padding:.5em;height:20em;overflow:auto;font-size:12px;white-space:pre-wrap;overflow-wrap:anywhere}
</style></head><body><h1>NetLink Zone control</h1><p id=up role=status>Loading...</p>
<h2>Games being played</h2><div class=t id=calls></div>
<h2>Open games</h2><div class=t id=games></div>
<h2>Chat</h2><div class=t id=chat></div>
<h2>Web connections right now</h2><div class=t id=web></div>
<h2>Settings</h2><div class=t id=settings></div>
<h2>Recent log</h2><pre id=log tabindex=0></pre>
<script>
const $=i=>document.getElementById(i);
const dur=s=>{s=Math.max(0,Math.round(s));return s<60?s+'s':s<3600?Math.floor(s/60)+'m '+s%60+'s':Math.floor(s/3600)+'h '+Math.floor(s%3600/60)+'m'};
const size=n=>n<1024?n+' B':n<1048576?(n/1024).toFixed(1)+' KB':(n/1048576).toFixed(1)+' MB';
// Cells are text (players choose their names) or [button label, action, id, question].
function table(id,head,rows,none){
  const had=document.activeElement?.dataset?.key,box=$(id);box.textContent='';
  if(!rows.length){const p=document.createElement('p');p.className='none';p.textContent=none;box.append(p);return}
  const t=document.createElement('table');
  if(head){const h=t.createTHead().insertRow();for(const x of head){const c=document.createElement('th');c.scope='col';c.textContent=x;h.append(c)}}
  const b=t.createTBody();
  for(const row of rows){const r=b.insertRow();for(const x of row){const c=r.insertCell();
    if(Array.isArray(x)){const k=document.createElement('button');k.textContent=x[0];k.dataset.key=x[1]+x[2];k.setAttribute('aria-label',x[0]+' '+x[2]);k.onclick=()=>act(...x.slice(1));c.append(k)}
    else c.textContent=x}}
  box.append(t);if(had)[...box.querySelectorAll('button')].find(k=>k.dataset.key==had)?.focus()}
async function act(what,id,ask){if(!confirm(ask))return;
  try{const r=await fetch(what+'?id='+encodeURIComponent(id),{method:'POST',headers:{'X-Zone-Control':'1'}});if(!r.ok)alert(await r.text())}
  catch(e){alert('The zone is not answering')}
  show()}
async function show(){try{
  const r=await fetch('status',{cache:'no-store'});if(!r.ok)throw 0;const s=await r.json();
  table('calls',['Game','Player 1','Player 2','Time','Last data',''],s.calls.map(c=>[c.game+' '+c.id,...c.sides.map(p=>p.addr+', '+size(p.bytes)+' sent'),dur(c.age),dur(c.idle)+' ago',['End','end',c.sides[0].addr,'End game '+c.id+'? Both players are cut off.']]),'No game is being played.');
  table('games',['Game','Opened by','Dialed','Closes in',''],s.games.map(g=>[g.game+' '+g.id,g.nick+', '+g.by,g.dialed.map(d=>d.player+(d.waiting?', waiting for the opponent':', connecting or gone')).join('; ')||'nobody yet',dur(g.left),['Close','close',g.id,'Close game '+g.id+'? Its ID stops working.']]),'No open game.');
  table('chat',['Name','Address','Rooms','Connected for',''],s.chat.map(c=>[c.nick=='*'?'(not logged in)':c.nick,c.peer,c.rooms.join(' ')||'none',dur(c.age),['Disconnect','kick',c.peer,'Disconnect '+c.nick+' from the chat? They can come back.']]),'Nobody is in the chat.');
  table('web',['Address','Connections'],Object.entries(s.web),'None. Pages load in a moment, so this is usually empty.');
  table('settings',null,[['Running for',dur(s.uptime)],...Object.entries(s.settings)],'');
  const l=$('log'),end=l.scrollTop+l.clientHeight>=l.scrollHeight-8;l.textContent=s.log.join('\\n');if(end)l.scrollTop=l.scrollHeight;
  $('up').className='';$('up').textContent='Updated '+new Date().toLocaleTimeString()+', every 2 s'}
  catch(e){$('up').className='bad';$('up').textContent='The zone is not answering ('+new Date().toLocaleTimeString()+'). What is below may be out of date.'}}
(async()=>{for(;;){await show();await new Promise(r=>setTimeout(r,2000))}})();
</script></body></html>
'''


def control_handler(hub, web, settings, password):
    started = time.time()

    class Control(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.0'
        timeout = WEB_TIMEOUT
        server_version = 'NetLinkZone'

        def allowed(self):
            if password:
                given = self.headers.get('Authorization', '').encode('latin1', 'replace')
                user, _, pw = b64(given.removeprefix(b'Basic ')).partition(b':')
                if hmac.compare_digest(pw, password.encode()):
                    return True
                time.sleep(1)  # slows guessing
                self.answer(401, 'text/plain', 'Password required', {'WWW-Authenticate': 'Basic realm="NetLink Zone control"'})
                return False
            # No password: this machine only (see start_control). The name check stops a website from reaching the page
            # through a DNS name of its own that points here.
            if self.headers.get('Host', '').rpartition(':')[0] in ('127.0.0.1', 'localhost'):
                return True
            self.answer(403, 'text/plain', 'Open this page as http://127.0.0.1 or http://localhost')
            return False

        def do_GET(self):
            if not self.allowed():
                return
            if self.path == '/':
                return self.answer(200, 'text/html; charset=utf-8', CONTROL_PAGE)
            if self.path != '/status':
                return self.answer(404, 'text/plain', 'Not found')
            with web.busy_lock:
                busy = dict(web.busy)
            with log_lock:
                lines = list(recent)
            self.answer(200, 'application/json', json.dumps(
                {**hub.status(), 'web': busy, 'log': lines, 'settings': settings, 'uptime': time.time() - started}))

        def do_POST(self):
            if not self.allowed():
                return
            if self.headers.get('X-Zone-Control') != '1':  # another site's page can't add it
                return self.answer(403, 'text/plain', 'Use the control page')
            path, _, query = self.path.partition('?')
            what = {'/end': hub.end_call, '/close': hub.close_game, '/kick': hub.kick}.get(path)
            if not what:
                return self.answer(404, 'text/plain', 'Not found')
            target = urllib.parse.parse_qs(query).get('id', [''])[0]
            done = what(target)
            log(f'CONTROL {self.client_address[0]} {path[1:]} {target!r}: {"done" if done else "already gone"}')
            self.answer(200 if done else 404, 'text/plain', 'Done' if done else 'Already gone')

        def answer(self, code, kind, body, headers=()):
            body = body.encode()
            self.send_response(code)
            for k, v in {'Content-Type': kind, 'Content-Length': str(len(body)), 'Cache-Control': 'no-store',
                         'X-Frame-Options': 'DENY', **dict(headers)}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # the page asks every 2 s
            pass

    return Control


def b64(data):
    try:
        return base64.b64decode(data, validate=True)
    except ValueError:
        return b''


def start_control(host, port, hub, web, settings, password=''):
    """The control page's server, in the background. Without a password it only takes connections from this machine."""
    if not password and not ipaddress.ip_address(host).is_loopback:
        raise ValueError('the control page needs a password to be reachable from other machines')
    server = Web((host, port), control_handler(hub, web, settings, password))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ---------------------------------------------------------------------------------------------------- main


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(('192.0.2.1', 9))  # sends nothing: only picks the outgoing interface
        return s.getsockname()[0]


def ring(hub, token, host, relay_addr):
    """Rings the player waiting at host (the game's Wait, on an emulator) for the call token, as a NetLink Revival caller
    would, and once it answers carries its datagrams to and from the relay, where it is the call's opponent.
    shortcut: the caller's port is fixed, so one such game at a time; more need an address of this host for each."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as r:
        try:
            with socket.create_connection((host, WAIT_TCP), 3) as c:
                u.bind(('', CALL_UDP))
                c.sendall(b'readyip')
                log(f'RING {host}')
                c.settimeout(0.5)
                got = None
                while got is None and hub.answer(token):
                    try:
                        got = c.recv(16)
                    except socket.timeout:
                        pass
            mine = hub.answer(token, host) if got == b'g2gip' else None
            if not mine:
                return log(f'RING {host}: no answer')
            log(f'RING {host}: answered')
            r.connect(relay_addr)
            r.send(b'HELLO ' + mine.encode())
            heard = {u: time.time(), r: time.time()}
            while time.time() - min(heard.values()) < 30:  # as the bridge: a side silent that long is gone
                for s in select.select([u, r], [], [], 1)[0]:
                    data, addr = s.recvfrom(2048)
                    if s is r:
                        heard[r] = time.time()
                        if data != b'MATCH':
                            u.sendto(data, (host, WAIT_UDP))
                    elif addr[0] == host:
                        heard[u] = time.time()
                        r.send(data)
        except OSError as e:
            if not isinstance(e, (ConnectionRefusedError, socket.timeout)):  # those: nobody waits there
                log(f'RING {host}: {e}')


# -- two callers

DATA, PACKET = b'<dataSplit>', b'<packetSplit>'  # NetLink Revival datagram: <bytes>DATA<number>, newest first, PACKET between
CALLER, WAITER = bytes([10, 0, 0, 1]), bytes([10, 0, 0, 2])


def _fcs_step(f):
    for _ in range(8):
        f = (f >> 1) ^ 0x8408 if f & 1 else f >> 1
    return f


FCS = [_fcs_step(x) for x in range(256)]


def fcs16(b):
    """The PPP frame check (RFC 1662)."""
    f = 0xffff
    for x in b:
        f = (f >> 8) ^ FCS[(f ^ x) & 0xff]
    return f


def csum(b):
    """The IP and TCP checksum."""
    s = sum(struct.unpack(f'>{(len(b) + 1) // 2}H', b + bytes(len(b) & 1)))
    while s >> 16:
        s = (s & 0xffff) + (s >> 16)
    return ~s & 0xffff


def unstuff(f):
    """The bytes of a PPP frame, its check included."""
    o, e = bytearray(), False
    for c in f:
        if c == 0x7d and not e:
            e = True
        else:
            o.append(c ^ 0x20 if e else c)
            e = False
    return bytes(o)


def stuff(p):
    """p as a PPP frame."""
    p += struct.pack('<H', fcs16(p) ^ 0xffff)
    o = bytearray(b'\x7e')
    for c in p:
        o += bytes([0x7d, c ^ 0x20]) if c < 0x20 or c in (0x7d, 0x7e) else bytes([c])
    return bytes(o + b'\x7e')


def words(*v):
    return struct.pack(f'>{len(v)}I', *v)


def waiter_blob(b):
    """What a waiting game would have sent instead of the caller's fields b; None if they are not understood."""
    f, k = [], 8  # two numbers, then fields: length, bytes
    while k + 4 <= len(b):
        n = struct.unpack('>I', b[k:k + 4])[0]
        if k + 4 + n > len(b):
            return None
        f.append(b[k + 4:k + 4 + n])
        k += 4 + n
    if len(f) != 9 or f[3] != b'\x00\xad\xbe\xef' or len(f[4]) != 4:
        return None
    f[3], f[4] = b'MISSING OPPONENT VALUE!\0', bytes(4)
    return b[:8] + b''.join(words(len(x)) + x for x in f)


class Exchange:
    """The game's first connection, answered here as the waiting side: a small TCP server for one caller."""

    def __init__(self, syn):
        self.port = struct.unpack('>H', syn[20:22])[0]
        self.rcv = struct.unpack('>I', syn[24:28])[0] + 1
        self.una = self.nxt = 1000
        self.got, self.out, self.sent = b'', b'', 0  # out: everything to send, sent of it already
        self.at, self.fin, self.closed, self.steps = 0, False, False, 0
        self.peer = None

    def seg(self, flags, data=b'', seq=None):
        return ip_packet(self.port, self.nxt if seq is None else seq, self.rcv, flags, data)

    def play(self):
        """Queues what the waiting side says once the caller has said enough; False if the exchange is not Daytona's."""
        if self.steps == 0 and len(self.got) >= 4:
            self.out += self.got[:4]
            self.steps = 1
        if self.steps == 1 and len(self.got) >= 12:
            self.out += self.got[4:12]
            self.steps = 2
        n = struct.unpack('>I', self.got[12:16])[0] if len(self.got) >= 16 else 0
        other = self.peer and self.peer.blob()
        theirs = struct.unpack('>I', self.peer.got[12:16])[0] if self.peer and len(self.peer.got) >= 16 else 0
        if self.steps == 2 and theirs:
            self.out += words(theirs + 20)  # waiter_blob() is that much longer; the caller waits for it
            self.steps = 2.5
        if self.steps == 2.5 and n and other:
            w = waiter_blob(other)
            if not w or len(w) != theirs + 20:
                self.steps = 99
                return False
            self.out += w
            self.steps = 3
        for step, more, word in ((3, 28, 0), (4, 28, 0), (5, 32, 0), (6, 40, 0x12345678), (7, 44, 0x12345678)):
            if self.steps == step and len(self.got) >= 16 + n + more:
                self.out += words(word)
                self.steps += 1
        return True

    def blob(self):
        n = struct.unpack('>I', self.got[12:16])[0] if len(self.got) >= 16 else 1 << 20
        return self.got[16:16 + n] if len(self.got) >= 16 + n else None

    def input(self, t):
        """A TCP segment from the caller -> packets to answer at once."""
        seq, ack, fl = struct.unpack('>I', t[4:8])[0], struct.unpack('>I', t[8:12])[0], t[13]
        data = t[(t[12] >> 4) * 4:]
        if fl & 2:
            return [self.seg(0x12, seq=1000)]
        if fl & 0x10 and self.una < ack <= self.nxt:
            self.una = ack
        if seq < self.rcv:
            data, seq = data[self.rcv - seq:], self.rcv
        if seq == self.rcv and len(self.got) < 4096:  # a real exchange is about 220 bytes
            self.got += data
            self.rcv += len(data)
            if fl & 1 and not self.closed:
                self.rcv += 1
                self.closed = True
        return [self.seg(0x10)] if data or fl & 1 else []

    def output(self, now):
        r = []
        if self.nxt == 1000:
            self.nxt = 1001
        if self.una < self.nxt and now - self.at > 1:  # lost: again from the first unacknowledged byte
            if self.una > 1000:
                self.sent = self.una - 1001
                self.nxt, self.fin = self.una, False
        while self.sent < len(self.out) and self.una > 1000:
            d = self.out[self.sent:self.sent + 200]
            r.append(self.seg(0x18, d))
            self.sent += len(d)
            self.nxt += len(d)
        if self.steps == 8 and self.sent == len(self.out) and not self.fin and self.una > 1000:
            r.append(self.seg(0x11))
            self.nxt += 1
            self.fin = True
        if r:
            self.at = now
        return r


def ip_packet(dport, seq, ack, flags, data):
    t = bytearray(struct.pack('>HHIIBBHHH', 3000, dport, seq, ack, 0x50, flags, 2048, 0, 0) + data)
    t[16:18] = struct.pack('>H', csum(WAITER + CALLER + struct.pack('>HH', 6, len(t)) + t))
    h = bytearray(struct.pack('>BBHHHBBH', 0x45, 0, 20 + len(t), 0, 0, 64, 6, 0) + WAITER + CALLER)
    h[10:12] = struct.pack('>H', csum(bytes(h)))
    return bytes(h + t)


class Side:
    def __init__(self):
        self.rx, self.tx, self.hist = 0, 0, []
        self.buf, self.ppp, self.raw = b'', False, False  # ppp: a frame came
        self.syn = None  # its newest SYN: the IP packet
        self.calling = False  # that SYN is unanswered
        self.port = 0  # of its newest connection


class TwoCallers:
    """Joins two players who both pressed Dial. Each game expects the other to wait: at 10.0.0.2, listening on port 3000
    for two connections in turn. The first, an exchange of fixed shape, is answered here for each; the second is one
    connection between the two, each game's SYN answered with the other's. Then the race program drops PPP, and its
    bytes pass untouched. Both games are player 1, so with different course picks each loads its own."""

    def __init__(self, a, b):
        self.addrs = a, b
        self.s = Side(), Side()
        self.x = [None, None]  # each caller's Exchange

    def feed(self, addr, dgram):
        """A datagram from the side addr -> [(address, datagram to send there)]."""
        i = self.addrs.index(addr)
        me, out, data = self.s[i], [], (bytearray(), bytearray())
        if DATA not in dgram:
            out.append((self.addrs[1 - i], dgram))  # keepalive
        else:
            for pk in reversed(dgram.split(PACKET)[:5]):  # oldest first
                pay, _, q = pk.rpartition(DATA)
                # far behind isn't a repeat: a forged number made us jump ahead
                if not q.isdigit() or len(q) > 9 or 0 < me.rx - int(q) <= 256:
                    continue
                me.rx = int(q) + 1
                for to, d in self.stream(i, pay):
                    data[to].extend(d)
        for k in (0, 1):
            x = self.x[k]
            if x and not self.s[k].raw:
                if not x.play():
                    log(f'TWO CALLERS {self.addrs[k][0]}: not the exchange of {TWO_CALLERS_GAME}')
                for p in x.output(time.time()):
                    data[k].extend(stuff(b'\x21' + p))
            out += self.pack(k, bytes(data[k]))
        return out

    def pack(self, to, data):
        s, out = self.s[to], []
        for k in range(0, len(data), 120):
            s.hist = [data[k:k + 120] + DATA + str(s.tx).encode()] + s.hist[:4]
            s.tx += 1
            out += [(self.addrs[to], PACKET.join(s.hist))] * 2  # as the bridges and DreamPi do
        return out

    def stream(self, i, pay):
        """Modem bytes from side i -> [(side, bytes for it)]."""
        me = self.s[i]
        if me.raw:
            return [(1 - i, pay)]
        me.buf += pay
        if not me.ppp and b'\x7e' not in me.buf:  # another program, that needs no waiting side
            pay, me.buf = me.buf, b''
            return [(1 - i, pay)]
        out = []
        while me.buf:
            if me.buf[0] != 0x7e and (me.buf[:2] == b'aa' or len(me.buf) > 3500):  # the game took over from PPP
                me.raw = True
                log(f'TWO CALLERS {self.addrs[i][0]}: the race program took over')
                out.append((1 - i, me.buf))
                me.buf = b''
                break
            f, sep, rest = me.buf.partition(b'\x7e')
            if not sep:
                break
            me.buf = rest
            if f:
                p = unstuff(f)
                if len(p) > 4 and fcs16(p) == 0xf0b8:
                    me.ppp = True
                    out += [(to, stuff(x)) for to, x in self.frame(i, p[:-2])]
        return out

    def frame(self, i, p):
        """A PPP frame from side i -> [(side, frame for it)]."""
        me, you = self.s[i], self.s[1 - i]
        h = 2 if p[:2] == b'\xff\x03' else 0
        h += 1 if p[h] & 1 else 2
        proto = p[:h]
        body = p[h:]
        if proto[-2:] == b'\x80\x21' and body:  # IPCP: the address each asks for, or acknowledges to the other
            a, b = (CALLER, WAITER) if body[0] == 1 else (WAITER, CALLER)
            return [(1 - i, proto + body.replace(b'\x03\x06' + a, b'\x03\x06' + b))]
        if proto[-1:] != b'\x21' or proto[-2:-1] in (b'\x80', b'\xc0') or body[:1] != b'\x45' or body[9:10] != b'\x06':
            return [(1 - i, p)]
        body = body[:struct.unpack('>H', body[2:4])[0]]
        if len(body) < 40:
            return []  # not a whole TCP segment
        sp, dp, seq, ack = struct.unpack('>HHII', body[20:32])
        syn = body[33] & 0x12 == 2
        if syn and not self.x[i]:
            self.x[i] = Exchange(body)
            for k in (0, 1):
                if self.x[k]:
                    self.x[k].peer = self.x[1 - k]
        if not self.x[i]:
            return []  # no connection yet
        if self.x[i].port == sp:
            return [(i, b'\x21' + p) for p in self.x[i].input(body[20:])]
        if syn:
            again = sp == me.port and not me.calling  # its answer got lost
            if not again:
                me.port, me.syn, me.calling = sp, body, True
                if not you.calling:
                    return []  # until the other calls too
                me.calling = you.calling = False
                log(f'TWO CALLERS {self.addrs[0][0]} <-> {self.addrs[1][0]}: connected')
            # each SYN becomes the answer to the other's
            return [(k, proto + self.tcp(self.s[1 - k].syn, self.s[k].port,
                     struct.unpack('>I', self.s[k].syn[24:28])[0] + 1, 0x12)) for k in ((i,) if again else (0, 1))]
        return [(1 - i, proto + self.tcp(body, you.port, ack, body[33]))]

    def tcp(self, ip, dport, ack, flags):
        """ip, sent by a caller to port 3000, as coming from the waiter's port 3000."""
        t = bytearray(ip[20:])
        t[0:4] = struct.pack('>HH', struct.unpack('>H', ip[22:24])[0], dport)
        t[8:12] = struct.pack('>I', ack & 0xffffffff)
        t[13] = flags
        t[16:18] = b'\0\0'
        t[16:18] = struct.pack('>H', csum(WAITER + CALLER + struct.pack('>HH', 6, len(t)) + t))
        h = bytearray(ip[:20])
        h[10:12], h[12:16], h[16:20] = b'\0\0', WAITER, CALLER
        h[10:12] = struct.pack('>H', csum(bytes(h)))
        return bytes(h + t)


def relay(sock, hub):
    """The game relay: HELLO <token> pairs the two calls of a game, then each datagram goes to the other side."""
    while True:
        try:
            data, addr = sock.recvfrom(2048)
            if data.startswith(b'HELLO '):
                token = data[6:].decode('ascii', 'replace').strip()
                if hub.hello(token, addr):
                    sock.sendto(b'MATCH CALL' if hub.is_caller(addr) else b'MATCH', addr)
                else:
                    for host in hub.to_ring(token):
                        threading.Thread(target=ring, args=(hub, token, host, ('127.0.0.1', sock.getsockname()[1])),
                                         daemon=True).start()
                continue
            to = hub.relay_to(addr, len(data))
            two = to and hub.two_callers(addr)
            if two:
                try:
                    out = two.feed(addr, data)
                except Exception as e:  # what a player sends must not end the other games
                    log(f'TWO CALLERS {addr[0]}: {type(e).__name__}, call ended')
                    hub.end_call('%s:%d' % addr)
                    continue
                for dest, d in out:
                    sock.sendto(d, dest)
            elif to:
                sock.sendto(data, to)
        except OSError:  # one datagram that can't be sent must not end every game
            if sock.fileno() < 0:
                return  # closed


def start(ip, http_port, irc_port, hub, host='0.0.0.0', relay_port=20000):
    """Starts the servers in background threads; returns (web, irc, relay socket) (port 0 picks a free port)."""
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    socketserver.ThreadingTCPServer.daemon_threads = True
    irc = socketserver.ThreadingTCPServer((host, irc_port), Client)
    irc.hub = hub
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, 184)  # DSCP EF, as the players send
    udp.bind((host, relay_port))
    web = Web((host, http_port), web_handler(ip, irc.server_address[1], hub, udp.getsockname()[1]))
    for s in (irc, web):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    threading.Thread(target=relay, args=(udp, hub), daemon=True).start()
    return web, irc, udp


def main():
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
