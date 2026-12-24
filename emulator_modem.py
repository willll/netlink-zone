#!/usr/bin/env python3
"""The far end of an emulated Saturn's modem: what ESP-SaturnModem-bridge is for a real Saturn.

The emulator's NetLink modem connects here over TCP for every call (Kronos: cartridge Netlink, modem IP
127.0.0.1, port 2323). Each call asks NetLink Zone whether its player joined a race:
- a race: the call becomes a NetLink game tunnel, the NetLink Revival protocol the bridge and DreamPi use
  (TCP 65432 "readyip"/"g2gip", then the modem bytes over UDP 20001/20002);
- otherwise: an internet call, PPP served by pppd.
When its player opened a race (the game waits for a call), the helper waits for the opponent's call, then
rings the emulator: it connects to the emulator's answering port (Kronos: the modem port + 1 when this
helper holds the modem port), and the game answers.

Run by emulator_ppp.sh, as root for pppd. Standard library only.
"""
import argparse
import select
import socket
import subprocess
import threading
import time
import urllib.request

DATA_SPLIT, PACKET_SPLIT = b'<dataSplit>', b'<packetSplit>'
PAYLOAD = 128  # bytes per chunk, as the bridge: keeps a 5-chunk packet under netlink.py's 1024-byte reads
GAME_PORT = 65432


def log(msg):
    print(time.strftime('%H:%M:%S'), 'emulator_modem:', msg, flush=True)


class Packer:
    """netlink.py's sender: each packet repeats the 4 chunks before it, newest first, so a lost one is replayed."""

    def __init__(self):
        self.msgs, self.seq = [], 0

    def pack(self, data):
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


def wait_opponent(modem, timeout=120, still_open=None):
    """Waits for the caller's "readyip" on TCP 65432; returns its UDP address, or None. modem: the call to
    watch for a hang-up, or None when the game waits on its own; then still_open() says, every 5 s, whether to
    keep waiting, instead of the timeout."""
    with socket.create_server(('', GAME_PORT)) as srv:
        end = time.time() + timeout
        checked = time.time()
        while still_open or time.time() < end:
            if modem and hung_up(modem):
                return None
            if still_open and time.time() - checked >= 5:
                checked = time.time()
                if not still_open():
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


def exchange(modem, peer, port):
    """netlink.py sender/listener: modem bytes <-> UDP until either side goes away."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
        u.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, 184)  # DSCP EF, like netlink.py
        u.bind(('', port))
        u.sendto(b'OPEN_SHIRO', peer)  # opens our NAT towards the opponent
        packer, next_seq = Packer(), 0
        last_ping = last_heard = time.time()
        while True:
            r, _, _ = select.select([modem, u], [], [], 0.2)
            if modem in r:
                data = modem.recv(4096)
                if not data:
                    return 'hung up'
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
                        out, next_seq = unpack(pkt, next_seq)
                        modem.sendall(out)
            if time.time() - last_ping >= 1:
                u.sendto(b'PING_SHIRO', peer)
                last_ping = time.time()
            if time.time() - last_heard > 30:
                return 'opponent silent for 30 s'


def race(modem, code):
    """Plays the race call the zone gave: "0" waits for the opponent, "#a*b*c*d#" calls it."""
    if code == '0':
        log('race: waiting up to 2 min for the opponent on TCP 65432')
        peer, port = wait_opponent(modem), 20001
        if peer:
            modem.sendall(b'RING\r\nCONNECT\r\n')  # what netlink.py tells the waiting Saturn
    else:
        host = '.'.join(code.strip('#').split('*'))
        log(f'race: calling {host}')
        peer, port = call_opponent(modem, host), 20002
    if not peer:
        log('race: no opponent')
        return
    log(f'race: playing with {peer[0]}')
    log(f'race ended: {exchange(modem, peer, port)}')


def host(a):
    """While no call is up the game may be waiting for one: asks the zone every 2 s whether its player opened a
    race, waits for the opponent, then rings the emulator and tunnels the call."""
    while True:
        time.sleep(2)
        if ask_zone(a.zone, a.peer, 'wait') != '0':
            continue
        try:
            log('race: your player waits; waiting for the opponent on TCP 65432 while the race is open')
            peer = wait_opponent(None, still_open=lambda: ask_zone(a.zone, a.peer, 'wait') == '0')
            if not peer:
                log('race: closed with no opponent')
                continue
            ask_zone(a.zone, a.peer, 'done')
            log(f'race: {peer[0]} calls, ringing the emulator on 127.0.0.1:{a.answer_port}')
            with socket.create_connection(('127.0.0.1', a.answer_port), timeout=5) as game:
                game.settimeout(None)
                log(f'race ended: {exchange(game, peer, 20001)}')
        except OSError as e:
            log(f'race ended: {e}')


def ask_zone(zone, player, what='dial'):
    try:
        with urllib.request.urlopen(f'{zone}/netlink/{what}?ip={player}', timeout=3) as f:
            return f.read().decode().strip()
    except (OSError, ValueError):  # 404: no race; the zone is down; a bad --zone
        return None


def serve(modem, a):
    code = ask_zone(a.zone, a.peer)
    if code == '0' or (code or '').startswith('#'):
        race(modem, code)
    else:
        log('internet call: PPP')
        subprocess.run(['pppd', 'notty', 'nodetach', 'local', 'noauth', f'{a.local}:{a.peer}', 'ms-dns', a.local,
                        'nodefaultroute', 'noccp', 'novj', 'logfd', '2'], stdin=modem, stdout=modem)
        log('internet call ended')


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--port', type=int, default=2323, help="the emulator's modem port")
    p.add_argument('--zone', default='http://127.0.0.1:8080', help='NetLink Zone web address')
    p.add_argument('--local', default='192.168.168.1', help="this PC's PPP address")
    p.add_argument('--peer', default='192.168.168.2', help="the emulated Saturn's PPP address")
    p.add_argument('--answer-port', type=int, help="where the emulator answers calls (default: --port + 1)")
    a = p.parse_args()
    a.answer_port = a.answer_port or a.port + 1
    threading.Thread(target=host, args=(a,), daemon=True).start()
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
