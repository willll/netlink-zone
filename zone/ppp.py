"""The little of PPP, IP and TCP that two games speak with each other before the race."""
import struct

## The addresses the games' PPP gives who calls and who waits.
CALLER, WAITER = bytes([10, 0, 0, 1]), bytes([10, 0, 0, 2])


def _fcs_step(f):
    """One entry of FCS."""
    for _ in range(8):
        f = (f >> 1) ^ 0x8408 if f & 1 else f >> 1
    return f


## fcs16()'s table.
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
    """Big-endian 32-bit numbers."""
    return struct.pack(f'>{len(v)}I', *v)


def ip_packet(dport, seq, ack, flags, data):
    """A TCP segment from the waiter's port 3000 to the caller, as an IP packet.
    @param dport the caller's port
    @param seq the first byte's number
    @param ack the next byte expected
    @param flags TCP's
    @param data the bytes
    """
    t = bytearray(struct.pack('>HHIIBBHHH', 3000, dport, seq, ack, 0x50, flags, 2048, 0, 0) + data)
    t[16:18] = struct.pack('>H', csum(WAITER + CALLER + struct.pack('>HH', 6, len(t)) + t))
    h = bytearray(struct.pack('>BBHHHBBH', 0x45, 0, 20 + len(t), 0, 0, 64, 6, 0) + WAITER + CALLER)
    h[10:12] = struct.pack('>H', csum(bytes(h)))
    return bytes(h + t)
