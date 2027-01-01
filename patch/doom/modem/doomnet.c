/* Modem play for Saturn Doom (Japan, fix patch v0.3). Prototype: up to 8 players.
   Stands in front of the link cable's entry points, which the game calls through pointers (see build.py), and
   hands over to them when there is no modem or the player presses L on the connect screen:
     net_pad     reads the pad; after XBAND's menu or a game it presses START by itself, up to the connect screen
     net_setup   connect screen: dial, then the lobby, which the server draws, until a game starts
     net_sync    start of every level or screen: wait until all consoles are there
     net_status  the status bar: frags in place of the weapons' numbers in a deathmatch
     net_update  every frame: send this console's buttons, fetch everybody's
   Buttons pressed at frame n are used by all consoles at frame n + delay, so the line's delay is hidden
   as long as it is shorter than that. Protocol: see server.py. */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
#define R8(a) (*(volatile u8 *)(a))
#define R32(a) (*(volatile u32 *)(a))
#define CALL(a) ((int (*)())(a))

/* The game's own variables and routines */
#define CONSOLEPLAYER R32(0x0604A418)
#define STARTSKILL R32(0x0604A304)
#define STARTMAP R32(0x0604A308)
#define STARTTYPE R32(0x0604A30C)
#define GAMEACTION R32(0x06072E6C)
#define NET_FAILED R32(0x0606558C)
#define NETGAME R32(0x060791F0)              /* 0 alone, 1 co-op, 2 deathmatch */
#define PAUSED R32(0x06072EB0)
#define PAD_LOST R32(0x06066768)
#define PRESSED R32(0x06089CE0)
#define VBLS R32(0x06066E00)
#define LOCAL_CONFIG 0x06065734
#define PAD_START 0x0800
#define PAD_L 0x0008
#define PAD_ANY 0x0F00         /* START, A, B, C */
/* The game's own link cable routines */
#define cable_setup() CALL(0x06025C70)()
#define cable_sync() CALL(0x060261B0)()
#define cable_update() CALL(0x06025F4E)()
#define print(x, y, s) CALL(0x0602F2A8)(x, y, s)
#define print_small(x, y, s) CALL(0x0602F388)(x, y, s)      /* a place of 8 x 8 for each character */
#define clear_text() CALL(0x060106EC)(0x25E34000, 0, 0x4000)
#define draw_sync() CALL(0x0602D7B8)()
#define encode_config(c) ((u32)CALL(0x0602624C)(c))
#define decode_config(v) ((u32 *)CALL(0x060262A8)(v))

/* shortcut: deathmatch only for 3 or more: co-op needs start places that the maps don't have; add some to change that. */
#define PLAYERS 8          /* as in build.py */
#define SLOTS 8            /* in the protocol */
#define RING 16            /* frames kept, more than the longest delay */
#define SETUP_VBLS (90 * 60)
#define SYNC_VBLS (60 * 60)
#define FRAME_VBLS (15 * 60)

/* Why a game stopped, shown below NET ERROR */
enum { STUCK = 1, DAMAGED, CARRIER, ENDED, SILENT, MISSED };    /* the zone names them in its log */
enum { HELLO = 0xE0, SYNC = 0xE1, KEYS = 0xE2, ERROR = 0xE3, INPUT = 0xEE, START = 0xD1, GO = 0xD2, DEAD = 0xD3, LINE = 0xD4, BUNDLE = 0xDE };

