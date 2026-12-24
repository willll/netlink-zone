#!/bin/sh
# Dial-up for an emulated Saturn: what ESP-SaturnModem-bridge is for a real Saturn, for an emulator's NetLink
# modem that calls over TCP (Kronos: cartridge Netlink, modem IP 127.0.0.1, port 2323). Each call is a NetLink
# Zone race (emulator_modem.py tunnels it to the opponent) or an internet call: PPP, where the Saturn gets
# 192.168.168.2 and www.sega.com points at this PC, whose port 80 goes to the NetLink Zone lobby on $ZONE_HTTP.
# Other names resolve as usual, but there is no NAT: the Saturn reaches this PC, not the internet.
#
#     sudo sh emulator_ppp.sh            # Ctrl-C undoes everything
#
# Needs pppd, dnsmasq, iptables and python3. While it runs, the firewall lets other players reach a race this
# PC waits for: TCP 65432 and UDP 20001-20002. Start it before the emulator: the emulator also listens on its modem
# port for incoming calls, and only says "dialing out only" when this already holds it.
set -eu
PORT=${PORT:-2323}
ZONE_HTTP=${ZONE_HTTP:-8080}
LOCAL=192.168.168.1
PEER=192.168.168.2

[ "$(id -u)" = 0 ] || { echo "run as root: sudo sh $0" >&2; exit 1; }

RULES="INPUT -i ppp+ -j ACCEPT
INPUT -p tcp --dport 65432 -j ACCEPT
INPUT -p udp --dport 20001:20002 -j ACCEPT
nat PREROUTING -i ppp+ -p tcp --dport 80 -j REDIRECT --to-ports $ZONE_HTTP"
rules() {  # rules -I|-D
    echo "$RULES" | while read -r first rest; do
        if [ "$first" = nat ]; then iptables -t nat "$1" $rest; else iptables "$1" "$first" $rest; fi
    done
}
cleanup() {
    trap - EXIT INT TERM
    kill $DNS 2>/dev/null || true
    rules -D 2>/dev/null || true
    echo "emulator_ppp: stopped, firewall rules removed"
}

rules -I
dnsmasq --keep-in-foreground --bind-dynamic --interface='ppp*' --except-interface=lo \
    --address=/www.sega.com/$LOCAL --log-queries --log-facility=- &
DNS=$!
trap cleanup EXIT INT TERM

python3 "$(dirname "$0")/emulator_modem.py" --port "$PORT" --zone "http://127.0.0.1:$ZONE_HTTP" \
    --local $LOCAL --peer $PEER
