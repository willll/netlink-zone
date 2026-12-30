"""The chat server: as much of IRC (RFC 1459) as the browser on the game discs speaks.

It sends PASS, NICK, USER, waits for the user MODE line, then LIST for the room page, JOIN, NAMES and PRIVMSG.
"""
import queue
import re
import socket
import socketserver
import threading
import time

from .log import log
from .rules import NICK, ROOM

## RFC 1459, CR LF included.
MAX_LINE = 512
## Chat rooms one client may be in.
MAX_ROOMS = 10
## Chat commands a client may send at once.
BURST = 20
## Chat commands per second after that: faster ones wait.
PER_SECOND = 2
## Lines a chat client may be behind on reading before it is dropped.
OUT_LINES = 500
## Seconds of silence before the server pings; as long again without an answer drops the client.
PING_AFTER = 120


class Client(socketserver.BaseRequestHandler):
    """One chat client, by the server's threads: this one reads, another writes. The server's hub has the rooms.

    A do_X method answers the command X; its args are already split, the trailing parameter last.
    """

    def setup(self):
        """Called by the server for a new connection."""
        ## the zone's Hub
        self.hub = self.server.hub
        ## its address
        self.ip = self.client_address[0]
        ## its address and port
        self.peer = '%s:%d' % self.client_address
        ## when it connected
        self.since = time.time()
        ## its nickname, once it has one
        self.nick = '*'
        ## its user name
        self.user = None
        ## whether the login is complete
        self.welcomed = False
        ## lower-case keys of hub.rooms
        self.rooms = set()
        ## the one joined last
        self.room = ''
        ## to send, by its own thread: a client that stops reading stalls only itself
        self.out = queue.Queue(OUT_LINES)
        ## runs handle()
        self.reader = threading.current_thread()
        ## runs write()
        self.writer = threading.Thread(target=self.write, daemon=True)
        self.writer.start()

    def finish(self):
        """Called by the server at the end: sends what is left."""
        try:
            self.out.put(None, timeout=5)
        except queue.Full:
            pass  # stuck: the socket closing ends the writer
        self.writer.join(5)

    def write(self):
        """The writing thread."""
        try:
            while data := self.out.get():
                self.request.sendall(data)
        except OSError:
            self.drop()

    def drop(self):
        """Disconnects the client."""
        try:
            self.request.shutdown(socket.SHUT_RDWR)  # wakes its reader, which cleans up
        except OSError:
            pass  # already closed

    @property
    def prefix(self):
        """How the others see who a line is from."""
        return f':{self.nick}!{self.user or "saturn"}@netlink'

    def send(self, line):
        """Queues a line; a client too far behind on reading is dropped."""
        if self.hub.verbose:
            log(f'IRC {self.peer} < {line}')
        data = line.encode('latin1', 'replace')[:MAX_LINE - 2] + b'\r\n'
        try:  # its own long replies wait for it to read; nobody else does
            self.out.put(data, threading.current_thread() is self.reader, PING_AFTER)
        except queue.Full:
            self.drop()

    def reply(self, num, text):
        """Sends the numbered reply num of the protocol."""
        self.send(f':{self.hub.name} {num} {self.nick} {text}')

    def handle(self):
        """The reading thread: takes the client in, and tells the others when it leaves."""
        hub = self.hub
        if not hub.chat.admit(self):
            log(f'IRC {self.peer} refused: too many connections')
            self.send('ERROR :Too many connections')
            return
        log(f'IRC {self.peer} connected')
        why = 'Connection closed'
        try:
            why = self.serve()
        except (OSError, ValueError):
            pass
        finally:
            for p in hub.chat.leave(self):
                p.send(f'{self.prefix} QUIT :{why}')
            log(f'IRC {self.peer} {self.nick} left: {why}')

    def serve(self):
        """Reads and runs commands until the client is gone; returns why."""
        self.request.settimeout(PING_AFTER)
        buf, pinged = b'', False
        credit, last = BURST, time.monotonic()
        while True:
            try:
                data = self.request.recv(4096)
            except socket.timeout:
                if pinged:
                    return 'Ping timeout'
                pinged = True
                self.send(f'PING :{self.hub.name}')
                continue
            if not data:
                return 'Connection closed'
            pinged = False
            *lines, buf = (buf + data).split(b'\n')
            if len(buf) > MAX_LINE:
                buf = b''  # an overlong line: its tail arrives as one junk command
            for raw in lines:
                now = time.monotonic()
                credit, last = min(BURST, credit + (now - last) * PER_SECOND) - 1, now
                if credit < 0:
                    time.sleep(-credit / PER_SECOND)
                # no stray CR: other clients could take what follows it for a line of its own
                line = raw[:MAX_LINE].translate(None, b'\r\0').decode('latin1')
                if line and self.command(line) == 'quit':
                    return 'Quit'

    def saw(self):
        """Notes that this client did something in its room, for the call it makes after leaving the chat."""
        if self.room in self.rooms:
            self.hub.lobby.chats(self.ip, self.room, self.nick)

    def command(self, line):
        """Runs one line; returns 'quit' if it was the last."""
        if line.startswith(':'):
            line = line.partition(' ')[2]
        head, _, trailing = line.partition(' :')
        cmd, *args = head.split() or ['']
        cmd = cmd.upper()
        if self.hub.verbose or cmd not in ('PRIVMSG', 'NOTICE'):
            # the browser sends its stored login password as PASS: never log it
            log(f'IRC {self.peer} > {"PASS ***" if cmd == "PASS" else line!r}')
        if trailing or ' :' in line:
            args.append(trailing)
        self.saw()
        handler = getattr(self, 'do_' + cmd, None) if cmd.isalpha() else None
        if cmd == 'QUIT':
            self.send(f'ERROR :Closing link ({self.nick})')
            return 'quit'
        if not self.welcomed and cmd not in ('PASS', 'NICK', 'USER', 'PING', 'PONG'):
            self.reply('451', ':You have not registered')
        elif handler:
            handler(args)
        else:
            self.reply('421', f'{cmd} :Unknown command')
        if not self.welcomed and self.user and self.nick != '*':
            self.welcome()

    def welcome(self):
        """What a client gets once it has given its names."""
        self.welcomed = True
        for num, text in (('001', f':Welcome to the NetLink Zone, {self.nick}'),
                          ('002', f':Your host is {self.hub.name}'), ('003', ':This server was created for the Saturn'),
                          ('004', f'{self.hub.name} netlink-zone i nt'),
                          ('375', f':- {self.hub.name} Message of the day -'),
                          ('372', ':- To race, one player presses Dial, the other Wait.'), ('376', ':End of /MOTD command')):
            self.reply(num, text)
        self.send(f':{self.nick} MODE {self.nick} :+i')  # the browser waits for ":%s MODE %s" before going on

    # -- commands

    def do_PASS(self, args):
        """Taken, never kept: the browser sends its stored login password."""
        pass

    def do_NICK(self, args):
        """Takes a nickname, or changes it."""
        if not args:
            return self.reply('431', ':No nickname given')
        new = args[0]
        if not NICK.fullmatch(new):
            return self.reply('432', f'{new} :Erroneous nickname')
        if not self.hub.chat.claim_nick(self, new):
            return self.reply('433', f'{new} :Nickname is already in use')
        old = self.prefix
        self.nick = new
        if self.welcomed:
            peers = {self}
            for key in list(self.rooms):
                peers |= self.hub.chat.members(key)
            for p in peers:
                p.send(f'{old} NICK :{new}')

    def do_USER(self, args):
        """Takes the user name; with the nickname, the login is complete."""
        if self.welcomed:
            return self.reply('462', ':You may not reregister')
        if len(args) < 3:
            return self.reply('461', 'USER :Not enough parameters')
        # a browser with no user name set sends "USER  <ip> <server> :<name>", one parameter short
        name = args[0] if len(args) > 3 else ''
        self.user = re.sub(r'[^A-Za-z0-9_-]', '', name)[:10] or 'saturn'

    def do_PING(self, args):
        """Answers PONG."""
        self.send(f':{self.hub.name} PONG {self.hub.name} :{args[-1] if args else self.hub.name}')

    def do_PONG(self, args):
        """The answer to our PING: any line will do."""
        pass

    def do_LIST(self, args):
        """The rooms."""
        self.reply('321', 'Channel :Users  Name')
        for name, n, topic in self.hub.chat.listing():
            self.reply('322', f'{name} {n} :{topic}')
        self.reply('323', ':End of /LIST')

    def do_JOIN(self, args):
        """Enters rooms; '(null)' is the browser's for the one of the lobby it came from."""
        if not args:
            return self.reply('461', 'JOIN :Not enough parameters')
        for name in args[0].split(','):
            if name == '(null)':  # the browser's link named no room: the lobby page it came from has one
                name = self.hub.lobby.room_of(self.ip)
            if not ROOM.fullmatch(name):
                self.reply('403', f'{name} :No such channel')
                continue
            key = name.lower()
            if key in self.rooms:
                continue
            if len(self.rooms) >= MAX_ROOMS:
                self.reply('405', f'{name} :You have joined too many channels')
                continue
            name, topic = self.hub.chat.join(self, name)
            self.hub.lobby.joined(self.ip, key)
            self.rooms.add(key)
            self.room = key
            self.saw()
            for p in self.hub.chat.members(key):
                p.send(f'{self.prefix} JOIN {name}')  # no ':' before the room: the Saturn's browser reads it so
            self.reply('332', f'{name} :{topic}') if topic else self.reply('331', f'{name} :No topic is set')
            self.do_NAMES([name])

    def do_NAMES(self, args):
        """Who is in a room."""
        if not args or not args[0].strip():  # the browser asks "NAMES " after joining: the rooms it is in
            mine = self.hub.chat.names_of(self.rooms)
            if not mine:
                return self.reply('366', '* :End of /NAMES list')
            args = [','.join(mine)]
        for name in args[0].split(','):
            nicks = ' '.join(sorted(p.nick for p in self.hub.chat.members(name)))
            if nicks:
                self.reply('353', f'= {name} :{nicks}')
            self.reply('366', f'{name} :End of /NAMES list')

    def do_PART(self, args):
        """Leaves rooms."""
        if not args:
            return self.reply('461', 'PART :Not enough parameters')
        for name in args[0].split(','):
            key = name.lower()
            if key not in self.rooms:
                self.reply('442', f'{name} :You\'re not on that channel')
                continue
            for p in self.hub.chat.members(key):
                p.send(f'{self.prefix} PART {name}')
            self.rooms.discard(key)
            self.hub.chat.part(self, key)

    def do_PRIVMSG(self, args, cmd='PRIVMSG'):
        """A message to rooms or players."""
        if len(args) == 1 and len(self.rooms) == 1:  # "PRIVMSG   :hi": the browser's room name is empty
            args = (self.hub.chat.names_of(self.rooms) or list(self.rooms)) + args
        if len(args) < 2 or not args[1]:
            return self.reply('412', ':No text to send')
        for target in list(dict.fromkeys(args[0].split(',')))[:4]:  # not the same one 100 times
            if target[:1] in '#&':
                if target.lower() not in self.rooms:
                    self.reply('404', f'{target} :Cannot send to channel')
                    continue
                dest = self.hub.chat.members(target) - {self}
            else:
                other = self.hub.chat.by_nick(target)
                if not other:
                    self.reply('401', f'{target} :No such nick')
                    continue
                dest = {other}
            for p in dest:
                p.send(f'{self.prefix} {cmd} {target} :{args[1]}')

    def do_NOTICE(self, args):
        """The same, as a notice."""
        self.do_PRIVMSG(args, 'NOTICE')

    def do_MODE(self, args):
        """Reports modes; none can be changed."""
        if not args:
            return self.reply('461', 'MODE :Not enough parameters')
        if args[0][:1] in '#&':
            self.reply('324', f'{args[0]} +nt')
        else:
            self.reply('221', '+i')

    def do_TOPIC(self, args):
        """A room's topic."""
        name = args[0] if args else ''
        topic = self.hub.chat.topic(name)
        self.reply('332', f'{name} :{topic}') if topic else self.reply('331', f'{name} :No topic is set')

    def do_WHO(self, args):
        """Always empty: the browser only waits for its end."""
        self.reply('315', f'{args[0] if args else "*"} :End of /WHO list')
