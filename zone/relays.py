"""The calls being relayed: which UDP address talks to which."""
import time

from .rules import RELAY_IDLE


class RelayTable:
    """Pairs of UDP addresses. A call is {'id', 'game', 'at': start, 'bytes': {address: relayed from it}} and, for some,
    'two': its TwoCallers, 'caller': the address told to call, 'keys': the bridges' keys."""

    def __init__(self, lock):
        """@param lock shared with the other tables, see State"""
        ## shared, see State
        self.lock = lock
        ## UDP address -> [the other side's address, time of the last datagram, call]: both sides share
        self.pairs = {}

    def relay_to(self, addr, size=0):
        """Where a datagram of size bytes from addr goes, or None."""
        now = time.time()
        with self.lock:
            p = self.pairs.get(addr)
            if not p:
                return None
            if now - p[1] > RELAY_IDLE:  # both directions idle that long: the call is over
                self.drop(addr)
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

    def is_caller(self, addr):
        """Whether the side addr is to be told to call."""
        with self.lock:
            return addr in self.pairs and self.pairs[addr][2].get('caller') == addr

    def end_call(self, addr):
        """Stops relaying the call with the side addr, "ip:port": both sides then hear nothing and hang up."""
        with self.lock:
            a = next((a for a in self.pairs if '%s:%d' % a == addr), None)
            if a:
                self.drop(a)
            return bool(a)

    # -- lock held

    def connect(self, a, b, call, now):
        """The addresses a and b talk to each other from the time now."""
        self.pairs[a], self.pairs[b] = [b, now, call], [a, now, call]

    def drop(self, addr):
        """Ends the call with the side addr, if there is one."""
        old = self.pairs.pop(addr, None)
        if old:
            self.pairs.pop(old[0], None)

    def calls(self):
        """[(call, time of its last datagram)]"""
        return list({id(p[2]): (p[2], p[1]) for p in self.pairs.values()}.values())

    def prune(self, now):
        """Forgets the calls silent for RELAY_IDLE at the time now."""
        for a, p in list(self.pairs.items()):
            if now - p[1] > RELAY_IDLE:
                del self.pairs[a]
