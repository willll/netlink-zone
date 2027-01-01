"""The HTML of the lobbies. Everything a player typed goes through html.escape()."""
import html
import re

from .rules import DOOM, ROOM_TITLES, TITLES


## Where the zone has the pictures for browsers without the disc.
PICTURES = '/netlink/pictures/'
## How to make the Doom disc.
DOOM_GUIDE = 'https://github.com/willll/netlink-zone/blob/main/docs/doom.md'
## How to make the SegaNet discs: {title: address}.
SEGANET_GUIDES = {t: 'https://github.com/willll/netlink-zone/blob/main/docs/seganet/'
                  + re.sub('[^a-z0-9]+', '-', t.lower()) + '.md' for n, t in TITLES.items() if n != DOOM[3:]}


def title(game):
    """A game's full name, or its name in the path if the zone does not know it."""
    return html.escape(ROOM_TITLES.get(game, game))


def chat_links(ip, irc_port, game):
    """Ways a lobby page might have started the chat; the browser accepts one of them (to be found with the
    test page). `pwchat://<room>` is what the browser itself links to on its room list page."""
    room = '#' + game
    return [
        (f'pwchat://{ip}:{irc_port}', 'server:port'),
        (f'pwchat://{ip}:{irc_port}/{room}', 'server:port/#room'),
        (f'pwchat://{ip}:{irc_port}/%23{game}', 'server:port/%23room'),
        (f'pwchat://{ip}:{irc_port}/{game}', 'server:port/room'),
        (f'pwchat://{ip}', 'server, default port'),
        (f'pwchat://{room}', '#room (server from the browser settings)'),
        (f'pwchat://{game}', 'room'),
    ]


def picture(name, width, height, alt):
    """One of the original Zone's pictures. They are on the US game discs, and the browser takes them from there: nothing
    to download, and none of Sega's files here. For other browsers see elsewhere()."""
    return f'<IMG SRC="file://{name}.gif" WIDTH={width} HEIGHT={height} BORDER=0 ALT="{alt}">'


def elsewhere(page, pictures):
    """A page for a PC or phone, which has neither the disc nor a modem: the pictures come from the zone, or are left out, and
    what only works on a Saturn is no link.
    @param page its HTML
    @param pictures the names of those that the zone has
    """
    page = page.replace(MENU_LINK, '<A HREF="/">').replace(MENU_TEXT, "All the zone's games")
    page, gone = re.subn(r'<A HREF="(?:file:|pwchat:|wait\b|dial\b)[^>]*>(.*?)</A>', r'<FONT COLOR="#999999">\1</FONT>', page,
                         flags=re.S)
    if gone:
        page = page.replace(BODY, BODY + '<P><I>You are not on a Saturn: what is grey works only there.</I></P>\n', 1)
    if 'NetLink Zone: Daytona USA' not in page:  # the small logo is the one of the disc the pictures are from
        pictures = set(pictures) - {'gamesmal'}
    return re.sub(r'<IMG SRC="file://(\w+)\.gif"(.*?) ALT="(.*?)">',
                  lambda m: f'<IMG SRC="{PICTURES}{m[1]}.gif"{m[2]} ALT="{m[3]}">' if m[1] in pictures else m[3], page)


## Back to the disc's own menu, as its pages do it.
MENU_LINK, MENU_TEXT = '<A HREF="file://netlink.htm">', "Back to the game's NetLink menu"
## Where a page's own text starts: as wide as the pictures above it.
BODY = '<CENTER><TABLE BORDER=0 WIDTH=576><TR><TD>\n'
## The frame of every page for the games' own browser, which knows HTML 3. Black, as the discs' own NetLink menu.
PAGE = f'''<HTML><HEAD><TITLE>{{title}}</TITLE></HEAD>
<BODY BGCOLOR="#000000" TEXT="#FFFFFF" LINK="#66AAFF" VLINK="#66AAFF">
<CENTER><TABLE BORDER=0 WIDTH=576><TR><TD ALIGN=CENTER>{picture('zone', 324, 88, 'NetLink Zone')}
<TD ALIGN=CENTER>{picture('gamesmal', 180, 88, '')}</TABLE>
<FONT SIZE=5 COLOR="#FFAA33"><B>{{title}}</B></FONT></CENTER>
{BODY}{{body}}
<P>{MENU_LINK}{picture('home_b', 226, 27, '')}<BR>{MENU_TEXT}</A></P>
</TABLE></CENTER>
</BODY></HTML>
'''
## Seconds after which a page that shows who is there loads itself again.
RELOAD = 30


def reloading(page, address):
    """Makes a page load itself again after RELOAD seconds.
    @param page its HTML
    @param address its path
    @return the new HTML
    """
    return page.replace('</HEAD>', f'<META HTTP-EQUIV="REFRESH" CONTENT="{RELOAD}; URL={address}"></HEAD>', 1)