/* The game's tables with one entry per player, moved here to have room for more: build.py redirects the game's pointers. */
struct player { u32 mo, state, other[23], frags, more[49]; };           /* 300 bytes */
struct start { short x, y, angle, type, flags; };
struct player players[PLAYERS];
volatile u32 playeringame[PLAYERS], ticbuttons[PLAYERS], oldticbuttons[PLAYERS], vblsinframe[PLAYERS], bt_data[PLAYERS];
volatile u32 psprites[PLAYERS], cursorpos[PLAYERS], cursorwait[PLAYERS];
struct start playerstarts[PLAYERS];
/* The map's deathmatch starts, in the game's own table, which ends where other data begins */
#define STARTS ((struct start *)0x06073FF4)
#define STARTS_MAX 10
#define STARTS_END (*(struct start *volatile *)0x06079230)
/* Things in the level: a ring through `next`, from and to its head */
struct thing { int x, y, z; u32 a, prev; struct thing *next; u32 b[19], flags; };
#define THINGS ((struct thing *)0x06089DA4)
#define PICKUP 1           /* flag: an item to pick up */
#define fits(mo, x, y) CALL(0x06016990)(mo, (x) << 16, (y) << 16)
#define TICBUTTONS ticbuttons
#define OLDTICBUTTONS oldticbuttons
#define VBLSINFRAME vblsinframe
#define BT_DATA bt_data
#define PLAYER_MO(i) players[i].mo

struct input { u8 vbls, pad; u16 buttons; };
static struct input frames[RING][PLAYERS];
static u16 shared[PLAYERS];  /* the buttons all consoles used last */
static u16 ignored[PLAYERS]; /* buttons without effect: all but START while another player has paused, then until released */
static u16 used[PLAYERS];    /* the last frame's buttons: TICBUTTONS already holds this console's pad when net_update() starts */
static int pauser;           /* who controls the options screen; else any button of the others would count there */
static u32 configs[PLAYERS][9];
static u8 msg[48];
static int count = 2;      /* players in this game */
static int cable, msg_len, dead, delay, epoch, go, started, sent, received;
static int lobby;          /* whether the server shows its lobby */
static int to_lobby = -1;      /* goes there by itself, on the open line: from XBAND's menu, or after a game; -1: not known yet */
static int with_xband;     /* XBAND's menu started the game */
static int idle;           /* pad readings since the last frame of a game with others */
static char name[12];      /* the player's, from there */
#define FROM_XBAND ((volatile struct { int mark; char name[34]; } *)0x06005200)    /* as in xband_lobby.c */
static char names[PLAYERS][13];          /* of the players, as the lobby lists them */
/* Of the game that is running or just ended; the game sets its own variables back when it ends. */
static int frags[PLAYERS], scored, self, seen; /* scored: how many players, 0: none */
static u32 loop_frame;     /* stack level of the game loop that frames belong to; 0: none yet */

/* --- the modem's serial port, the same on the US and Japanese modems --- */
/* On the real cartridge, a register is only read or written once this latch is written after it, as Sega's library does. */
#define LATCH R8(0x2582503D)
static u8 get(int n)
{
    u8 v = R8(0x25895001 + 4 * n);
    LATCH = 0;
    return v;
}
static void set(int n, u8 v)
{
    R8(0x25895001 + 4 * n) = v;
    LATCH = 0;
}
#define LSR get(5)
#define LINGER 3000        /* looks at the queue: longer than one byte takes at 14400 bit/s */

/* The port keeps only 16 bytes and the modem may not wait, so an interrupt fetches them, as in Sega's library. */
#define VECTOR 0x5C        /* external interrupt 12 */
#define set_handler(vector, f) ((void (*)(u32, void (*)(void)))R32(0x06000300))(vector, f)
#define change_mask(keep, add) ((void (*)(u32, u32))R32(0x06000344))(keep, add)
static volatile u8 queue[1024];          /* more than ever is on its way */
static volatile u32 queued, taken;

static volatile u8 line_errors;          /* of the port, for the zone's log: 2 a byte came too soon, 4 and 8 damaged on the way */

static void fetch(void)
{
    for (u8 state; (state = LSR) & 1; queue[queued++ % sizeof(queue)] = get(0)) line_errors |= state & 0x0E;
}

static u32 signals;                      /* how often the modem interrupted */
static void on_modem(void)
{
    signals++;
    get(2);                              /* as XBAND: tells the modem that its interrupt was seen */
    fetch();
    R32(0x25FE00A8) = 1;                 /* the cartridge may interrupt again */
}

