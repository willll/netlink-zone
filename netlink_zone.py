#!/usr/bin/env python3
"""NetLink Zone: a community stand-in for the online lobby of Sega Saturn NetLink games.

The games' browser loads http://www.sega.com/netlink/lobby/<game>/index.html (send that name here with a DNS
override, e.g. the ESP-SaturnModem-bridge's dns_override) and chats on an IRC server: PASS/NICK/USER, waits
for the user MODE line, LIST for the room page, JOIN/NAMES, PRIVMSG. Players then race with a direct modem call
(the page's Dial / Wait links), which the bridge tunnels.

    python3 netlink_zone.py --ip <this server's public IPv4>      # HTTP on 80 needs root or CAP_NET_BIND_SERVICE

Standard library only.
"""
import argparse
import html
import re
import socket
import socketserver
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GAME = re.compile(r'[a-z0-9_-]{1,16}')  # lobby path: /netlink/lobby/<game>/
NICK = re.compile(r'[A-Za-z\[\]\\`_^{|}][A-Za-z0-9\[\]\\`_^{|}-]{0,15}')
ROOM = re.compile(r'[#&][^\x00\x07\r\n ,:]{1,31}')
MAX_LINE = 512  # RFC 1459, CR LF included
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
        self.rooms = {r.lower(): {'name': r, 'members': set(), 'topic': 'NetLink Zone'} for r in rooms}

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
        self.wlock = threading.Lock()

    @property
    def prefix(self):
        return f':{self.nick}!{self.user or "saturn"}@netlink'

    def send(self, line):
        if self.hub.verbose:
            log(f'IRC {self.peer} < {line}')
        data = line.encode('latin1', 'replace')[:MAX_LINE - 2] + b'\r\n'
        try:
            with self.wlock:  # shortcut: a client that stops reading stalls whoever writes to it for up to PING_AFTER
                self.request.sendall(data)
        except OSError:
            self.request.close()  # its reader sees the socket closed and cleans up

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
                line = raw[:MAX_LINE].rstrip(b'\r').decode('latin1')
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
                          ('372', ':- Agree on who dials and who waits, then race.'), ('376', ':End of /MOTD command')):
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
            if not ROOM.fullmatch(name):
                self.reply('403', f'{name} :No such channel')
                continue
            key = name.lower()
            if key in self.rooms:
                continue
            with self.hub.lock:
                r = self.hub.rooms.setdefault(key, {'name': name, 'members': set(), 'topic': ''})
                r['members'].add(self)
                name, topic = r['name'], r['topic']
            self.rooms.add(key)
            for p in self.hub.members(key):
                p.send(f'{self.prefix} JOIN :{name}')
            self.reply('332', f'{name} :{topic}') if topic else self.reply('331', f'{name} :No topic is set')
            self.do_NAMES([name])

    def do_NAMES(self, args):
        for name in (args[0].split(',') if args else []):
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
        if len(args) < 2 or not args[1]:
            return self.reply('412', ':No text to send')
        for target in args[0].split(','):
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


def lobby_page(game, ip, irc_port, players):
    url = chat_links(ip, irc_port, game)[0][0]
    return PAGE.format(title=f'NetLink Zone: {html.escape(game)}', body=f'''
<P>Community NetLink lobby. Chat to find an opponent, agree who dials and who waits, then race.</P>
<P><A HREF="{html.escape(url)}"><FONT SIZE=5>Enter the chat</FONT></A> ({players} online)</P>
<P><A HREF="test.html">Chat does not open? Try other link formats</A></P>''')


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


def web_handler(ip, irc_port, hub):
    class Lobby(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.0'
        server_version = 'NetLinkZone'

        def do_GET(self):
            log(f'HTTP {self.client_address[0]} {self.command} {self.path!r} Host={self.headers.get("Host")!r} '
                f'UA={self.headers.get("User-Agent")!r}')
            parts = self.path.split('?')[0].split('/')  # '', 'netlink', 'lobby', game, page
            page = parts[4] if len(parts) == 5 else None
            if parts[1:3] == ['netlink', 'lobby'] and len(parts) in (4, 5) and GAME.fullmatch(parts[3]) and \
                    page in (None, '', 'index.html', 'test.html'):
                game = parts[3]
                with hub.lock:
                    players = len(hub.nicks)
                body = (test_page(game, ip, irc_port) if page == 'test.html' else
                        lobby_page(game, ip, irc_port, players)).encode()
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

        def log_message(self, *args):  # logged in do_GET
            pass

    return Lobby


# ---------------------------------------------------------------------------------------------------- main


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(('192.0.2.1', 9))  # sends nothing: only picks the outgoing interface
        return s.getsockname()[0]


def start(ip, http_port, irc_port, hub, host='0.0.0.0'):
    """Starts both servers in background threads; returns them (port 0 picks a free port)."""
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    socketserver.ThreadingTCPServer.daemon_threads = True
    irc = socketserver.ThreadingTCPServer((host, irc_port), Client)
    irc.hub = hub
    web = ThreadingHTTPServer((host, http_port), web_handler(ip, irc.server_address[1], hub))
    web.daemon_threads = True
    for s in (irc, web):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    return web, irc


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--ip', help="this server's IPv4 address as the Saturn reaches it (default: the LAN address)")
    p.add_argument('--http-port', type=int, default=80)
    p.add_argument('--irc-port', type=int, default=6667)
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
    web, irc = start(ip, a.http_port, a.irc_port, hub)
    log(f'Lobby: http://{ip}:{a.http_port}/netlink/lobby/<game>/index.html   IRC: {ip}:{a.irc_port}')
    log(f'Bridge config.json: "dns_override": ["www.sega.com={ip}"]')
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
