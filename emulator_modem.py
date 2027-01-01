#!/usr/bin/env python3
"""The far end of an emulated Saturn's modem: what ESP-SaturnModem-bridge is for a real Saturn.

The emulator's NetLink modem connects here over TCP for every call (Kronos: cartridge Netlink, modem IP
127.0.0.1, port 2323), and first sends the number dialed: "DIAL <number>\r\n". NetLink Zone says what it is:
- a game ID: a game call, relayed by the zone (UDP "HELLO <token>" to its relay until "MATCH", then the modem
  bytes in the NetLink Revival packet format the bridge and DreamPi use);
- otherwise an internet call, PPP served by pppd, unless the number is one of the bridge's direct game codes:
  "0" waits for an opponent on TCP 65432, "#a*b*c*d#" calls one there (then UDP 20001/20002).

Run by emulator_ppp.sh, as root for pppd. Standard library only.
"""
import argparse
import select
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

## Between a chunk's bytes and its number.
DATA_SPLIT = b'<dataSplit>'
## Between the chunks of a datagram.
PACKET_SPLIT = b'<packetSplit>'
## Bytes per chunk, as the bridge: keeps a 5-chunk packet under netlink.py's 1024-byte reads.
PAYLOAD = 128
## TCP port of a waiting player.
GAME_PORT = 65432


def log(msg):
    """Prints msg with the time."""
    print(time.strftime('%H:%M:%S'), 'emulator_modem:', msg, flush=True)


class Packer:
    """netlink.py's sender: each packet repeats the 4 chunks before it, newest first, so a lost one is replayed."""

    def __init__(self):
        """Nothing sent yet."""
        ## the last chunks, newest first
        self.msgs = []
        ## the next one's number
        self.seq = 0

    def pack(self, data):
        """The datagram for the next chunk, data."""
        self.msgs.insert(0, data + DATA_SPLIT + str(self.seq).encode())
        self.seq += 1
        del self.msgs[5:]
        return PACKET_SPLIT.join(self.msgs)


def unpack(pkt, next_seq):
    """Returns (the chunks not seen yet, in order; the next sequence number). Same recovery as netlink.py:
    replay missed chunks oldest first, else jump to the newest."""
    chunks = []
    for part in pkt.split(PACKET_SPLIT)[:8]:
        data, sep, seq = part.rpartition(DATA_SPLIT)
        if sep and seq.isdigit():
            chunks.append((data, int(seq)))
    out = b''
    while chunks:
        i = next((k for k, (_, q) in enumerate(chunks) if q == next_seq), 0)
        data, q = chunks[i]
        if q < next_seq:
            break
        next_seq, out = q + 1, out + data
        if i == 0:
            break
    return out, next_seq


def hung_up(modem):
    """True once the emulator closed the call. Bytes the game sends before the race starts are dropped."""
    r, _, _ = select.select([modem], [], [], 0)
    return bool(r) and not modem.recv(4096)


def wait_opponent(modem, timeout=120):
    """Waits for the caller's "readyip" on TCP 65432; returns its UDP address, or None."""
    with socket.create_server(('', GAME_PORT)) as srv:
        end = time.time() + timeout
        while time.time() < end:
            if hung_up(modem):
                return None
            r, _, _ = select.select([srv], [], [], 1)
            if not r:
                continue
            c, (host, _) = srv.accept()
            with c:
                c.settimeout(10)
                try:
                    if c.recv(16) == b'readyip':
                        c.sendall(b'g2gip')
                        return host, 20002
                except OSError:
                    pass
    return None


def call_opponent(modem, host):
    """Calls the waiting player at host; returns its UDP address, or None. netlink.py retries for 10 s."""
    for tries in range(5):
        if tries:
            time.sleep(1)
        if hung_up(modem):
            return None
        try:
            with socket.create_connection((host, GAME_PORT), timeout=2) as c:
                c.sendall(b'readyip')
                if c.recv(16) == b'g2gip':
                    return host, 20001
        except OSError:
            pass
    return None