static u32 no_interrupts(void)
{
    u32 sr;
    __asm__ volatile("stc sr,%0" : "=r"(sr));
    __asm__ volatile("ldc %0,sr" : : "r"(sr | 0xF0));
    return sr;
}
#define interrupts(sr) __asm__ volatile("ldc %0,sr" : : "r"(sr))

static void listen(void)
{
    set(1, 0);
    set(2, 0x07);                        /* FIFO on and empty */
    queued = taken = 0;
    set_handler(VECTOR, on_modem);
    change_mask(~0x8000, 0);
    R32(0x25FE00A8) = 1;
    set(4, 0x0B);
    set(1, 1);
}

static void smpc(int command)
{
    u32 sr = no_interrupts();
    while (R8(0x20100063) & 1) {}
    R8(0x20100063) = 1;
    R8(0x2010001F) = command;
    while (R8(0x20100063) & 1) {}
    interrupts(sr);
}

static int put(int c)
{
    u32 from = VBLS;
    while (!(LSR & 0x20) || !(get(6) & 0x10))   /* room in the port, and the modem takes more (CTS) */
        if (VBLS - from > 120) return dead = STUCK;
    set(0, c);
    return 0;
}

static void send(int len, u8 *m)
{
    int sum = 0x5A;
    for (int i = 0; i < len; i++) {
        sum += m[i];
        put(m[i]);
    }
    put(sum);
}

static int size_of(void)
{
    int n = 4;
    switch (msg[0]) {
    case START: return 7 + 4 * SLOTS + 1;
    case GO: case DEAD: return 3;
    case LINE: return 35;
    case BUNDLE:
        if (msg_len < 3) return 4;
        for (int i = 0; i < SLOTS; i++)
            if (msg[2] >> i & 1) n += 2;
        return n;
    }
    return 0;
}

/* 1 if there is a byte; waits a moment for it. */
static int arrived(void)
{
    /* Once, in case an interrupt was missed. Not all the time, as XBAND: the Japanese modem's only chip has to connect meanwhile. */
    u32 sr = no_interrupts();
    fetch();
    interrupts(sr);
    for (int i = 0; i < LINGER; i++)
        if (queued != taken) return 1;
    return 0;
}

static u8 next(void) { return queue[taken++ % sizeof(queue)]; }

/* Reads what arrives; returns the type of a complete message, or 0. */
static int receive(void)
{
    while (arrived()) {
        msg[msg_len++] = next();
        int size = size_of(), sum = 0x5A;
        if (!size) {                     /* noise between messages */
            msg_len = 0;
            continue;
        }
        if (msg_len < size) continue;
        msg_len = 0;
        for (int i = 0; i < size - 1; i++) sum += msg[i];
        if ((u8)sum == msg[size - 1]) return msg[0];
        if (started) {                   /* a lost byte: the frames can't be trusted any more */
            dead = DAMAGED;
            return 0;
        }
    }
    if ((started || lobby) && !(get(6) & 0x80)) dead = CARRIER;
    return 0;
}

static void handle(int type)
{
    if (type == DEAD) dead = ENDED;
    if (type == GO && msg[1] == (u8)epoch) go = 1;
    if (type == BUNDLE && go) {
        if (msg[1] != (u8)received) {
            dead = MISSED;
            return;
        }
        struct input *f = frames[received++ % RING];
        for (int i = 0, at = 3; i < SLOTS; i++) {
            if (!(msg[2] >> i & 1)) continue;
            if (i < PLAYERS) {
                f[i].vbls = msg[at + 1] & 7;
                f[i].buttons = msg[at] << 8 | (msg[at + 1] & 0xF8);
            }
            at += 2;
        }
    }
}

/* --- connect screen --- */

/* One turn of the connect screen's loop, as the game's own; 1 if START was pressed, or L for the cable. */
static int aborted(void)
{
    CALL(0x0602542C)();
    CALL(0x0602543C)();
    draw_sync();
    CALL(0x0602E318)();
    if (PRESSED & PAD_L) cable = 1;
    return cable || PRESSED & PAD_START;
}

