#!/usr/bin/env python3
"""NetLink Zone: a community stand-in for the online lobby of Sega Saturn NetLink games.

The games' browser loads http://www.sega.com/netlink/lobby/<game>/index.html (the ESP-SaturnModem-bridge sends
www.sega.com here when its netlink_zone is set): the path names the game, and any other page gets the list of
lobbies. The chat is an IRC server: PASS/NICK/USER, waits for the user MODE line, LIST for the room page,
JOIN/NAMES, PRIVMSG.

Games: one player opens a game on the lobby page and gets a game ID; both players then start the game's Dial
screen and dial that ID. The modem side (the bridge for a Saturn, emulator_modem.py for an emulator) asks
GET /netlink/dial?number=<what was dialed> what the call is: "relay <UDP port> <token>" for a game, or 404 for an
ordinary call. Each side then sends "HELLO <token>" to the relay port; once both are there the relay answers
"MATCH" and forwards every datagram to the other side. Players never reach each other directly.

    python3 netlink_zone.py --ip <this server's public IPv4>      # HTTP on 80 needs root or CAP_NET_BIND_SERVICE

Standard library only.
"""
import argparse
import html
import ipaddress
import queue
import re
import secrets
import socket
import socketserver
import threading
import time
import urllib.parse
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GAME = re.compile(r'[a-z0-9_-]{1,16}')  # lobby path: /netlink/lobby/<game>/
NICK = re.compile(r'[A-Za-z\[\]\\`_^{|}][A-Za-z0-9\[\]\\`_^{|}-]{0,15}')
ROOM = re.compile(r'[#&][^\x00\x07\r\n ,:]{1,31}')
MAX_LINE = 512  # RFC 1459, CR LF included
GAME_OPEN = 600  # seconds an opened game waits for both players to dial its ID
CALL_WAIT = 120  # seconds a dialed call waits on the relay for its opponent
HELLO_LOST = 4  # seconds without a HELLO that mean a waiting call was hung up
RELAY_IDLE = 60  # seconds without a datagram that end a relayed call
MAX_GAMES, GAMES_PER_IP = 200, 4  # games waiting for players: in all, and opened from one address
WEB_TIMEOUT = 30  # seconds a web client may stay silent
WEB_MAX, WEB_PER_IP = 200, 16  # web connections at once
MAX_ROOMS = 10  # chat rooms one client may be in
BURST, PER_SECOND = 20, 2  # chat commands a client may send at once, then per second: faster ones wait
OUT_LINES = 500  # lines a chat client may be behind on reading before it is dropped
PING_AFTER = 120  # seconds of silence before the server pings; as long again without an answer drops the client

log_lock = threading.Lock()


