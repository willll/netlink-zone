#!/usr/bin/env python3
"""Pause and options screen with three players: a held START counts once, also for the third, and in the options only the
player who paused can choose. Usage: test_three.py EMULATOR DISC.cue BIOS_DIR ZONE. Takes about 90 seconds.
"""
import sys,time,types,pathlib,os,tempfile,shutil
import test_play as t
F=pathlib.Path(tempfile.mkdtemp()); L=F/'log'; P=27300
a=types.SimpleNamespace(zone=sys.argv[4],port=P,players=3,cable=None,bios=sys.argv[3],emulator=sys.argv[1],disc=sys.argv[2])
p=t.start_zone(a,open(L,'w',buffering=1)); time.sleep(1); ss=[t.Saturn(a,F,P,x) for x in ('one','two','three')]; n=lambda x:L.read_text().count(x)
paused=lambda v: lambda: all(s.read(t.PAUSED)==v for s in ss)
try:
    t.until(lambda: all(s.read(0x6010010) in (0x60728B0,0x6031ED0) for s in ss),60,'disc'); [s.press() for s in ss]; time.sleep(1)
    for s in ss: t.choose(s,2)
    for s in ss: t.tap([s],'start'); time.sleep(1.5)
    t.lobby(ss,L); t.tap(ss[:1],'start'); t.until(lambda: n('epoch 2'),60,'game'); t.wait_frames(ss,8)
    for who in 1,2:
        ss[who].press('start'); seen=[]; e=ss[0].read(t.VBLS)+180
        while ss[0].read(t.VBLS)<e: seen.append(ss[0].read(t.PAUSED)); time.sleep(.01)
        ss[who].press(); print(ss[who].name,'holds START: the pause changes',sum(x!=y for x,y in zip(seen,seen[1:])),'times; now',seen[-1],flush=True); assert all(s.read(t.PAUSED)==seen[-1] for s in ss),'they disagree'
        t.wait_frames(ss,1.5)
        if ss[0].read(t.PAUSED): t.hold(ss[:1],'start',paused(0),'end of pause')
    t.hold(ss[2:],'start',paused(1),'pause by the third'); b=n('everybody is there')
    t.hold(ss[2:],'a',lambda: n('everybody is there')>b,'options by the third'); b=n('everybody is there')
    for s in ss[:2]: s.press('up')
    t.wait_frames(ss,.5); ss[2].press('a'); t.wait_frames(ss,.5); [s.press() for s in ss]; t.wait_frames(ss,1)
    for k in 'up','a','down','a','c','up','c': t.tap(ss[:2],k,hold=.3,wait=.6)
    assert not n('game over') and n('everybody is there')==b,'the others can use the options screen'
    print('others press in the options: epochs more', n('everybody is there')-b,'game over',n('game over'))
    t.tap(ss[2:],'down',hold=.4,wait=1.5); t.tap(ss[2:],'c',hold=.4); t.until(lambda: n('is in the lobby')==6,40,'Main Menu by the third'); print('OK')
    assert not n('DESYNC')
finally:
    print('\n'.join(l for l in L.read_text().splitlines() if 'DOOM' in l)[-900:]); [s.process.kill() for s in ss]; [x.kill() for x in p]; shutil.rmtree(F)