static int pause(int vbls)
{
    for (u32 from = VBLS; VBLS - from < vbls;)
        if (aborted()) return 1;
    return 0;
}

static void hang_up(void)
{
    set(1, 0);
    set(4, 0);
    smpc(0x0B);                          /* modem off */
}

/* Hangs up. If XBAND's menu started the game, back to it, to call again: Doom's own calls don't connect all modems.
   As Sega's SYS_Exit(2): the BIOS starts the disc again. */
static void leave(void)
{
    hang_up();
    if (!with_xband) return;
    no_interrupts();
    CALL(R32(0x06000340))(0xBFFF);       /* no interrupts of the other chips either */
    CALL(R32(0x06000320))(0);            /* the clock of the start, which also stops the second processor */
    CALL(R32(0x0600029C))(0);            /* look at the disc */
    /* The BIOS loads the disc's start over this code and its stack: from here on without the cache, and with its own stack. */
    __asm__ volatile("mova 1f,r0\n mov.l 3f,r1\n or r1,r0\n jmp @r0\n nop\n"
                     ".align 2\n1: mov.l 4f,r1\n mov #0x10,r0\n mov.b r0,@r1\n mov.l 5f,r15\n mov.l 6f,r8\n"
                     "2: mov.l @r8,r0\n jsr @r0\n mov #0,r4\n cmp/pz r0\n bt 2b\n"      /* not read yet */
                     "mov.l 7f,r0\n mov.l @r0,r0\n jmp @r0\n nop\n"                     /* no disc: the CD player */
                     ".align 2\n3: .long 0x20000000\n4: .long 0xFFFFFE92\n5: .long 0x06002000\n6: .long 0x06000288\n"
                     "7: .long 0x0600026C\n");
    __builtin_unreachable();
}

/* What the modem does, on the connect screen: the only way to see what goes wrong on a real console. */
static void status(const char *text)
{
    static char line[29];
    int i = 0;
    for (; text[i] && i < 28; i++) line[i] = text[i] >= 'a' && text[i] <= 'z' ? text[i] - 32 : text[i];
    for (; i < 28; i++) line[i] = ' ';
    print(6, 25, line);
}

/* Waits for a line of the modem with this word; 0 if none comes, at an error, or if the player gives up. */
static char line[29];                    /* the modem's last one */
static int answers(const char *word, int vbls)
{
    int len = 0, match = 0;
    for (u32 from = VBLS; VBLS - from < vbls;) {
        while (arrived()) {
            u8 c = next();
            if (c != '\r' && c != '\n') {
                if (word[match]) match = c == word[match] ? match + 1 : c == word[0];
                if (len < 28) line[len++] = c;
                continue;
            }
            if (!len || c == '\r') continue;
            line[len] = 0;
            status(line);
            if (!word[match]) return 1;
            /* NO CARRIER, NO DIALTONE, NO ANSWER, BUSY or ERROR */
            if (line[0] == 'N' || line[0] == 'B' || line[0] == 'E') return 0;
            len = match = 0;
        }
        if (aborted()) return 0;
    }
    return 0;
}

static int say(const char *text)
{
    while (*text)
        if (put(*text++)) return 0;
    return 1;
}

/* The spare register keeps a value: a modem is there. */
static int modem_there(void)
{
    set(7, 0x5A);
    if (get(7) != 0x5A) return 0;
    set(7, 0xA1);
    return get(7) == 0xA1;
}

static void digits(char *to, u32 n, int count)
{
    while (count--) to[count] = '0' + n % 10, n /= 10;
}