def log(msg):
    with log_lock:
        print(time.strftime('%Y-%m-%d %H:%M:%S'), msg, flush=True)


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
        self.games = {}  # game ID (4 digits) -> {'game', 'nick', 'by': opener, 'at', 'calls': {player: [tokens]}}
        self.tokens = {}  # relay token -> {'id': game ID, 'player', 'at': last heard, 'addr': its UDP address once
        # it said HELLO, 'since': when it first did}
        self.pairs = {}  # UDP address -> [the other side's address, time of the last datagram]
        self.pending = {}  # player -> (game ID, time): the game whose page it opened last

    # -- games: a player is who dials, as the zone sees it (its bridge, or an emulator's PPP address)

    def nick_of(self, ip):  # lock held
        return next((c.nick for c in self.nicks.values() if c.ip == ip), 'a player')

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

    def expect(self, player, gid):
        """player opened game gid's page: its next game call is that game, whatever the dial box holds."""
        with self.lock:
            self.pending[player] = (gid, time.time())

    def create_game(self, ip, game):
        """A new game ID, 4 digits: short to type on a pad, and no phone number. Returns it, or None if the zone
        is full. Past GAMES_PER_IP, it replaces the oldest game ip opened that nobody dialed yet."""
        with self.lock:
            self._prune(time.time())
            mine = [i for i, g in self.games.items() if g['by'] == ip]
            again = len(mine) >= GAMES_PER_IP
            if again:
                old = next((i for i in mine if not self.games[i]['calls']), None)
                if not old:
                    return None
                del self.games[old]
            if len(self.games) >= MAX_GAMES:
                return None
            gid = next(g for g in (str(secrets.randbelow(9000) + 1000) for _ in iter(int, 1)) if g not in self.games)
            nick = self.nick_of(ip)
            self.games[gid] = {'game': game, 'nick': nick, 'by': ip, 'at': time.time(), 'calls': {}}
            # not announced past the limit: reloading the page must not flood the chat
            members = set() if again else set(self.rooms.get('#' + game, {}).get('members', ()))
        for p in members:  # the browser shows PRIVMSG; NOTICE it may not
            p.send(f':Zone!zone@netlink PRIVMSG #{game} :{nick} opened game {gid}: join it from the lobby page')
        return gid

    def open_games(self, game):
        """Games still waiting for a player: [(id, nick)]."""
        with self.lock:
            self._prune(time.time())
            return [(gid, g['nick']) for gid, g in self.games.items() if g['game'] == game and len(g['calls']) < 2]

    def dial(self, player, number):
        """A call to number: its relay token if number is an open game ID, or anything but a phone number (7 digits
        or more) from a player with a game pending: whatever the game's dial box holds, even nothing or an old
        "#a*b*c*d#" code; else None (an ordinary call: the browser dials its full phone number). The same player
        dialing again is the game redialing, or a second player behind the same address: hello() tells them apart."""
        now = time.time()
        with self.lock:
            self._prune(now)
            phone = number.isdigit() and len(number) >= 7
            if number not in self.games and not phone and player in self.pending:
                number = self.pending[player][0]
            g = self.games.get(number)
            if not g or (len(g['calls']) >= 2 and player not in g['calls']):
                return None
            calls = g['calls'].setdefault(player, [])
            if len(calls) >= 4:
                self.tokens.pop(calls.pop(0), None)
            token = secrets.token_hex(8)
            calls.append(token)
            self.tokens[token] = {'id': number, 'player': player, 'at': now, 'addr': None, 'since': now}
            return token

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
            other = max(live, key=lambda o: o['at'], default=None)
            if not other:
                return None
            self.pairs[addr] = [other['addr'], now]
            self.pairs[other['addr']] = [addr, now]
            for t in [t for t, o in self.tokens.items() if o['id'] == c['id']]:
                self.pending.pop(self.tokens.pop(t)['player'], None)
            self.games.pop(c['id'], None)  # matched: the ID is used up
            log(f'RELAY game {c["id"]}: {addr[0]}:{addr[1]} <-> {other["addr"][0]}:{other["addr"][1]}')
            return other['addr']

    def relay_to(self, addr):
        """Where a datagram from addr goes, or None."""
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
            other = self.pairs.get(p[0])
            if other:
                other[1] = now
            return p[0]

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
        self.nick, self.user, self.welcomed = '*', None, False
        self.rooms = set()  # lower-case keys of hub.rooms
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
                          ('372', ':- Open a game on the lobby page, or join one.'), ('376', ':End of /MOTD command')):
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
        if len(args) < 4:
            return self.reply('461', 'USER :Not enough parameters')
        self.user = re.sub(r'[^A-Za-z0-9_-]', '', args[0])[:10] or 'saturn'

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
                name, topic = r['name'], r['topic']
            self.rooms.add(key)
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


def lobby_page(game, ip, irc_port, players, games=(), note=''):
    url = chat_links(ip, irc_port, game)[0][0]
    waiting = ''.join(f'<LI><A HREF="join?id={i}">Race {html.escape(nick)}</A> (game {i})\n' for i, nick in games)
    waiting = f'<UL>\n{waiting}</UL>' if waiting else '<P>Nobody has opened a game yet.</P>'
    return PAGE.format(title=f'NetLink Zone: {html.escape(game)}', body=f'''{note}
<P>Community NetLink lobby. Open a game and give its ID to your opponent, or join one.</P>
<P><A HREF="create"><FONT SIZE=5>Open a game</FONT></A></P>
{waiting}
<P><A HREF="index.html">Refresh</A></P>
<P><A HREF="{html.escape(url)}"><FONT SIZE=5>Enter the chat</FONT></A> ({players} online)</P>
<P><A HREF="test.html">Chat does not open? Try other link formats</A></P>''')