## For a player who waits.
WAIT_LINK = '''<P><A HREF="wait"><FONT SIZE=5>Wait, on a real Saturn</FONT></A><BR>
Starts the game, which waits up to 10 minutes for a player who dials.</P>'''
## For a player who dials.
DIAL_LINK = '''<P><A HREF="dial"><FONT SIZE=5>Dial, on a real Saturn</FONT></A><BR>
Starts the game: type any digit but 0, then press Dial.</P>'''
## What both need to know for the next race.
AGAIN = '''<P>To play the same opponent again, use the same choice, Wait or Dial, in the game's own menu.</P>'''


def lobby_page(game, ip, irc_port, players, games=(), note='', name=''):
    """A game's lobby.
    @param game its name in the path
    @param ip the server's address for the chat links
    @param irc_port the chat's port
    @param players how many are in the chat
    @param games GameLobby.open_games()
    @param note what just went wrong, or ''
    @param name the visitor's name, or ''
    """
    url = chat_links(ip, irc_port, game)[0][0]
    lines = ''
    for i, nick, state, minutes in games:
        since = f' for {minutes} min' if minutes else ''
        how = f'<B>{state} now{since}</B>' if state else 'not on the line yet'
        lines += f'<LI><A HREF="join?id={i}">Play {html.escape(nick)}</A>: {how} (game {i})\n'
    lines = f'<UL>\n{lines}</UL>' if lines else '<P>Nobody has opened a game yet.</P>'
    you = f'You are <B>{html.escape(name)}</B>. <A HREF="name">Change your name</A>' if name else \
        'The others see you as "a player". <A HREF="name">Choose your name</A>'
    return reloading(PAGE.format(title=f'NetLink Zone: {title(game)}', body=f'''{note and f'<P><B>{note}</B></P>'}
<P>{you}</P>
<P><A HREF="quick">{picture('tip_b', 226, 27, 'QUICK LINK')}<BR><FONT SIZE=5>Play now</FONT></A><BR>
Joins the first open game, or opens one for you.</P>
<P><FONT SIZE=5 COLOR="#FFAA33">Open games</FONT></P>
{lines}
<P><A HREF="create"><FONT SIZE=5>Open a game</FONT></A></P>
<P><FONT SIZE=5 COLOR="#FFAA33">Play whoever comes first</FONT></P>
{WAIT_LINK}
{DIAL_LINK}
{AGAIN}
<P><A HREF="{html.escape(url)}">{picture('chat_b', 226, 27, 'CHAT')}<BR><FONT SIZE=5>Enter the chat</FONT></A> ({players} online)<BR>
<A HREF="test.html">Chat does not open? Try other link formats</A></P>
<P>This page loads itself again every {RELOAD} seconds. <A HREF="index.html">Refresh now</A></P>'''),
                     f'/netlink/lobby/{game}/index.html?auto=1')


def name_page(game, name):
    """Where a player types a name: not in the lobby, which loads itself again and would lose it.
    @param game its name in the path
    @param name the visitor's name so far, or ''
    """
    return PAGE.format(title=f'NetLink Zone: {title(game)}', body=f'''<FORM ACTION="name" METHOD="GET"><P>Your name, for the other players:
1 to 16 letters and digits.</P>
<P><INPUT TYPE="text" NAME="n" SIZE="16" MAXLENGTH="16" VALUE="{html.escape(name)}">
<INPUT TYPE="submit" VALUE="Save"></P></FORM>
<P><A HREF="index.html">Back to the lobby</A></P>''')


def game_page(game, gid, text, state=''):
    """How to start game gid: its caller dials, and the zone rings who waits.
    @param game its name in the path
    @param gid its ID
    @param text what to tell the player first
    @param state what the opponent does: 'waits', 'calls' or ''
    """
    links = {'waits': DIAL_LINK, 'calls': WAIT_LINK, '': DIAL_LINK + WAIT_LINK}[state]
    links = links.replace('HREF="dial"', f'HREF="dial?id={gid}"').replace('HREF="wait"', f'HREF="wait?id={gid}"')
    return PAGE.format(title=f'NetLink Zone: {title(game)}', body=f'''<P>{text}</P>
<P><FONT SIZE=6>Game ID: {gid}</FONT></P>
<P>One player dials, the other waits: if both Dial, each races alone.</P>
{links}
{AGAIN}
<P>On an emulator:</P>
<P><A HREF="file://xs028000.exe" mpathlaunch="7"><FONT SIZE=5>Dial</FONT></A></P>
<P>On the Dial An Opponent screen, press Dial.</P>
<P><A HREF="index.html">Back to the lobby</A></P>''')


