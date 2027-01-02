"""The web server: the lobby pages, the players' page, and the bridges' question of what a dialed number is."""
import html
import ipaddress
import threading
import urllib.parse
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import pages
from .log import log
from .programs import DIAL_PROGRAM, PROGRAM_TYPE, WAIT_PROGRAM
from .rules import AUTO, DIALED, GAME, KEY

## The pictures the pages show, for browsers without a game's disc: name -> GIF. They are Sega's, so they are not in the
## repository: whoever runs the zone copies them from a disc of theirs.
PICTURES = {p.stem.lower(): p.read_bytes() for p in (Path(__file__).parent.parent / 'pictures').glob('*')
            if p.suffix.lower() == '.gif'}
## Seconds a web client may stay silent.
WEB_TIMEOUT = 30
## Web connections at once, in all.
WEB_MAX = 200
## Web connections at once from one address.
WEB_PER_IP = 16


class Handler(BaseHTTPRequestHandler):
    """What the public web server and the control page share: silent clients end, and answer()."""
    ## One request a connection.
    protocol_version = 'HTTP/1.0'
    ## Seconds a client may stay silent.
    timeout = WEB_TIMEOUT
    ## What the server calls itself.
    server_version = 'NetLinkZone'

    def answer(self, code, kind, body, headers=()):
        """Sends a whole answer.
        @param code the HTTP status
        @param kind the content type
        @param body text or bytes
        @param headers more headers, a dict
        """
        body = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        for k, v in {'Content-Type': kind, 'Content-Length': str(len(body)), **dict(headers)}.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def log_message(self, *args):
        """Nothing: each handler logs what matters itself."""


class Site:
    """What the lobby pages are made from."""

    def __init__(self, ip, irc_port, hub, relay_port):
        """@param ip the server's address for the chat links
        @param irc_port the chat's port
        @param hub the zone's Hub
        @param relay_port the game relay's port, for the bridges
        """
        ## the server's address
        self.ip = ip
        ## the chat's port
        self.irc_port = irc_port
        ## the zone's Hub
        self.hub = hub
        ## the game relay's port
        self.relay_port = relay_port