static int dial(void)
{
    /* After a failed call: Rockwell's reason (S86), seconds until the modem gave up, its interrupts. The screen has room for 18 letters. */
    static char report[] = "E000 000S I00000";
    /* Each failed call changes the port's speed, in case the modem was taken for the wrong one; every second one also how to call:
       as Daytona USA's browser, or as XBAND (without the modems' own error correction, at the lowest level).
       shortcut: a damaged byte ends a game in the second; drop it once the first connects on both modems. */
    static int failed;
    int as_xband = failed >> 1 & 1, slow;
    static u32 called;
    int tries;
    print(10, 22, "L FOR CABLE");
    int called_already = to_lobby;
    to_lobby = 0;                        /* else net_pad() goes on pressing START, which gives up here */
    if (called_already) {                /* XBAND's menu made the call, or a game has ended */
        if (modem_there() && get(6) & 0x80) {
            listen();
            status("LINE OPEN");
            return 1;
        }
        leave();
    }
    status("MODEM ON");
    hang_up();
    if (pause(120)) return 0;            /* really off, then time to start: after 2 seconds one modem dialed but never connected */
    smpc(0x0A);
    R32(0x25FE00B0) = 0x21;              /* cartridge bus, as XBAND does after it switches the modem on */
    for (tries = 0; tries < 20; tries++) {
        if (pause(10)) return 0;
        if (modem_there()) break;
    }
    if (tries == 20) {
        cable = 1;
        status("NO MODEM");
        return 0;
    }
    slow = (R8(0x25885029) == 0x11) ^ (failed & 1);     /* the Japanese modem's mark: 14400 bit/s at most; the US one: 28800 */
    set(3, 0x83);
    set(0, slow ? 8 : 4);
    set(1, 0);
    set(3, 0x03);                        /* 8N1 */
    listen();
    status("MODEM FOUND");
    if (pause(300)) return 0;
    for (tries = 0; tries < 8; tries++) {    /* it takes a moment to wake up */
        if (say("AT\r") && answers("OK", 60)) break;
        dead = 0;
        if (cable || PRESSED & PAD_START) return 0;
    }
    if (tries == 8) {
        status("MODEM DOES NOT ANSWER");
        pause(300);
        return 0;
    }
    if (say(as_xband ? "AT &F0&D0&Q6&S1E0V1&C1W2L3M1s7=50s8=1\\N0\r" : "AT&D2&K3&C1&Q5E0\r") && answers("OK", 180)) {
        if (called) status(report);      /* the bridge listens to a failed call for 70 seconds */
        while (called && VBLS - called < 78 * 60)
            if (aborted()) return 0;
        if (pause(10)) return 0;         /* it needs a moment after its OK */
        status(slow ? as_xband ? "DIALING 14400 B" : "DIALING 14400 A"
                    : as_xband ? "DIALING 28800 B" : "DIALING 28800 A");
        called = VBLS;
        signals = 0;
        if (say(as_xband ? "ATS91=15S92=15DT000" NUMBER "\r" : "ATX0DT000" NUMBER "\r") && answers("CONNECT", SETUP_VBLS)) {
            called = 0;
            return 1;
        }
        digits(report + 5, (VBLS - called) / 60, 3);
        digits(report + 11, signals, 5);
        for (int i = 1; i < 4; i++) report[i] = '-';
        if (line[0] == 'N' && !pause(30) && say("ATS86?\r") && answers("0", 120))
            for (int i = 0; i < 3; i++) report[1 + i] = line[i];
        status(report);
    }
    failed++;
    if (!cable && !(PRESSED & PAD_START)) pause(300);    /* time to read the modem's answer */
    return 0;
}

/* The lobby's screen of a game lists its players from this row on, as "  1 NAME": see page() in the zone's doom.py. */
#define NAMES_ROW 10
static void learn_name(int i, const char *text)
{
    int len = 0;
    if (i < 0 || i >= PLAYERS) return;
    if (text[0] == ' ' && text[1] == ' ' && text[2] == '1' + i && text[3] == ' ' && text[4] != '.')
        for (int k = 0; k < 12; k++)
            if ((names[i][k] = text[4 + k]) != ' ') len = k + 1;
    names[i][len] = 0;
}

