"""The control page: what is going on, for who runs the zone, and buttons to end it."""
import base64
import hmac
import ipaddress
import json
import threading
import time
import urllib.parse

from .log import log, recent_lines
from .rules import GAME_OPEN, HELLO_LOST
from .web import Handler, Web

## The page; its script asks for /status every 2 seconds.
CONTROL_PAGE = '''<!DOCTYPE html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>NetLink Zone control</title><style>
:root{color-scheme:light dark}
body{font-family:system-ui,sans-serif;max-width:62em;margin:1em auto;padding:0 1em}
h1{margin:0}h2{font-size:1.1em;margin:1.6em 0 .4em}
.t{overflow-x:auto}table{border-collapse:collapse;width:100%}
th,td{text-align:left;padding:.35em .6em;border-bottom:1px solid #8886;vertical-align:top;white-space:nowrap}
th{font-size:85%}.none,#up{opacity:.75}#up.bad{opacity:1;font-weight:bold}
pre{border:1px solid #8886;padding:.5em;height:20em;overflow:auto;font-size:12px;white-space:pre-wrap;overflow-wrap:anywhere}
</style></head><body><h1>NetLink Zone control</h1><p id=up role=status>Loading...</p>
<h2>Games being played</h2><div class=t id=calls></div>
<h2>Open games</h2><div class=t id=games></div>
<h2>Chat</h2><div class=t id=chat></div>
<h2>Web connections right now</h2><div class=t id=web></div>
<h2>Settings</h2><div class=t id=settings></div>
<h2>Recent log</h2><pre id=log tabindex=0></pre>
<script>
const $=i=>document.getElementById(i);
const dur=s=>{s=Math.max(0,Math.round(s));return s<60?s+'s':s<3600?Math.floor(s/60)+'m '+s%60+'s':Math.floor(s/3600)+'h '+Math.floor(s%3600/60)+'m'};
const size=n=>n<1024?n+' B':n<1048576?(n/1024).toFixed(1)+' KB':(n/1048576).toFixed(1)+' MB';
// Cells are text (players choose their names) or [button label, action, id, question].
function table(id,head,rows,none){
  const had=document.activeElement?.dataset?.key,box=$(id);box.textContent='';
  if(!rows.length){const p=document.createElement('p');p.className='none';p.textContent=none;box.append(p);return}
  const t=document.createElement('table');
  if(head){const h=t.createTHead().insertRow();for(const x of head){const c=document.createElement('th');c.scope='col';c.textContent=x;h.append(c)}}
  const b=t.createTBody();
  for(const row of rows){const r=b.insertRow();for(const x of row){const c=r.insertCell();
    if(Array.isArray(x)){const k=document.createElement('button');k.textContent=x[0];k.dataset.key=x[1]+x[2];k.setAttribute('aria-label',x[0]+' '+x[2]);k.onclick=()=>act(...x.slice(1));c.append(k)}
    else c.textContent=x}}
  box.append(t);if(had)[...box.querySelectorAll('button')].find(k=>k.dataset.key==had)?.focus()}
async function act(what,id,ask){if(!confirm(ask))return;
  try{const r=await fetch(what+'?id='+encodeURIComponent(id),{method:'POST',headers:{'X-Zone-Control':'1'}});if(!r.ok)alert(await r.text())}
  catch(e){alert('The zone is not answering')}
  show()}
async function show(){try{
  const r=await fetch('status',{cache:'no-store'});if(!r.ok)throw 0;const s=await r.json();
  table('calls',['Game','Player 1','Player 2','Time','Last data',''],s.calls.map(c=>[c.game+' '+c.id,...c.sides.map(p=>p.addr+', '+size(p.bytes)+' sent'),dur(c.age),dur(c.idle)+' ago',['End','end',c.sides[0].addr,'End game '+c.id+'? Both players are cut off.']]),'No game is being played.');
  table('games',['Game','Opened by','Dialed','Closes in',''],s.games.map(g=>[g.game+' '+g.id,g.nick+', '+g.by,g.dialed.map(d=>d.player+(d.waiting?', waiting for the opponent':', connecting or gone')).join('; ')||'nobody yet',dur(g.left),['Close','close',g.id,'Close game '+g.id+'? Its ID stops working.']]),'No open game.');
  table('chat',['Name','Address','Rooms','Connected for',''],s.chat.map(c=>[c.nick=='*'?'(not logged in)':c.nick,c.peer,c.rooms.join(' ')||'none',dur(c.age),['Disconnect','kick',c.peer,'Disconnect '+c.nick+' from the chat? They can come back.']]),'Nobody is in the chat.');
  table('web',['Address','Connections'],Object.entries(s.web),'None. Pages load in a moment, so this is usually empty.');
  table('settings',null,[['Running for',dur(s.uptime)],...Object.entries(s.settings)],'');
  const l=$('log'),end=l.scrollTop+l.clientHeight>=l.scrollHeight-8;l.textContent=s.log.join('\\n');if(end)l.scrollTop=l.scrollHeight;
  $('up').className='';$('up').textContent='Updated '+new Date().toLocaleTimeString()+', every 2 s'}
  catch(e){$('up').className='bad';$('up').textContent='The zone is not answering ('+new Date().toLocaleTimeString()+'). What is below may be out of date.'}}
(async()=>{for(;;){await show();await new Promise(r=>setTimeout(r,2000))}})();
</script></body></html>
'''