class Lobby(Handler):
    """One request. The lobby's pages are the page_X methods: each returns (page or None for the lobby, note)."""

    def on_saturn(self):
        """Whether the browser is that of a game's disc."""
        return 'Saturn' in self.headers.get('User-Agent', '')

    def answer(self, code, kind, body, headers=()):
        """Only a Saturn has the pages' pictures, on its disc."""
        if isinstance(body, str) and not self.on_saturn():
            body = pages.elsewhere(body, PICTURES)
        super().answer(code, kind, body, headers)

    def do_GET(self):
        """Finds the page. The games' browser only sends GET, so pages that change something take it too."""
        path, _, query = self.path.partition('?')
        query = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
        if path == '/netlink/players':  # not logged: it reloads every 5 s, and has the player's key
            return self.players(query)
        if 'auto' not in query:  # a page that loads itself again would fill the log
            log(f'HTTP {self.client_address[0]} {self.command} {KEY.sub("...", self.path)!r} Host={self.headers.get("Host")!r} '
                f'UA={self.headers.get("User-Agent")!r}')
        if path.startswith(pages.PICTURES) and path.endswith('.gif') and path[len(pages.PICTURES):-4] in PICTURES:
            return self.answer(200, 'image/gif', PICTURES[path[len(pages.PICTURES):-4]])
        if path == '/netlink/dial':
            return self.dial(self.client_address[0], query)
        if path == '/netlink/login':  # the bridge: a Saturn dialed in, and gave this name
            wrong = self.server.site.hub.lobby.login(self.client_address[0], query.get('name', ''))
            return self.answer(404 if wrong else 200, 'text/plain', '')
        if path in ('/', '/index.html', '/netlink/', '/netlink/index.html', '/netlink/lobby/'):
            hub = self.server.site.hub
            return self.answer(200, 'text/html', pages.games_page([name for name, _, _ in hub.chat.listing()], *hub.doom.status()))
        parts = path.split('/')  # '', 'netlink', 'lobby', game, page
        page = parts[4] if len(parts) == 5 else ''
        if parts[1:3] == ['netlink', 'lobby'] and len(parts) in (4, 5) and GAME.fullmatch(parts[3]) and \
                page in ('', 'index.html', *self.PAGES):
            return self.lobby(self.client_address[0], parts[3], page, query)
        self.answer(404, 'text/html', pages.PAGE.format(title='Not found', body='<P>No such page on the NetLink Zone.</P>'))

    ## HEAD: answer() leaves the page out.
    do_HEAD = do_GET

    def do_POST(self):
        """Picks an opponent on the players' page; anywhere else, the same as GET."""
        path, _, query = self.path.partition('?')
        query = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
        hub, key = self.server.site.hub, query.get('key', '')
        if path != '/netlink/players' or not hub.players.seen(key, query.get('name', ''), self.client_address[0]):
            return self.do_GET()
        hub.players.pick(key, query.get('pick', ''))
        self.answer(303, 'text/plain', '', {'Location': '?key=' + key})  # a reload must not pick again

    def lobby(self, client, game, page, query):
        """A page of game's lobby, for the player at the address client."""
        site, hub = self.server.site, self.server.site.hub
        # a page that loads itself again is no visit: that would end the rematches
        note = '' if 'auto' in query else hub.lobby.visit(client, game, query.get('n', '') if page == 'name' else None)
        body, wrong = self.PAGES.get(page, Lobby.page_lobby)(self, client, game, query)
        if isinstance(body, bytes):
            return self.answer(200, PROGRAM_TYPE, body)
        self.answer(200, 'text/html', body or pages.lobby_page(
            game, site.ip, site.irc_port, hub.chat.online(), hub.lobby.open_games(game, client), wrong or note,
            hub.lobby.name_of(client)))

    def page_lobby(self, client, game, query):
        """The lobby itself."""
        return None, ''

    def page_name(self, client, game, query):
        """The form for a name; once it is sent, the lobby."""
        return None if 'n' in query else pages.name_page(game, self.server.site.hub.lobby.name_of(client)), ''

    def page_quick(self, client, game, query):
        """The first game to join, or else a new one."""
        hub = self.server.site.hub
        gid, state, own = hub.lobby.quick(client, game)
        if own:
            hub.lobby.expect(client, gid)
            text = {'waits': 'Your opponent is there, and waits for your call.', 'calls': 'Your opponent calls: you wait.',
                    '': 'Your game is open: give its ID to your opponent.'}[state]
            return pages.game_page(game, gid, text, state), ''
        return self.page_join(client, game, {'id': gid}) if gid else self.page_create(client, game, query)

    def page_test(self, client, game, query):
        """Every chat link format."""
        return pages.test_page(game, self.server.site.ip, self.server.site.irc_port), ''

    def page_create(self, client, game, query):
        """Opens a game, for a Saturn: nobody could play one that a PC or a search engine opened."""
        if not self.on_saturn():
            return None, 'You are not on a Saturn, so no game was opened. On a Saturn, this opens one for you.'
        hub = self.server.site.hub
        gid = hub.lobby.create_game(client, game)
        if not gid:
            return None, 'Too many open games: join one, or try again later.'
        hub.lobby.expect(client, gid)
        log(f'GAME {client} opened {game} game {gid}')
        return pages.game_page(game, gid, 'Your game is open: give its ID to your opponent.'), ''

    def page_join(self, client, game, query):
        """The page of somebody's open game."""
        hub = self.server.site.hub
        gid = query.get('id', '')
        one = next((o for o in hub.lobby.open_games(game, client) if o[0] == gid), None)
        if not one:
            return None, 'That game is gone, or another player took it.'
        hub.lobby.expect(client, gid)
        how = {'waits': ', who waits for your call', 'calls': ', who calls: you wait', '': ''}[one[2]]
        return pages.game_page(game, gid, f'You play {html.escape(one[1])}{how}.', one[2]), ''

    def page_wait(self, client, game, query, waits=True):
        """The Wait program, for the game ?id= or whoever calls."""
        hub = self.server.site.hub
        gid = query.get('id', '')
        if gid and not hub.lobby.take(client, game, gid):
            return None, 'Another player just took that game. Pick another one.'
        hub.lobby.wait(client, game, waits, gid)
        return WAIT_PROGRAM if waits else DIAL_PROGRAM, ''

    def page_dial(self, client, game, query):
        """The Dial program, likewise."""
        return self.page_wait(client, game, query, False)

    ## The lobby's pages by the last part of their path.
    PAGES = {'test.html': page_test, 'create': page_create, 'join': page_join, 'wait': page_wait, 'dial': page_dial,
             'name': page_name, 'quick': page_quick}

    def players(self, query):
        """The lobby of the discs that take any name."""
        hub = self.server.site.hub
        key = query.get('key', '')
        if not hub.players.seen(key, query.get('name', ''), self.client_address[0]):
            key = ''
        self.answer(200, 'text/html; charset=utf-8', pages.players_page(hub.players.rows(key), key),
                    {'Cache-Control': 'no-store', 'X-Frame-Options': 'DENY', 'Referrer-Policy': 'no-referrer'})

    def dial(self, client, query):
        """The modem side asks what a call to ?number= is. An emulator's helper on this host names its
        player with ?ip=."""
        hub = self.server.site.hub
        player = query.get('ip', client) if ipaddress.ip_address(client).is_loopback else client
        number, key = query.get('number', ''), query.get('key', '')
        if not (AUTO.fullmatch(number) and hub.players.seen(key, query.get('name', ''), player)):
            key = ''
        token = hub.matchmaker.dial(player, number, key) if DIALED.fullmatch(number) else None
        log(f'CALL {player} dials {number!r}: {"game" if token else "not a game"}')
        if not token:
            return self.answer(404, 'text/plain', '')
        self.answer(200, 'text/plain', f'relay {self.server.site.relay_port} {token}{" ring" if hub.matchmaker.waits(token) else ""}')


class Web(ThreadingHTTPServer):
    """One thread per connection, up to WEB_MAX in all and WEB_PER_IP per address; more are closed at once."""
    ## A connection does not keep the program from ending.
    daemon_threads = True
    ## Connections waiting to be taken.
    request_queue_size = 64

    def __init__(self, address, handler, site):
        """@param address (host, port) to listen on
        @param handler the class that answers, a Handler
        @param site what that class needs
        """
        ## for the handler
        self.site = site
        ## address -> connections right now
        self.busy = Counter()
        ## over busy
        self.busy_lock = threading.Lock()
        super().__init__(address, handler)

    def verify_request(self, request, addr):
        """Called by the server: False closes the connection."""
        with self.busy_lock:
            if self.busy[addr[0]] >= WEB_PER_IP or sum(self.busy.values()) >= WEB_MAX:
                return False
            self.busy[addr[0]] += 1
            return True

    def connections(self):
        """{address: connections right now}"""
        with self.busy_lock:
            return dict(self.busy)

    def process_request_thread(self, request, addr):
        """Called by the server, on the connection's own thread."""
        try:
            super().process_request_thread(request, addr)
        finally:
            with self.busy_lock:
                self.busy[addr[0]] -= 1
                if not self.busy[addr[0]]:
                    del self.busy[addr[0]]