def game_page(game, gid, text):
    """How to start game gid: both players dial its ID, and the zone puts them together."""
    return PAGE.format(title=f'NetLink Zone: {html.escape(game)}', body=f'''<P>{text}</P>
<P><FONT SIZE=6>Game ID: {gid}</FONT></P>
<P><A HREF="file://xs028000.exe" mpathlaunch="7"><FONT SIZE=5>Start</FONT></A></P>
<P>On the Dial An Opponent screen, press Dial: the NetLink Zone knows your game and puts you and your opponent
together. With an empty box on a Saturn, type any digit but 0 first (the game remembers it). Playing from the
same network as your opponent? Type {gid} instead.</P>''')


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
                    page in (None, '', 'index.html', 'test.html', 'create', 'join'):
                game = parts[3]
                with hub.lock:
                    players = len(hub.nicks)
                    hub.last_game[client] = game  # shortcut: one entry per address, never pruned
                if page == 'test.html':
                    body = test_page(game, ip, irc_port)
                elif page == 'create':
                    gid = hub.create_game(client, game)
                    if gid:
                        hub.expect(client, gid)
                        log(f'GAME {client} opened {game} game {gid}')
                    body = (game_page(game, gid, 'Your game is open: give its ID to your opponent.') if gid else
                            lobby_page(game, ip, irc_port, players, hub.open_games(game),
                                       '<P>Too many open games: join one, or try again later.</P>'))
                elif page == 'join':
                    gid = query.get('id', [''])[0]
                    nick = dict(hub.open_games(game)).get(gid)
                    if nick:
                        hub.expect(client, gid)
                    body = (game_page(game, gid, f'You race {html.escape(nick)}.') if nick else
                            lobby_page(game, ip, irc_port, players, hub.open_games(game), '<P>That game is gone.</P>'))
                else:
                    body = lobby_page(game, ip, irc_port, players, hub.open_games(game))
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
            self.answer(200, 'text/plain', f'relay {relay_port} {token}'.encode())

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


# ---------------------------------------------------------------------------------------------------- main


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(('192.0.2.1', 9))  # sends nothing: only picks the outgoing interface
        return s.getsockname()[0]


def relay(sock, hub):
    """The game relay: HELLO <token> pairs the two calls of a game, then each datagram goes to the other side."""
    while True:
        try:
            data, addr = sock.recvfrom(2048)
            if data.startswith(b'HELLO '):
                if hub.hello(data[6:].decode('ascii', 'replace').strip(), addr):
                    sock.sendto(b'MATCH', addr)
                continue
            to = hub.relay_to(addr)
            if to:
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
    p.add_argument('--rooms', default='#daytona,#segarally,#bomberman', help='rooms always listed, comma separated')
    p.add_argument('--max-clients', type=int, default=200)
    p.add_argument('--max-per-ip', type=int, default=4)
    p.add_argument('--verbose', action='store_true', help='also log chat messages and every line sent')
    a = p.parse_args()
    ip = a.ip or lan_ip()
    rooms = [r for r in a.rooms.split(',') if r]
    bad = [r for r in rooms if not ROOM.fullmatch(r)]
    if bad:
        p.error(f'bad room name(s): {" ".join(bad)}')
    hub = Hub(rooms, max_clients=a.max_clients, max_per_ip=a.max_per_ip, verbose=a.verbose)
    start(ip, a.http_port, a.irc_port, hub, relay_port=a.relay_port)
    log(f'Lobby: http://{ip}:{a.http_port}/netlink/lobby/<game>/index.html   IRC: {ip}:{a.irc_port}   '
        f'game relay: UDP {a.relay_port}')
    site = ip if a.http_port == 80 else f'{ip}:{a.http_port}'
    log(f'Bridge config.json: "netlink_zone": "http://{site}"')
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