## --trace: a file getting every byte of a race.
TRACE = None


def trace(what, data=b''):
    """Notes what happened, and its bytes, if there is a --trace file."""
    if TRACE:
        TRACE.write(f'{time.time():.3f} {what} {data.hex(" ")}\n')
        TRACE.flush()


def game_socket(port=0):
    """A UDP socket for a game's datagrams."""
    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    u.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, 184)  # DSCP EF, like netlink.py
    u.bind(('', port))
    return u


def exchange(modem, peer, u):
    """netlink.py sender/listener: modem bytes <-> UDP socket u until either side goes away."""
    with u:
        u.sendto(b'OPEN_SHIRO', peer)  # opens our NAT towards the opponent
        packer, next_seq = Packer(), 0
        last_ping = last_heard = time.time()
        while True:
            r, _, _ = select.select([modem, u], [], [], 0.2)
            if modem in r:
                data = modem.recv(4096)
                if not data:
                    return 'hung up'
                trace('emu>', data)
                for i in range(0, len(data), PAYLOAD):
                    pkt = packer.pack(data[i:i + PAYLOAD])
                    u.sendto(pkt, peer)
                    u.sendto(pkt, peer)  # sent twice, like netlink.py
            if u in r:
                pkt, src = u.recvfrom(2048)
                if src[0] == peer[0]:  # not the port: a NAT may change it
                    last_heard = time.time()
                    if pkt == b'PING_SHIRO':
                        u.sendto(b'PONG_SHIRO', peer)
                    elif pkt not in (b'PONG_SHIRO', b'OPEN_SHIRO'):
                        seqs = [int(q) for _, _, q in (c.rpartition(DATA_SPLIT) for c in pkt.split(PACKET_SPLIT))
                                if q.isdigit()]
                        if seqs and min(seqs) > next_seq:  # more lost in a row than a packet replays
                            log(f'race: {min(seqs) - next_seq} chunks from the opponent lost')
                            trace(f'lost {min(seqs) - next_seq}')
                        out, next_seq = unpack(pkt, next_seq)
                        trace('opp>', out)
                        modem.sendall(out)
            if time.time() - last_ping >= 1:
                u.sendto(b'PING_SHIRO', peer)
                last_ping = time.time()
            if time.time() - last_heard > 30:
                return 'opponent silent for 30 s'


def race(modem, code):
    """A direct game call, as the bridge's dial codes: "0" waits for the opponent, "#a*b*c*d#" calls it."""
    if code in ('0', '00'):
        log('direct game: waiting up to 2 min for the opponent on TCP 65432')
        peer, port = wait_opponent(modem), 20001
    else:
        host = '.'.join(code.strip('#').split('*'))
        log(f'direct game: calling {host}')
        peer, port = call_opponent(modem, host), 20002
    if not peer:
        log('direct game: no opponent')
        return
    log(f'direct game: playing with {peer[0]}')
    log(f'game ended: {exchange(modem, peer, game_socket(port))}')


def rung(modem, call):
    """Rings a game that waits on the line, as the bridge: RING, or DIAL for one that is to call. True once it answers ATA."""
    modem.settimeout(5)
    got = b''
    try:
        for _ in range(5):
            modem.sendall(b'\r\nDIAL\r\n' if call else b'\r\nRING\r\n')
            try:
                while b'ata\r' not in got.lower():
                    more = modem.recv(1)
                    if not more:
                        return False
                    got += more
            except socket.timeout:
                continue
            time.sleep(0.5)  # the game starts to listen for CONNECT
            modem.sendall(b'\r\nCONNECT 14400\r\n')
            return True
        return False
    finally:
        modem.settimeout(None)