class Desk:
    """What the control page shows and can do."""

    def __init__(self, state):
        """@param state the zone's State"""
        ## the zone's State
        self.state = state

    def status(self):
        """Everything going on, as plain data; ages in seconds."""
        now, s = time.time(), self.state
        with s.lock:
            s.prune(now)
            return {
                'calls': [{'id': c['id'], 'game': c['game'], 'age': now - c['at'], 'idle': now - last,
                           'sides': [{'addr': '%s:%d' % a, 'bytes': n} for a, n in c['bytes'].items()]}
                          for c, last in s.relays.calls()],
                'games': [{'id': gid, 'game': g['game'], 'by': g['by'], 'nick': g['nick'], 'left': GAME_OPEN - now + g['at'],
                           'dialed': [{'player': t['player'], 'waiting': bool(t['addr']) and now - t['at'] <= HELLO_LOST}
                                      for t in s.calls.tokens.values() if t['id'] == gid]}
                          for gid, g in s.games.open.items()],
                'chat': [{'peer': c.peer, 'nick': c.nick, 'age': now - c.since, 'rooms': sorted(s.chat.room_names(c.rooms))}
                         for c in sorted(s.chat.clients, key=lambda c: c.since)],
            }

    def close_game(self, gid):
        """Withdraws an open game; its waiting calls find no opponent. False if there is none."""
        s = self.state
        with s.lock:
            if not s.games.open.pop(gid, None):
                return False
            for t in s.calls.of_game(gid):
                del s.calls.tokens[t]
            return True


class ControlSite:
    """What the control page is made from."""

    def __init__(self, hub, web, settings, password):
        """See start_control().
        @param hub the zone's Hub
        @param web the public web server
        @param settings {name: value} to show
        @param password or ''
        """
        ## the zone's Hub
        self.hub = hub
        ## the public web server
        self.web = web
        ## what to show
        self.settings = settings
        ## or ''
        self.password = password
        ## when
        self.started = time.time()
        ## what a button posts to, and what that does with ?id=
        self.actions = {'/end': hub.relays.end_call, '/close': hub.desk.close_game,
                        '/kick': hub.chat.kick}


class Control(Handler):
    """One request. Not logged: the page asks every 2 s."""

    def allowed(self):
        """Whether the request may go on; if not, it has its answer."""
        password = self.server.site.password
        if password:
            given = self.headers.get('Authorization', '').encode('latin1', 'replace')
            user, _, pw = b64(given.removeprefix(b'Basic ')).partition(b':')
            if hmac.compare_digest(pw, password.encode()):
                return True
            time.sleep(1)  # slows guessing
            self.reply(401, 'Password required', {'WWW-Authenticate': 'Basic realm="NetLink Zone control"'})
            return False
        # No password: this machine only (see start_control). The name check stops a website from reaching the page
        # through a DNS name of its own that points here.
        if self.headers.get('Host', '').rpartition(':')[0] in ('127.0.0.1', 'localhost'):
            return True
        self.reply(403, 'Open this page as http://127.0.0.1 or http://localhost')
        return False

    def do_GET(self):
        """The page, and its data."""
        if not self.allowed():
            return
        path = self.path
        if path == '/':
            return self.reply(200, CONTROL_PAGE, kind='text/html; charset=utf-8')
        if path != '/status':
            return self.reply(404, 'Not found')
        site = self.server.site
        self.reply(200, json.dumps({**site.hub.desk.status(), 'web': site.web.connections(), 'log': recent_lines(),
                                    'settings': site.settings, 'uptime': time.time() - site.started}), kind='application/json')

    def do_POST(self):
        """The buttons."""
        if not self.allowed():
            return
        if self.headers.get('X-Zone-Control') != '1':  # another site's page can't add it
            return self.reply(403, 'Use the control page')
        actions = self.server.site.actions
        path, _, query = self.path.partition('?')
        if path not in actions:
            return self.reply(404, 'Not found')
        target = urllib.parse.parse_qs(query).get('id', [''])[0]
        done = actions[path](target)
        log(f'CONTROL {self.client_address[0]} {path[1:]} {target!r}: {"done" if done else "already gone"}')
        self.reply(200 if done else 404, 'Done' if done else 'Already gone')

    def reply(self, code, body, headers=(), kind='text/plain'):
        """answer() with the headers every page here has: nothing is kept, and no other site can frame it."""
        self.answer(code, kind, body, {'Cache-Control': 'no-store', 'X-Frame-Options': 'DENY', **dict(headers)})


def b64(data):
    """data decoded, or nothing if it is not base64."""
    try:
        return base64.b64decode(data, validate=True)
    except ValueError:
        return b''


def start_control(host, port, hub, web, settings, password=''):
    """Starts the control page's server, in the background.
    @param host IPv4 address to listen on
    @param port TCP port, 0 for any free one
    @param hub the zone's Hub
    @param web the public web server, for its connections
    @param settings {name: value} to show
    @param password without one it only takes connections from this machine
    @return the server
    """
    if not password and not ipaddress.ip_address(host).is_loopback:
        raise ValueError('the control page needs a password to be reachable from other machines')
    server = Web((host, port), Control, ControlSite(hub, web, settings, password))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
