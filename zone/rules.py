"""What names and numbers may look like, and the fixed limits of the server."""
import re

## Lobby path: `/netlink/lobby/<game>/`
GAME = re.compile(r'[a-z0-9_-]{1,16}')
## A chat nickname.
NICK = re.compile(r'[A-Za-z\[\]\\`_^{|}][A-Za-z0-9\[\]\\`_^{|}-]{0,15}')
## A chat room.
ROOM = re.compile(r'[#&][^\x00\x07\r\n ,:]{1,31}')
## What discs patched by the DreamPi community dial: role, game.
CODE = re.compile(r'#(\d)(\d\d)#', re.A)
## What discs patched to take any name dial (patch/disc): the zone tells who waits and who calls.
AUTO = re.compile(r'000\d\d', re.A)
## What a player may be called in the lobby.
NAME = re.compile(r'[A-Za-z0-9_-]{1,16}')
## A bridge's secret, new at each start: its lobby link and its calls carry it.
KEY = re.compile(r'[0-9a-f]{16}')
## Everything a modem can be asked to dial.
DIALED = re.compile(r'[0-9*#]{0,32}')

## The xx of 000xx.
TITLES = {'81': 'Virtua Fighter Remix', '82': 'Puzzle Bobble 3', '83': 'Daytona USA Circuit Edition',
          '84': 'DecAthlete', '85': 'Virtual On', '86': 'Puyo Puyo Sun', '87': 'Saturn Bomberman',
          '88': 'Sega Rally Championship Plus', '89': "Sega Worldwide Soccer '98", '90': 'Shadows of the Tusk', '91': 'Doom'}
## The US games' names, by their chat room, which is also in their pages' addresses.
ROOM_TITLES = {'daytona': 'Daytona USA: Championship Circuit Edition', 'rally': 'Sega Rally Championship Plus',
               'bomber': 'Saturn Bomberman', 'duke': 'Duke Nukem 3D', 'virtualon': 'Cyber Troopers Virtual-On'}
## Doom's number: the zone itself is the server of its games, see doom.py.
DOOM = '00091'
## Frames from pressing a button until all games use it: hides about 170 ms of delay there and back.
DOOM_DELAY = 6
## Seconds without a datagram that mean a Doom player hung up.
DOOM_LOST = 10

## Seconds after its last page or call that a player of an any-name disc is forgotten.
PLAYER_KEPT = 3600
## Seconds after its last page or call that it is no longer listed.
PLAYER_SEEN = 600
## Players of any-name discs kept per address.
PLAYERS_PER_IP = 8
## Seconds an opened game waits for both players to dial its ID.
GAME_OPEN = 600
## Seconds a dialed call waits on the relay for its opponent.
CALL_WAIT = 120
## Seconds from dialing until the modems are connected and the first HELLO comes.
ANSWER_TIME = 60
## Seconds without a HELLO that mean a waiting call was hung up.
HELLO_LOST = 4
## Seconds without a datagram that end a relayed call.
RELAY_IDLE = 60
## Seconds a game is kept for who picked its Dial or Wait link: the program loads, a digit is typed.
HOLD = 120
## Seconds an address keeps its name after its last page.
NAME_KEPT = 86400
## Names in all.
MAX_NAMES = 5000
## Seconds after its Wait link in which a Saturn's call to 0 means it waits.
WAIT_AGAIN = 3600
## Waiting players one call rings at once.
RING_MAX = 4
## Games waiting for players, in all.
MAX_GAMES = 200
## Games waiting for players, opened from one address.
GAMES_PER_IP = 4
## The lobby whose game waits by its own means on an emulator: a call to 0 from there needs the Wait link.
WAIT_GAME = 'daytona'
## shortcut: the only game whose exchange TwoCallers knows; others need a recording.
TWO_CALLERS_GAME = 'daytona'