static void list_scores(int y)           /* the game puts text on multiples of 8 only */
{
    static char number[] = "Player 1";
    for (int i = 0; i < scored; i++, y += 24) {
        number[7] = '1' + i;
        CALL(0x0602A250)(24, y, i == self ? "You" : names[i][0] ? names[i] : number);
        CALL(0x06029F1C)(256, y, frags[i]);
    }
}

/* After a game that did not end with the level's score screen, before the lobby: until a button or 10 seconds. */
static void final_scores(void)
{
    clear_text();
    CALL(0x0602A250)(-1, 8, "Final Scores");
    list_scores(32);
    for (u32 from = VBLS; VBLS - from < 600;) {
        aborted();
        if (VBLS - from > 60 && PRESSED & PAD_ANY) break;
    }
    seen = 1;
    cable = 0;                           /* L means nothing here */
    clear_text();
}

static u32 get32(u8 *p) { return p[0] << 24 | p[1] << 16 | p[2] << 8 | p[3]; }

static void modem_setup(void)
{
    u32 config = encode_config(LOCAL_CONFIG), last, heard;
    u8 head[9] = {HELLO, 2, STARTTYPE, STARTMAP, STARTSKILL, config >> 24, config >> 16, config >> 8, config};
    static u8 hello[21];
    int keys = 0;
    for (int i = 0; i < sizeof(hello); i++) hello[i] = i < 9 ? head[i] : name[i - 9];
    NET_FAILED = 1;
    dead = lobby = started = msg_len = epoch = 0;
    for (int calls = 0; !dial();) {
        hang_up();
        if (cable || PRESSED & PAD_START || ++calls == 6) return;
        dead = 0;
    }
    if (scored && !seen) final_scores();
    send(sizeof(hello), hello);
    last = heard = VBLS;
    for (;;) {
        int type = receive();
        if (type == START && msg[2] <= PLAYERS) break;
        if (type == LINE) {              /* a row and its text */
            if (!lobby) clear_text();    /* clears the connect screen's text */
            lobby = 1;
            msg[34] = 0;
            print_small(4, 3 + msg[1], msg + 2);
            learn_name(msg[1] - NAMES_ROW, (char *)msg + 2);
            heard = VBLS;
        }
        int stop = aborted() || VBLS - heard > SYNC_VBLS || !(get(6) & 0x80);
        if (lobby) {                     /* there every button is the server's */
            cable = 0;
            keys |= PRESSED;
            stop = VBLS - heard > 600;
        }
        if ((type == DEAD && lobby) || dead || stop) {     /* before the lobby: still about the last game */
            if (cable) hang_up();
            else leave();
            return;
        }
        if (lobby && (keys || VBLS - last > 8)) {   /* also asks for the lines that changed */
            u8 m[3] = {KEYS, keys >> 8, keys};
            send(3, m);
            keys = 0;
            last = VBLS;
        }
        if (!lobby && VBLS - last > 180) {          /* the first one may be lost while the line settles */
            send(sizeof(hello), hello);
            last = VBLS;
        }
    }
    CONSOLEPLAYER = msg[1];
    count = msg[2];
    delay = msg[3];
    STARTTYPE = msg[4];
    STARTMAP = msg[5];
    STARTSKILL = msg[6];
    for (int i = 0; i < PLAYERS; i++) {
        /* decode_config() returns one shared buffer */
        u32 *from = i == CONSOLEPLAYER ? (u32 *)LOCAL_CONFIG : decode_config(get32(msg + 7 + 4 * i));
        for (int k = 0; k < 9; k++) configs[i][k] = from[k];
        shared[i] = ignored[i] = used[i] = 0;
        BT_DATA[i] = i == CONSOLEPLAYER ? LOCAL_CONFIG : (u32)configs[i];
    }
    started = 1;
    idle = line_errors = 0;
    NET_FAILED = 0;
}

