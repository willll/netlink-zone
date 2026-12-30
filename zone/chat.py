"""The chat's rooms and who is in them; irc.py speaks the protocol."""
from collections import Counter


class ChatRooms:
    """Clients, nicknames and rooms. The rooms it starts with are listed even when empty; others live while used.

    A client is anything with ip, peer, nick, since, rooms (its room keys), send(line) and drop().
    """

    def __init__(self, lock, rooms=(), max_clients=200, max_per_ip=4):
        """@param lock shared with the other tables, see State
        @param rooms names of the rooms always listed
        @param max_clients clients at once
        @param max_per_ip clients at once from one address
        """
        ## shared, see State
        self.lock = lock
        ## at once
        self.max_clients = max_clients
        ## at once from one address
        self.max_per_ip = max_per_ip
        ## everybody connected
        self.clients = set()
        ## address -> clients
        self.per_ip = Counter()
        ## nick.lower() -> client, once registered
        self.nicks = {}
        ## keys of the rooms always listed
        self.permanent = {r.lower() for r in rooms}
        ## for who names none
        self.first_room = rooms[0] if rooms else '#lobby'
        ## key: its name in lower case
        self.rooms = {r.lower(): {'name': r, 'members': set(), 'topic': 'NetLink Zone'} for r in rooms}

    def admit(self, c):
        """Takes in client c; False if the chat, or its address, has too many."""
        with self.lock:
            if len(self.clients) >= self.max_clients or self.per_ip[c.ip] >= self.max_per_ip:
                return False
            self.clients.add(c)
            self.per_ip[c.ip] += 1
            return True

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
                peers |= self.in_room(key)
            c.rooms.clear()
            return peers

    def claim_nick(self, c, new):
        """Gives c the nickname new, in place of its old one; False if another client has it."""
        with self.lock:
            if self.nicks.get(new.lower(), c) is not c:
                return False
            if self.nicks.get(c.nick.lower()) is c:
                del self.nicks[c.nick.lower()]
            self.nicks[new.lower()] = c
            return True

    def by_nick(self, nick):
        """The client called nick, or None."""
        with self.lock:
            return self.nicks.get(nick.lower())

    def online(self):
        """How many clients have a nickname."""
        with self.lock:
            return len(self.nicks)

    def listing(self):
        """[(room, members, topic)] in order of name."""
        with self.lock:
            return sorted((r['name'], len(r['members']), r['topic']) for r in self.rooms.values())

    def join(self, c, name):
        """Puts c in the room, new if need be; returns the room's (name, topic)."""
        with self.lock:
            r = self.rooms.setdefault(name.lower(), {'name': name, 'members': set(), 'topic': ''})
            r['members'].add(c)
            return r['name'], r['topic']

    def part(self, c, room):
        """Takes c out of the room."""
        with self.lock:
            self._part(c, room.lower())

    def members(self, room):
        """The clients in the room, as a set of their own."""
        with self.lock:
            return self.in_room(room)

    def topic(self, room):
        """The room's topic, '' if it has none or there is no such room."""
        with self.lock:
            return self.rooms.get(room.lower(), {'topic': ''})['topic']

    def names_of(self, keys):
        """The names, as first written, of those rooms that exist."""
        with self.lock:
            return self.room_names(keys)

    def kick(self, peer):
        """Disconnects the client at peer, "ip:port"; False if there is none."""
        with self.lock:
            c = next((c for c in self.clients if c.peer == peer), None)
        if c:
            c.drop()
        return bool(c)

    @staticmethod
    def announce(members, room, text):
        """The zone says text to these members of the room."""
        for p in members:  # the browser shows PRIVMSG; NOTICE it may not
            p.send(f':Zone!zone@netlink PRIVMSG {room} :{text}')

    # -- lock held

    def in_room(self, room):
        """members(), with the lock held."""
        return set(self.rooms.get(room.lower(), {}).get('members', ()))

    def room_names(self, keys):
        """names_of(), with the lock held."""
        return [self.rooms[k]['name'] for k in list(keys) if k in self.rooms]

    def _part(self, c, key):
        """part(), with the lock held."""
        r = self.rooms[key]
        r['members'].discard(c)
        if not r['members'] and key not in self.permanent:
            del self.rooms[key]

    def nick_at(self, ip):
        """The nickname of a client at ip, or None."""
        return next((c.nick for c in self.nicks.values() if c.ip == ip), None)