def relayed(modem, relay, token, ring=False, timeout=120):
    """A game call the zone relays: HELLO every second until the opponent is there too, then the game.
    @param modem the emulator's connection
    @param relay the zone's address and port
    @param token what names the game in HELLO
    @param ring whether the game waits to be rung then
    @param timeout seconds to wait for the opponent"""
    u = game_socket()
    last, end = 0, time.time() + timeout
    log(f'game: waiting for the opponent on the zone relay {relay[0]}:{relay[1]}')
    while time.time() < end:
        if hung_up(modem):
            u.close()
            return log('game: the emulator hung up')
        if time.time() - last >= 1:
            u.sendto(b'HELLO ' + token.encode(), relay)
            last = time.time()
        r, _, _ = select.select([u], [], [], 0.2)
        got = u.recvfrom(2048) if r else None
        if got in ((b'MATCH', relay), (b'MATCH CALL', relay)):
            if ring and not rung(modem, got[0] == b'MATCH CALL'):
                u.close()
                return log('game: no answer to the ring')
            log('game: opponent there, playing')
            return log(f'game ended: {exchange(modem, relay, u)}')
    u.close()
    log('game: no opponent within 2 min')


def read_dial(modem):
    """The "DIAL <number>" line the emulator sends first, or None (an emulator that doesn't)."""
    modem.settimeout(1)
    try:
        head = modem.recv(64, socket.MSG_PEEK)
    except socket.timeout:
        return None
    finally:
        modem.settimeout(None)
    end = head.find(b'\r\n')
    if not head.startswith(b'DIAL ') or end < 0:
        return None
    modem.recv(end + 2)
    return head[5:end].decode('ascii', 'replace')


def ask_zone(zone, player, number):
    """What the zone says of a call to number: "relay <port> <token>", or None (not a game; or no zone)."""
    q = urllib.parse.urlencode({'ip': player, 'number': number})
    try:
        with urllib.request.urlopen(f'{zone}/netlink/dial?{q}', timeout=3) as f:
            return f.read().decode().strip()
    except urllib.error.HTTPError as e:  # 404: not a game
        e.close()
    except (OSError, ValueError):  # the zone is down; a bad --zone
        pass
    return None


def serve(modem, a):
    """Handles one call; a: the options."""
    number = read_dial(modem)
    log(f'call to {number!r}')
    answer = (ask_zone(a.zone, a.peer, number) or '').split() if number is not None else []  # '': empty box
    if answer[3:] in ([], ['ring']) and answer[:1] == ['relay'] and len(answer) > 2 and answer[1].isdigit():
        relayed(modem, (socket.gethostbyname(urllib.parse.urlsplit(a.zone).hostname), int(answer[1])), answer[2],
                len(answer) == 4)
    elif number in ('0', '00') or (number or '').startswith('#') and number.endswith('#') and '*' in number:
        race(modem, number)
    else:
        log('internet call: PPP')
        subprocess.run(['pppd', 'notty', 'nodetach', 'local', 'noauth', f'{a.local}:{a.peer}', 'ms-dns', a.local,
                        'nodefaultroute', 'noccp', 'novj', 'logfd', '2'], stdin=modem, stdout=modem)
        log('internet call ended')


def main():
    """Waits for calls, one at a time."""
    global TRACE
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--port', type=int, default=2323, help="the emulator's modem port")
    p.add_argument('--zone', default='http://127.0.0.1:8080', help='NetLink Zone web address')
    p.add_argument('--local', default='192.168.168.1', help="this PC's PPP address")
    p.add_argument('--peer', default='192.168.168.2', help="the emulated Saturn's PPP address")
    p.add_argument('--trace', help='append every byte of each race to this file, with timestamps')
    a = p.parse_args()
    if a.trace:
        TRACE = open(a.trace, 'a')
    with socket.create_server(('127.0.0.1', a.port)) as srv:
        log(f"waiting for the emulator's modem on 127.0.0.1:{a.port}")
        while True:
            modem, _ = srv.accept()  # one call at a time: the emulator has one modem
            try:  # a call that fails (the emulator closed mid-race...) must not stop the next ones
                with modem:
                    serve(modem, a)
            except OSError as e:
                log(f'call ended: {e}')


if __name__ == '__main__':
    main()