int net_pad(void)
{
    int buttons = CALL(0x060251DE)();
    if (to_lobby < 0) {
        to_lobby = with_xband = FROM_XBAND->mark == (int)FROM_XBAND;
        FROM_XBAND->mark = 0;
        for (int i = 0; to_lobby && i < sizeof(name); i++) name[i] = FROM_XBAND->name[i];
    }
    if (started && ++idle > 60) {        /* the players have quit the game */
        started = 0;
        to_lobby = 1;
    }
    if (to_lobby) {
        if (!STARTTYPE) STARTTYPE = 2;
        if (VBLS & 16) buttons |= PAD_START;
    }
    return buttons;
}

void net_setup(void)
{
    cable = 0;
    count = 2;
    modem_setup();
    if (!cable) return;
    print(10, 22, "USING CABLE");
    cable_setup();
}

/* --- in the game --- */

/* Start of any game, single player too. The game itself fills in players 1 and 2. */
void net_new_game(int skill, int map, int type)
{
    CALL(0x06010F38)(skill, map, type);
    for (int i = 2; i < PLAYERS; i++) {
        playeringame[i] = type && i < count;
        players[i].mo = players[0].mo;       /* the dummy that the game gives the others */
        players[i].state = 2;                /* to be born */
    }
}

int net_sync(void)
{
    if (cable) return cable_sync();
    u8 m[2] = {SYNC, ++epoch};
    go = sent = received = 0;
    loop_frame = 0;
    if (dead) return 0;
    send(2, m);
    for (u32 from = VBLS; !go && !dead;) {
        handle(receive());
        if (VBLS - from > SYNC_VBLS) dead = SILENT;
    }
    return 0;
}

static void copy_start(struct start *to, int x, int y, int angle, int type)
{
    to->x = x;
    to->y = y;
    to->angle = angle;
    to->type = type;
}

/* Many maps have fewer deathmatch starts than players: a player can also start where an item lies, if there is room. */
static void more_starts(void)
{
    struct start *end = STARTS_END;
    u32 mo = CALL(0x060177EC)(playerstarts[0].x << 16, playerstarts[0].y << 16, 0, 0);
    for (struct thing *t = THINGS->next; t != THINGS && end < STARTS + STARTS_MAX; t = t->next)
        if (t->flags & PICKUP && fits(mo, t->x >> 16, t->y >> 16))
            copy_start(end++, t->x >> 16, t->y >> 16, 0, 11);
    STARTS_END = end;
    CALL(0x060174CC)(mo);
    for (int i = 2; i < PLAYERS; i++) {      /* the game falls back on these if it finds no free start */
        struct start *from = end > STARTS ? STARTS + i % (end - STARTS) : playerstarts + i % 2;
        copy_start(playerstarts + i, from->x, from->y, from->angle, i + 1);
    }
}

/* A level has been loaded, in a game with several players; the game itself then puts players 1 and 2 in their places. */
int net_level(void)
{
    net_sync();
    if (count > 2) more_starts();
    for (int i = 2; i < count; i++) {        /* as the game does for the first two */
        u32 mo = CALL(0x060177EC)(playerstarts[0].x << 16, playerstarts[0].y << 16, 0, 0);
        players[i].mo = mo;
        CALL(0x06010CF4)(i);
        CALL(0x060174CC)(mo);
    }
    return 0;
}

/* Deathmatch score screen: the game's own for 2 players, else a list. */
void net_scores(void)
{
    seen = 1;
    if (count <= 2) {
        CALL(0x0602B4AE)();
        return;
    }
    list_scores(16);
}

