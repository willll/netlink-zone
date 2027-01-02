"""What the lobby pages do: GameLobby for the games' own browser, PlayerLobby for the discs that take any name."""
import time
from collections import Counter

from .chat import ChatRooms
from .rules import KEY, MAX_NAMES, NAME, PLAYER_SEEN, TITLES
from .tables import Calls


class GameLobby:
    """Names, and games to open, join and take; its players are known by their address."""

    def __init__(self, state):
        """@param state the zone's State"""
        ## the zone's State
        self.state = state

    def visit(self, ip, game, name=None):
        """ip loads a page of game's lobby: it may meet anybody again, not only whom it raced last.
        @param ip the player's address
        @param game the lobby's
        @param name the name it gives now, or None
        @return what is wrong with the name, or ''
        """
        now, s = time.time(), self.state
        names = s.visitors.names
        with s.lock:
            s.prune(now)
            self._leave_rival(ip)
            s.visitors.last_game[ip] = (game, now)
            if name:
                return self._take_name(ip, name, now)
            if ip in names:
                names[ip] = (names[ip][0], now)
        return ''

    def _take_name(self, ip, name, now):
        """Calls ip name, unless it is not allowed or somebody else's: what is wrong, or ''. Lock held."""
        names = self.state.visitors.names
        if not NAME.fullmatch(name):
            return 'Use 1 to 16 letters and digits, no spaces.'
        if any(n.lower() == name.lower() and i != ip for i, (n, _) in names.items()):
            return 'Another player has that name.'
        if ip not in names and len(names) >= MAX_NAMES:
            return 'Too many players, try again later.'
        names[ip] = (name, now)
        for g in self.state.games.open.values():
            if g['by'] == ip:
                g['nick'] = name
        return ''

    def login(self, ip, name):
        """ip's Saturn dialed in under name, from its memory: its name here, unless the player typed another.
        @return what is wrong with the name, or ''
        """
        now, v = time.time(), self.state.visitors
        with self.state.lock:
            self.state.prune(now)
            typed, before = v.names.get(ip, ('',))[0], v.logins.get(ip, ('',))[0]
            if typed and typed != before:
                return ''
            wrong = self._take_name(ip, name, now)
            if not wrong:
                v.logins[ip] = (name, now)
            return wrong

    def name_of(self, ip):
        """The name ip gave in the lobby, or else the one its Saturn gave the chat, from its memory; or ''."""
        with self.state.lock:
            name = self.state.nick_of(ip)
            return '' if name == 'a player' else name

    def quick(self, ip, game):
        """The game ip had better play: its own if somebody is calling there, else another's, who is on the line first.
        @return (its ID or None, 'waits', 'calls' or '' as in open_games(), whether ip opened it itself)
        """
        games = self.open_games(game, ip)
        with self.state.lock:
            own = {i for i, g in self.state.games.open.items() if g['by'] == ip}
            called = {c['id'] for c in self.state.calls.tokens.values() if c['player'] != ip}
        # in this order; an own game without a guest comes last, whatever ip's own last call there did
        best = [(i, state, i in own) for i, _, state, _ in games if i in own and i in called and state] + \
            [(i, state, False) for i, _, state, _ in games if i not in own] + [(i, '', True) for i, *_ in games if i in own]
        return best[0] if best else (None, '', False)

    def room_of(self, ip):
        """The chat room of the lobby ip last looked at."""
        with self.state.lock:
            game = self.state.visitors.last_game.get(ip, ('',))[0]
        return '#' + game if game else self.state.chat.first_room

    def create_game(self, ip, game):
        """A new game ID, 4 digits: short to type on a pad, and no phone number. None if the zone is full."""
        s = self.state
        with s.lock:
            s.prune(time.time())
            nick = s.nick_of(ip)
            gid, members = s.open_game(ip, game)
        ChatRooms.announce(members, '#' + game, f'{nick} opened game {gid}: join it from the lobby page')
        return gid

    def expect(self, player, gid):
        """player opened game gid's page: its next game call is that game, whatever the dial box holds."""
        with self.state.lock:
            self.state.games.pending[player] = (gid, time.time())

    def take(self, player, game, gid):
        """player picks the Dial or Wait link of game gid's page: False if somebody else was faster."""
        now, s = time.time(), self.state
        with s.lock:
            s.prune(now)
            g = s.games.open.get(gid)
            if not g or g['game'] != game or not s.games.free(g, player, now):
                return False
            for other in s.games.open.values():  # one at a time: nobody keeps all the games from the others
                if other.get('held', ('',))[0] == player:
                    del other['held']
            if player != g['by']:
                g['held'] = (player, now)
            s.games.pending[player] = (gid, now)
            return True

    def wait(self, ip, game, waits=True, gid=None):
        """A Saturn gets the Wait program: its game then calls 0 to wait for an opponent. Or the Dial program: it then
        dials any short number, as from the chat.
        @param ip its address
        @param game the lobby it is in
        @param waits which of the two programs
        @param gid the game it took, if any
        """
        now, s = time.time(), self.state
        with s.lock:
            s.prune(now)
            s.games.waiting.pop(ip, None)
            if not gid:
                s.games.pending.pop(ip, None)  # the lobby's own link: whatever game's page ip opened before
            if waits:
                s.games.waiting[ip] = now
            s.visitors.chatted[ip] = ('#' + game, s.nick_of(ip), now)  # as if it had chatted: a caller from the room finds it

    def open_games(self, game, player=None):
        """Games player may join: [(id, nick, 'waits', 'calls' or '' for nobody on the line, minutes there)], who waits
        first."""
        now, s, out = time.time(), self.state, []
        with s.lock:
            s.prune(now)
            for gid, g in s.games.open.items():
                if g['game'] != game or len(g['calls']) >= 2 or not s.games.free(g, player, now):
                    continue
                live = [c for c in s.calls.tokens.values() if c['id'] == gid and Calls.on_line(c, now)]
                state = 'waits' if any(c['waits'] for c in live) else 'calls' if live else ''
                out.append((gid, g['nick'], state, int(now - min((c['since'] for c in live), default=now)) // 60))
        return sorted(out, key=lambda o: ('waits', 'calls', '').index(o[2]))

    def chats(self, ip, room, nick):
        """The client at ip did something in the chat room: remembered, for the call it makes after leaving the chat."""
        with self.state.lock:
            self.state.visitors.chatted[ip] = (room, nick, time.time())

    def joined(self, ip, room):
        """ip joined the chat room: if it opened another game's page before, this room is what it wants now."""
        games = self.state.games
        with self.state.lock:
            g = games.open.get(games.pending.get(ip, ('',))[0])
            if g and '#' + g['game'] != room:
                del games.pending[ip]

    def _leave_rival(self, player):
        """player, and whom it raced last, may meet anybody again. Lock held."""
        rivals = self.state.games.rivals
        rival = rivals.pop(player, ('',))[0]
        if rivals.get(rival, ('',))[0] == player:
            del rivals[rival]


class PlayerLobby:
    """Who plays the discs that take any name, and whom they pick; known by their bridge's key."""

    def __init__(self, state):
        """@param state the zone's State"""
        ## the zone's State
        self.state = state

    def seen(self, key, name, ip):
        """The bridge with this key called, or its lobby page was loaded.
        @param key the bridge's, as it came from outside
        @param name its player's, as it came from outside
        @param ip its address
        @return False if key is none, or the zone is full
        """
        if not KEY.fullmatch(key):
            return False
        now = time.time()
        with self.state.lock:
            self.state.prune(now)
            return self.state.players.add(key, name, ip, now)

    def pick(self, key, who):
        """The player with this key only wants to play the one listed as who, or anyone if ''. False if who is gone."""
        known = self.state.players.known
        with self.state.lock:
            if key not in known or who and who not in {p['id'] for k, p in known.items() if k != key}:
                return False
            known[key]['pick'] = who
            return True

    def rows(self, key=''):
        """Who is there: [{'id', 'name', 'game': title or '', 'state': 'waits', 'plays' or '', 'minutes', 'me', 'mine':
        I picked it, 'wants': it picked me}], who waits first. I: the player with this key."""
        now, s, out = time.time(), self.state, []
        with s.lock:
            s.prune(now)
            line, known = s.any_name_calls(now), s.players.known
            plays = {k: call for call, _ in s.relays.calls() for k in call.get('keys', ()) if k}
            names = Counter(p['name'].lower() for p in known.values())
            me = known.get(key, {})
            for k, p in known.items():
                c, game = line.get(k), plays.get(k)
                if c or game or now - p['at'] <= PLAYER_SEEN:
                    twin = f' ({p["id"][:4]})' if names[p['name'].lower()] > 1 else ''
                    out.append({'id': p['id'], 'name': p['name'] + twin,
                                'state': 'waits' if c else 'plays' if game else '',
                                'game': (c or game or {'id': ''})['id'][3:], 'minutes': int(now - c['since']) // 60 if c else 0,
                                'me': k == key, 'mine': p['id'] == me.get('pick'), 'wants': bool(me) and p['pick'] == me['id']})
            for k, c in line.items():
                if k not in known:  # an older bridge: anyone may meet it, nobody can pick it
                    out.append({'id': '', 'name': 'Someone', 'state': 'waits', 'game': c['id'][3:],
                                'minutes': int(now - c['since']) // 60, 'me': False, 'mine': False, 'wants': False})
        for o in out:
            o['game'] = o['game'] and TITLES.get(o['game'], 'game ' + o['game'])
        return sorted(out, key=lambda o: (('waits', '', 'plays').index(o['state']), -o['minutes'], o['name'].lower()))
