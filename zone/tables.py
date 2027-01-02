"""What the zone remembers between two requests, and nothing else: matchmaker.py and lobby.py decide with it.

These tables have no lock of their own. Whoever uses them holds State.lock, so a decision over several tables is one step.
"""
import hashlib
import secrets
import threading
import time

from .chat import ChatRooms
from .relays import RelayTable
from .rules import (ANSWER_TIME, AUTO, CALL_WAIT, GAME_OPEN, GAMES_PER_IP, HELLO_LOST, HOLD, MAX_GAMES, MAX_NAMES, NAME,
                    NAME_KEPT, PLAYER_KEPT, PLAYERS_PER_IP, WAIT_AGAIN)


class Visitors:
    """Who loads the lobby pages or chats, by internet address."""

    def __init__(self):
        """Empty."""
        ## address -> (the name it gave in the lobby, time of its last page)
        self.names = {}
        ## address -> (the name its Saturn dialed in with, time)
        self.logins = {}
        ## address -> (room key, nick, time last heard there): who can dial from the chat
        self.chatted = {}
        ## address -> (game of the lobby page it last loaded, time)
        self.last_game = {}

    def prune(self, now, keep):
        """@param now the time
        @param keep addresses whose chat room is not forgotten
        """
        for ip, (_, _, t) in list(self.chatted.items()):
            if now - t > GAME_OPEN and ip not in keep:
                del self.chatted[ip]
        for table in (self.names, self.logins, self.last_game):
            for ip, (_, t) in list(table.items()):
                if now - t > NAME_KEPT:
                    del table[ip]


class Games:
    """Games waiting for their players. A player is who dials, as the zone sees it: its bridge, or an emulator's PPP
    address."""

    def __init__(self):
        """Empty."""
        ## game ID (4 digits) -> {'game', 'nick', 'by': opener, 'at', 'calls': {player: [tokens]},
        # 'held': (player who picked its link, time)}
        self.open = {}
        ## player -> (game ID, time): the game whose page it opened last
        self.pending = {}
        ## address -> time it got the Wait program: its game calls 0 to wait
        self.waiting = {}
        ## player -> (whom it raced last, time): their games' own menus bring them together again
        self.rivals = {}

    @staticmethod
    def free(g, player, now):
        """Whether player may join g: nobody else took it, or picked its link just now."""
        held, since = g.get('held', (player, 0))
        return player in g['calls'] or len(g['calls']) < 2 and (
            player in (g['by'], held) or now - since > HOLD)

    def add(self, ip, game, nick):
        """Opens a game. Past GAMES_PER_IP, it replaces the oldest one ip opened that nobody dialed yet.
        @param ip who opens it
        @param game the lobby's name for it
        @param nick what the others see
        @return (its ID, or None if the zone is full; whether the chat should hear of it)
        """
        mine = [i for i, g in self.open.items() if g['by'] == ip]
        again = len(mine) >= GAMES_PER_IP
        if again:
            old = next((i for i in mine if not self.open[i]['calls']), None)
            if not old:
                return None, False
            del self.open[old]
        if len(self.open) >= MAX_GAMES:
            return None, False
        gid = next(g for g in (str(secrets.randbelow(9000) + 1000) for _ in iter(int, 1)) if g not in self.open)
        self.open[gid] = {'game': game, 'nick': nick, 'by': ip, 'at': time.time(), 'calls': {}}
        return gid, not again  # not announced past the limit: reloading the page must not flood the chat

    def rival(self, player):
        """Whom player raced last, or None."""
        return self.rivals.get(player, (None,))[0]

    def prune(self, now):
        """Forgets what is too old at the time now."""
        for gid, g in list(self.open.items()):
            if now - g['at'] > GAME_OPEN:
                del self.open[gid]
        for p, (gid, t) in list(self.pending.items()):
            if gid not in self.open or now - t > GAME_OPEN:
                del self.pending[p]
        for ip, (_, t) in list(self.rivals.items()):  # shortcut: counted from the race's start, not its end
            if now - t > WAIT_AGAIN:
                del self.rivals[ip]
        for ip, t in list(self.waiting.items()):
            if now - t > WAIT_AGAIN:
                del self.waiting[ip]


class Calls:
    """Calls dialed and not matched yet, by the secret token their modem side got."""

    def __init__(self):
        """Empty."""
        ## token -> {'id': game ID or 000xx, 'player', 'at': last heard, 'addr': its UDP address once it
        # said HELLO, 'since': when it first did, 'waits': its game waits for a ring, 'key': its bridge's, or ''}
        self.tokens = {}

    def add(self, gid, player, now, waits, key=''):
        """A new call.
        @param gid the game's ID, or 000xx
        @param player who dialed
        @param now the time
        @param waits whether its game waits for a ring
        @param key its bridge's, if known
        @return its token
        """
        token = secrets.token_hex(8)
        self.tokens[token] = {'id': gid, 'player': player, 'at': now, 'addr': None, 'since': now, 'waits': waits, 'key': key}
        return token

    @staticmethod
    def on_line(c, now):
        """Whether call c is still there: it says HELLO every second, once its modem has connected."""
        return now - c['at'] <= (HELLO_LOST if c['addr'] else ANSWER_TIME)

    def of_game(self, gid):
        """The tokens of the calls to gid."""
        return [t for t, c in self.tokens.items() if c['id'] == gid]

    def prune(self, now):
        """Forgets the calls nobody has been on for CALL_WAIT at the time now."""
        for t, c in list(self.tokens.items()):
            if now - c['at'] > CALL_WAIT:
                del self.tokens[t]