/* The status bar, every frame. */
void net_status(void)
{
    int deathmatch = NETGAME == 2, mine = players[CONSOLEPLAYER].frags;
    R32(0x06029CC8) = deathmatch ? 0x25E35440 : 0x25E34D40;     /* where the game draws the weapons' numbers: below the screen, or not */
    CALL(0x06029AA6)();
    if (!deathmatch) return;
    /* The bar's picture has the weapons' places: cover them with the metal around the armor's digits. */
    for (int y = 0; y < 4; y++)
        for (int x = 0; x < 8; x++)
            ((volatile u16 *)0x25E34D40)[64 * y + x] = ((u16 *)0x0608B7A8)[64 * !!y + 23 + (x + 3 * y) % 8];
    /* 64 lines further down is the layer above the picture */
    print_small(33, 64 + 29, "FRAGS");
    /* x, y, number, digits; a minus goes left of them */
    if (mine < 0) CALL(0x06029E66)(33, 64 + 27, mine, 2);
    else CALL(0x06029E66)(31, 64 + 27, mine, 3);
    if (!started) return;
    scored = count;
    seen = 0;
    self = CONSOLEPLAYER;
    for (int i = 0; i < count; i++) frags[i] = players[i].frags;
}

/* The players' places, folded into a byte: the server compares it between consoles. */
static int fingerprint(void)
{
    u32 v = 0;
    for (int i = 0; i < count; i++)
        if (PLAYER_MO(i)) v = (v << 5 | v >> 27) ^ R32(PLAYER_MO(i)) ^ R32(PLAYER_MO(i) + 4) << 1;
    v ^= v >> 16;
    return (v ^ v >> 8) & 0xFF;
}

static int failed(void)
{
    static const char *const why[] = {"", "MODEM STUCK", "DATA LOST", "LINE CLOSED", "OTHER PLAYER LEFT", "NO DATA", "FRAME LOST"};
    u8 m[3] = {ERROR, dead, line_errors};
    int lost = dead == STUCK || dead == CARRIER;
    if (!lost && dead != ENDED) send(3, m);
    print(10, 13, 0x06025F44);           /* the game's "NET ERROR" */
    print(10, 15, why[dead]);
    for (u32 from = VBLS; VBLS - from < 300;) draw_sync();   /* time to read it */
    started = 0;
    if (lost) leave();
    else to_lobby = 1;
    GAMEACTION = 5;
    NET_FAILED = 1;
    for (int i = 0; i < PLAYERS; i++) TICBUTTONS[i] = OLDTICBUTTONS[i] = 0;
    return 1;
}

int net_update(void)
{
    if (cable) return cable_update();
    idle = 0;
    u32 here = (u32)__builtin_frame_address(0);
    u32 me = CONSOLEPLAYER, buttons = TICBUTTONS[me], vbls = VBLSINFRAME[me];
    /* The options screen runs its own loop inside the level's: when it ends, the level starts counting again. */
    if (loop_frame && loop_frame != here) net_sync();
    loop_frame = here;
    if (!dead) {
        /* the pad's lowest 3 bits are unused */
        u8 m[5] = {INPUT, sent, fingerprint(), buttons >> 8, (buttons & 0xF8) | (vbls > 7 ? 7 : vbls)};
        send(5, m);
    }
    int now = sent++ - delay;            /* the frame whose buttons are used now */
    for (u32 from = VBLS; !dead && received <= now;) {
        handle(receive());
        if (VBLS - from > (now ? FRAME_VBLS : SYNC_VBLS)) dead = SILENT;
    }
    if (dead) return failed();
    for (int i = 0, pressed = PAUSED; i < PLAYERS; i++) {
        struct input *f = &frames[now % RING][i];
        if (i > 1) OLDTICBUTTONS[i] = used[i];           /* the game does it for the first two */
        if (now < 0) {
            /* Until the first ones arrive, a held button stays held: else it would count as pressed again. */
            OLDTICBUTTONS[i] = shared[i] & ~ignored[i];
            VBLSINFRAME[i] = 3;
        } else {
            shared[i] = f->buttons;
            VBLSINFRAME[i] = f->vbls;
        }
        ignored[i] = PAUSED && i != pauser ? 0xFFFF & ~PAD_START : ignored[i] & shared[i];
        TICBUTTONS[i] = used[i] = shared[i] & ~ignored[i];
        if (!pressed && TICBUTTONS[i] & ~OLDTICBUTTONS[i] & PAD_START) pressed = 1, pauser = i;
    }
    PAD_LOST = 0;                        /* a console without a pad just presses nothing */
    return 0;
}
