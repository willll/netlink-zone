"""Puts the parts together and starts the servers."""
import socket
import socketserver
import threading

from .control import Desk
from .irc import Client
from .lobby import GameLobby, PlayerLobby
from .matchmaker import Matchmaker
from .relay import Relay
from .tables import State
from .web import Lobby, Site, Web


class Hub:
    """The one place where the parts are chosen. Each server gets the hub, and uses the parts it needs."""

    def __init__(self, rooms=(), name='netlink.zone', max_clients=200, max_per_ip=4, verbose=False):
        """@param rooms chat rooms always listed
        @param name the chat server's
        @param max_clients chat clients at once
        @param max_per_ip chat clients at once from one address
        @param verbose also log chat messages and every line sent
        """
        ## the chat server's
        self.name = name
        ## whether chat messages are logged
        self.verbose = verbose
        ## all tables
        self.state = State(rooms, max_clients, max_per_ip)
        ## the ChatRooms
        self.chat = self.state.chat
        ## the RelayTable
        self.relays = self.state.relays
        ## for the bridges and the relay
        self.matchmaker = Matchmaker(self.state)
        ## for the lobby pages and the chat
        self.lobby = GameLobby(self.state)
        ## for the players' page
        self.players = PlayerLobby(self.state)
        ## the Doom calls, once the relay runs
        self.doom = None
        ## for the control page
        self.desk = Desk(self.state)


def start(ip, http_port, irc_port, hub, host='0.0.0.0', relay_port=20000):
    """Starts the servers in background threads. Port 0 picks a free one.
    @param ip the server's address as players reach it, for the chat links
    @param http_port TCP port of the lobby pages
    @param irc_port TCP port of the chat
    @param hub the zone's Hub
    @param host address to listen on
    @param relay_port UDP port of the game relay
    @return (web server, chat server, relay socket)
    """
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    socketserver.ThreadingTCPServer.daemon_threads = True
    irc = socketserver.ThreadingTCPServer((host, irc_port), Client)
    irc.hub = hub
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, 184)  # DSCP EF, as the players send
    udp.bind((host, relay_port))
    web = Web((host, http_port), Lobby, Site(ip, irc.server_address[1], hub, udp.getsockname()[1]))
    for s in (irc, web):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    relay = Relay(udp, hub.matchmaker, hub.relays)
    hub.doom = relay.doom
    threading.Thread(target=relay.run, daemon=True).start()
    return web, irc, udp