class Players:
    """Who plays with a disc that takes any name, by their bridge's key, and whom they want to play."""

    def __init__(self):
        """Empty."""
        ## bridge key -> {'id': what the others know it by, 'name', 'pick': id of the only opponent it
        # wants, or '', 'ip', 'at': last page or call}
        self.known = {}

    def add(self, key, name, ip, now):
        """Notes that the bridge with this key called, or loaded its lobby page.
        @param key the bridge's
        @param name what its player wants to be called
        @param ip its address
        @param now the time
        @return False if the zone is full
        """
        if key not in self.known:
            mine = [k for k, p in self.known.items() if p['ip'] == ip]
            if len(mine) >= PLAYERS_PER_IP:
                del self.known[min(mine, key=lambda k: self.known[k]['at'])]
            if len(self.known) >= MAX_NAMES:
                return False
            self.known[key] = {'id': hashlib.sha256(key.encode()).hexdigest()[:12], 'name': 'Player', 'pick': '', 'ip': ip}
        self.known[key]['at'] = now
        if NAME.fullmatch(name):
            self.known[key]['name'] = name
        return True

    def agree(self, c, o):
        """Whether two calls may meet: neither player picked somebody else."""
        if c['key'] and c['key'] == o['key']:
            return False  # the same Saturn, dialing again
        a, b = self.known.get(c['key'], {}), self.known.get(o['key'], {})
        return a.get('pick', '') in ('', b.get('id')) and b.get('pick', '') in ('', a.get('id'))

    def claimed(self, c, o, calls, now):
        """Whether c or o, meeting by chance, is to be left to another caller of the game, who picked it. For ANSWER_TIME
        at most: that caller's modem may never connect.
        @param c a call
        @param o the call it would meet
        @param calls every call on the line
        @param now the time
        """
        ids = [self.known.get(x['key'], {'id': None})['id'] for x in (c, o)]
        if any(self.known.get(x['key'], {}).get('pick') for x in (c, o)):
            return False
        return any(self.known.get(p['key'], {'pick': None})['pick'] == i and now - x['since'] <= ANSWER_TIME and
                   Calls.on_line(p, now) for x, i in zip((c, o), ids) if i for p in calls if p['id'] == c['id'])

    def prune(self, now):
        """Forgets who is gone at the time now, and every wish to play them."""
        for k, p in list(self.known.items()):
            if now - p['at'] > PLAYER_KEPT:
                del self.known[k]
        ids = {p['id'] for p in self.known.values()}
        for p in self.known.values():
            if p['pick'] not in ids:  # gone: anyone will do again
                p['pick'] = ''


class State:
    """All tables, and the one lock over them."""

    def __init__(self, rooms=(), max_clients=200, max_per_ip=4):
        """@param rooms chat rooms always listed
        @param max_clients chat clients at once
        @param max_per_ip chat clients at once from one address
        """
        ## over all of them
        self.lock = threading.Lock()
        ## the chat
        self.chat = ChatRooms(self.lock, rooms, max_clients, max_per_ip)
        ## calls being relayed
        self.relays = RelayTable(self.lock)
        ## who loads the lobby pages
        self.visitors = Visitors()
        ## games waiting for players
        self.games = Games()
        ## calls waiting for each other
        self.calls = Calls()
        ## who plays the discs that take any name
        self.players = Players()

    # -- lock held

    def prune(self, now):
        """Drops everything too old at the time now."""
        self.games.prune(now)
        self.calls.prune(now)
        for g in self.games.open.values():  # who has no call left has left the game: its place is free again
            live = {p: [t for t in tokens if t in self.calls.tokens] for p, tokens in g['calls'].items()}
            g['calls'] = {p: tokens for p, tokens in live.items() if tokens}
        self.players.prune(now)
        self.visitors.prune(now, self.games.rivals)
        self.relays.prune(now)

    def nick_of(self, ip):
        """What to call the player at ip: its name in the lobby, or else in the chat."""
        if ip in self.visitors.names:
            return self.visitors.names[ip][0]
        nick = self.visitors.chatted.get(ip, ('', 'a player'))[1]
        return nick if nick != 'a player' else self.chat.nick_at(ip) or nick

    def open_game(self, player, game):
        """Opens a game for player: (its ID, or None if the zone is full; the chat clients to tell)."""
        gid, tell = self.games.add(player, game, self.nick_of(player))
        return gid, self.chat.in_room('#' + game) if tell else ()

    def any_name_calls(self, now):
        """The calls of discs that take any name still on the line: {key, or token for an older bridge: call}."""
        return {c['key'] or t: c for t, c in self.calls.tokens.items() if AUTO.fullmatch(c['id']) and Calls.on_line(c, now)}