def games_page(rooms, doom_games=(), doom_free=()):
    """For a page request the zone can't tie to a game: the lobbies it has. Doom's is on the consoles' screens: here one only
    sees who is there.
    @param rooms the names of the chat's rooms
    @param doom_games Doom.status()'s first part: the games
    @param doom_free its second part: the names in the lobby
    """
    links = ''.join(f'<LI><A HREF="/netlink/lobby/{html.escape(r[1:])}/index.html">{title(r[1:])}</A>\n'
                    for r in rooms if r[0] == '#')
    doom = ''
    for names, mode, level, size, running in doom_games:
        state = 'playing now' if running else f'{len(names)} of {size} players are in'
        doom += f"<LI>{html.escape(names[0])}'s game, {mode}, level {level}: <B>{state}</B> ({html.escape(', '.join(names))})\n"
    if doom_free:
        doom += f'<LI>In the lobby: {html.escape(", ".join(doom_free))}\n'
    seganet = ''.join(f'<LI><A HREF="{a}">{html.escape(t)}</A>\n' for t, a in SEGANET_GUIDES.items())
    doom = f'<UL>\n{doom}</UL>' if doom else '<P>Nobody is in the lobby right now.</P>'
    return reloading(PAGE.format(title='NetLink Zone', body=f'''<P><FONT SIZE=5 COLOR="#FFAA33">US NetLink discs</FONT></P>
<P>The original disc, no patch, 2 players. Pick your game:</P>
<UL>
{links}</UL>
<P><FONT SIZE=5 COLOR="#FFAA33">Japanese Doom disc</FONT></P>
<P>A patched copy, 2 to 8 players.</P>
{doom}
<P>To play, start the patched disc, choose Challenge, then Yes. You create and join games there, on
the Saturn's screen. On a PC: <A HREF="{DOOM_GUIDE}">how to patch the disc</A>.</P>
<P><FONT SIZE=5 COLOR="#FFAA33">Japanese SegaNet discs</FONT></P>
<P>A patched copy, 2 players; they don't play with the US discs. To play, choose Challenge, then Yes. On a PC, how to
patch each:</P>
<UL>
{seganet}</UL>'''), '/?auto=1')


def players_page(rows, key):
    """The lobby of the discs that take any name, for a phone or PC: who is there, and, for the owner of key, whom to play.
    @param rows PlayerLobby.rows()
    @param key the reader's bridge key, or '': then the page only shows
    """
    def button(who, text):
        return f'<form method=post action="?key={key}&amp;pick={who}"><button>{text}</button></form>'

    lines = ''
    for o in rows:
        state = {'waits': f'waiting for {o["game"]}' + (f', {o["minutes"]} min' if o['minutes'] else ''),
                 'plays': f'playing {o["game"]}', '': 'here, not calling yet'}[o['state']]
        last = 'you' if o['me'] else 'you picked them' if o['mine'] else button(o['id'], 'Play ' + html.escape(o['name'])) \
            if key and o['id'] else ''
        wants = ' <b>picked you</b>' if o['wants'] else ''
        lines += f'<tr><td>{html.escape(o["name"])}{wants}<td>{state}<td>{last}\n'
    mine = next((o for o in rows if o['mine']), None)
    if not key:
        how = 'To pick an opponent, open this page with the Lobby link on your bridge\'s own page.'
    elif mine:
        how = f'You only play <b>{html.escape(mine["name"])}</b>. They should pick you too, or someone may ' \
            'reach them first. Then both start the same game and choose Challenge. ' + \
            button('', 'Play anyone')
    else:
        how = 'You play anyone: start the game and choose Challenge. To play one person, pick them here first.'
    return f'''<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta http-equiv=refresh content=5>
<meta name=viewport content="width=device-width,initial-scale=1"><title>NetLink Zone players</title><style>
:root{{color-scheme:light dark}}body{{font-family:system-ui,sans-serif;max-width:40em;margin:1em auto;padding:0 1em}}
table{{border-collapse:collapse;width:100%}}td{{padding:.6em .4em;border-bottom:1px solid #8886}}form{{display:inline}}
button{{font:inherit;padding:.4em .8em}}</style></head><body><h1>Players</h1><p>{how}</p>
<table>{lines}</table>{'' if rows else '<p>Nobody is here right now.</p>'}</body></html>'''


def test_page(game, ip, irc_port):
    """Every candidate format of the chat link, to try on a console."""
    links = ''.join(f'<LI><A HREF="{html.escape(u)}">{chr(65 + i)}: {html.escape(why)}</A><BR>'
                    f'<FONT SIZE=2>{html.escape(u)}</FONT>\n' for i, (u, why) in enumerate(chat_links(ip, irc_port, game)))
    return PAGE.format(title=f'NetLink Zone link test: {title(game)}', body=f'''
<P>Try each link and come back. The server log shows which one reaches the chat.</P>
<OL>
{links}</OL>
<P>Game launch links, as on the browser's own chat page:</P>
<UL><LI><A HREF="file://xs028000.exe" mpathlaunch="7">Dial (mpathlaunch 7)</A>
<LI><A HREF="file://xs028000.exe" mpathlaunch="8">Wait (mpathlaunch 8)</A></UL>''')
