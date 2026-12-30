"""Two players who both pressed Dial: the zone plays the waiting side for each. Experimental, and Daytona only."""
import struct
import time

from .log import log
from .ppp import CALLER, WAITER, csum, fcs16, ip_packet, stuff, unstuff, words
from .rules import TWO_CALLERS_GAME

## NetLink Revival datagram: bytes, DATA, number; newest first, with PACKET between.
DATA = b'<dataSplit>'
## See DATA.
PACKET = b'<packetSplit>'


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
        """@param syn the IP packet that opens the caller's connection"""
        ## the caller's
        self.port = struct.unpack('>H', syn[20:22])[0]
        ## the next byte expected
        self.rcv = struct.unpack('>I', syn[24:28])[0] + 1
        ## the first byte sent and not acknowledged
        self.una = 1000
        ## the next byte to send
        self.nxt = 1000
        ## everything received
        self.got = b''
        ## everything to send
        self.out = b''
        ## how much of out is sent already
        self.sent = 0
        ## when something was sent last
        self.at = 0
        ## whether we closed
        self.fin = False
        ## whether the caller did
        self.closed = False
        ## how far play() is
        self.steps = 0
        ## the other caller's Exchange
        self.peer = None

    def seg(self, flags, data=b'', seq=None):
        """A segment to the caller, as an IP packet."""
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
        """The caller's fields, once all are there, or None."""
        n = struct.unpack('>I', self.got[12:16])[0] if len(self.got) >= 16 else 1 << 20
        return self.got[16:16 + n] if len(self.got) >= 16 + n else None

    def input(self, t):
        """A TCP segment from the caller; returns the packets to answer at once."""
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
        """The packets to send at the time now: what is new, and what got lost."""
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


class Side:
    """What is known of one of the two callers."""
    def __init__(self):
        """Nothing heard yet."""
        ## number of the next datagram from it
        self.rx = 0
        ## and to it
        self.tx = 0
        ## the last chunks sent to it, newest first
        self.hist = []
        ## modem bytes not understood yet
        self.buf = b''
        ## whether a PPP frame came
        self.ppp = False
        ## whether the race program took over
        self.raw = False
        ## its newest SYN: the IP packet
        self.syn = None
        ## that SYN is unanswered
        self.calling = False
        ## of its newest connection
        self.port = 0


class TwoCallers:
    """Joins two players who both pressed Dial. Each game expects the other to wait: at 10.0.0.2, listening on port 3000
    for two connections in turn. The first, an exchange of fixed shape, is answered here for each; the second is one
    connection between the two, each game's SYN answered with the other's. Then the race program drops PPP, and its
    bytes pass untouched. Both games are player 1, so with different course picks each loads its own."""

    def __init__(self, a, b):
        """@param a one caller's UDP address
        @param b the other's
        """
        ## the two sides' addresses
        self.addrs = a, b
        ## what is known of each
        self.s = Side(), Side()
        ## each caller's Exchange
        self.x = [None, None]

    def feed(self, addr, dgram):
        """A datagram from the side addr.
        @param addr which side
        @param dgram the datagram
        @return [(address, datagram to send there)]
        """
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
        """data for the side to, as NetLink Revival datagrams: [(address, datagram)]."""
        s, out = self.s[to], []
        for k in range(0, len(data), 120):
            s.hist = [data[k:k + 120] + DATA + str(s.tx).encode()] + s.hist[:4]
            s.tx += 1
            out += [(self.addrs[to], PACKET.join(s.hist))] * 2  # as the bridges and DreamPi do
        return out

    def stream(self, i, pay):
        """Modem bytes from side i.
        @param i the side
        @param pay the bytes
        @return [(side, bytes for it)]
        """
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
        """A PPP frame from side i.
        @param i the side
        @param p the frame, without its check
        @return [(side, frame for it)]
        """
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
        """ip, sent by a caller to port 3000, as coming from the waiter's port 3000.
        @param ip the packet
        @param dport the other game's port
        @param ack the byte number to acknowledge
        @param flags TCP's
        """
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
