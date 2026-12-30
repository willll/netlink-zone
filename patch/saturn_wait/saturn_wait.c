/** @file
 * Lets a real Saturn wait for a game call without a phone line that rings (Daytona USA CCE NetLink Edition, US).
 *
 * The zone's Wait link sends this as application/x-planetweb-app-segasaturn: the game's browser loads it at 0x06010000,
 * over its own first bytes, and jumps to it. It starts the disc's NETLINK/XS028000.EXE as the disc's own Wait link does,
 * with one change, made in memory each time the game's menu is loaded: its modem setup text ends in DT0. So the game
 * calls its bridge before it waits, and the bridge sends the RING and CONNECT that a ringing line would bring.
 *
 * After a race the game restarts the disc, which wipes the memory, and its menu would be the original again. So a part
 * of this program stays in memory, takes that restart's place and starts XS028000.EXE itself.
 *
 * The Dial link sends what dial_program() in zone/programs.py makes from this one: launch code 7, and no DT0.
 *
 * Build: make, in the folder above.
 */
typedef unsigned char u8;    ///< a byte
typedef unsigned short u16;  ///< 16 bits
typedef unsigned int u32;    ///< 32 bits
#define R8(a) (*(volatile u8 *)(a))  ///< the 8 bits at the address a
#define R16(a) (*(volatile u16 *)(a)) ///< the 16 bits at the address a
#define R32(a) (*(volatile u32 *)(a)) ///< the 32 bits at the address a
typedef int (*routine)(int, int);  ///< a routine of the BIOS

#define BIOS_SETINT 0x06000300  ///< pointer to the BIOS routine for setting interrupts: the menu calls it as it starts
#define BIOS_SETVECTOR 0x06000310  ///< to the one for the processor's vectors; both take 0 for "the BIOS's own"
#define BIOS_SETMASK 0x06000340  ///< to the one that switches interrupts off
#define BIOS_BOOT 0x0600029c  ///< to the one that starts the disc again, as the game does after a race
#define BIOS_CONSOLE 0x0600026c  ///< and to the one that goes to the console's own screen
#define LAUNCH 0x06000210  ///< what XS028000.EXE is to do: a code, then "Richard"
#define STARTER 0x00280000  ///< where it runs
#define STARTER_FAD (0xaad + 150)  ///< where it is on the disc
#define STARTER_SECTORS 24  ///< its size
#define PURGE_CACHE() (R8(0xfffffe92) |= 0x10)  ///< so that changed code is read again

// -- the part that stays, at 0x06005800: between the game's modem library and its menu, used by nothing
#define STAYS __attribute__((section(".stays")))           ///< code of the part that stays
#define STAYS_DATA __attribute__((section(".staysdata")))  ///< its data
STAYS_DATA u32 bios_setint = 1;  ///< the BIOS's own routine, which setint() stands in for
STAYS_DATA u32 bios_boot = 1;    ///< the same for boot()

/// The two routines that text takes the place of: "free the text", which does nothing, and "get the text".
STAYS_DATA u16 routines[8] = {0x000b, 0x0009, 0xd001, 0x000b, 0x0009, 0x0009, 0x0602, 0xbeac};
/// The game's own text (`&Q6`, `\\N`), with error correction if the bridge's modem agrees: a damaged byte freezes the race.
/// And DT0.
STAYS_DATA char text[52] = "AT &F0&D0&Q5&S1E0V1&C1W2L3M1s7=50s8=1\\N3DT0\r";

/// The menu calls this as it starts: if it is the menu this program knows, its modem text is changed first.
STAYS int setint(int vector, int handler)
{
    if (R32(0x0602b6bc) == 0x0602bec0 && R32(0x0602be9c) == 0x2f862fe6 && R32(0x0602bedc) == 0x06006110) {
        for (int i = 0; i < 16; i += 2) R16(0x0602be9c + i) = routines[i / 2];
        for (int i = 0; i < 52; i++) R8(0x0602beac + i) = text[i];
        R32(0x0602b6bc) = 0x0602bea0;
        PURGE_CACHE();
    }
    return ((routine)bios_setint)(vector, handler);
}

#define HIRQ R16(0x25890008)                ///< the CD block's flags
#define CR(n) R16(0x25890014 + 4 * (n))     ///< its command registers, 1 to 4
/// Waits for one of these flags of the CD block; 0 if none comes.
STAYS static int wait_hirq(int bits)
{
    for (int i = 0; i < 3000000; i++)
        if (HIRQ & bits) return 1;
    return 0;
}

/// A command to the CD block, and the flags to wait for after it; its answer's last word, or -1.
STAYS static int cd(int c1, int c2, int c3, int c4, int also)
{
    HIRQ = ~(1 | also);
    CR(1) = c1, CR(2) = c2, CR(3) = c3, CR(4) = c4;
    if (!wait_hirq(1)) return -1;
    c1 = CR(1), c2 = CR(2), c3 = CR(3), c4 = CR(4);
    if ((c1 & 0xff00) == 0xff00 || (also && !wait_hirq(also))) return -1;
    return c4;
}

/// Loads XS028000.EXE from the disc; 0 if that fails, or if it is not the one this program knows.
STAYS static int load_starter(void)
{
    u32 *to = (u32 *)(STARTER | 0x20000000);
    cd(0x7500, 0, 0, 0, 0x200);                 // abort what the game was reading
    cd(0x0600, 0, 0, 0, 0);                     // end its transfer
    if (cd(0x48fc, 0, 0, 0, 0x40) < 0 ||        // reset the buffers and filters
        cd(0x6000, 0, 0, 0, 0x40) < 0 ||        // 2048-byte sectors
        cd(0x3000, 0, 0, 0, 0x40) < 0 ||        // disc to filter 0, buffer 0
        cd(0x1080, STARTER_FAD, 0x0080, STARTER_SECTORS, 0) < 0) return 0;
    for (int s = 0; s < STARTER_SECTORS; s++) {
        int n = 0;
        for (int i = 0; i < 200000 && n < 1; i++) n = cd(0x5100, 0, 0, 0, 0);
        if (n < 1 || cd(0x6300, 0, 0, 1, 2) < 0) return 0;
        for (int i = 0; i < 512; i++) *to++ = R32(0x25818000);
        if (cd(0x0600, 0, 0, 0, 0) < 0) return 0;
    }
    to = (u32 *)(STARTER | 0x20000000);
    return to[0] == 0xe100d003 && to[0xa74 / 4] == 0x40118903 && to[0x478 / 4] == 0x00526963;
}

/// A command to the chip that switches processors and sound.
STAYS static void smpc(int command)
{
    while (R8(0x20100063) & 1) {}
    R8(0x20100063) = 1;
    R8(0x2010001f) = command;
    while (R8(0x20100063) & 1) {}
}

/// The game calls this to restart the disc: after a race, it starts the menu instead.
STAYS int boot(int a, int b)
{
    if (R8(LAUNCH) >= 1 && R8(LAUNCH) <= 3 && R8(LAUNCH + 1) == 'R' && R32(LAUNCH + 4) == 0x68617264) {  // from a race, to the menu
        __asm__ volatile("ldc %0,sr" ::"r"(0xf0));
        R32(0x25fe00a0) = 0xbfff;               // no interrupts, no DMA
        R32(0x25fe0010) = R32(0x25fe0030) = R32(0x25fe0050) = 0;
        R32(0xffffff8c) = R32(0xffffff9c) = 0;
        R8(0xfffffe10) = 1;
        smpc(0x03);                             // the second processor and the sound's off
        smpc(0x07);
        R16(0x25d00004) = 0;                    // no more drawing, black screen
        R16(0x25f80000) = 0;
        if (load_starter()) {
            R8(0x06000ccc) = 0;                 // the race's note to the next program: "stay in the folder DAYTONA"
            // the race's interrupt routines, soon overwritten by the menu: back to the BIOS's own
            for (int v = 0; v < 128; v++) ((routine)R32(BIOS_SETVECTOR))(v, 0);
            for (int v = 0x40; v < 0x60; v++) ((routine)bios_setint)(v, 0);
            for (int v = 4; v < 11; v++) R32(0x06000400 + 4 * v) = R32(0x06000000 + 4 * v);  // second processor
            ((routine)R32(BIOS_SETMASK))(-1, 0);
            PURGE_CACHE();
            ((routine)STARTER)(0, 0);
        }
    }
    return ((routine)bios_boot)(a, b);
}

// -- the part the browser runs
extern u32 stays_from[];  ///< the part that stays, as loaded (saturn_wait.ld)
extern u32 stays_to[];    ///< where it goes
extern u32 stays_end[];   ///< and ends
static const char launch[8] = "\x08Richard";  ///< what the disc's own Wait link leaves at LAUNCH

/// Where the browser jumps to.
__attribute__((section(".text.start"), noreturn)) void start(void)
{
    // GFS_NameToId and GFS_Load of the browser's copy of Sega's disc library, still in memory with its "XS028000.EXE"
    int id = ((int (*)(const char *))0x0606a9ec)((const char *)0x06012e2c);
    if (id >= 0 && ((int (*)(int, int, u32, int))0x0606af44)(id, 0, STARTER, -1) > 0) {
        u32 setint_was = R32(BIOS_SETINT), boot_was = R32(BIOS_BOOT);
        if (setint_was == (u32)setint) setint_was = bios_setint, boot_was = bios_boot;  // these links used before
        for (int i = 0; i < stays_end - stays_to; i++) stays_to[i] = stays_from[i];
        R32(&bios_setint) = setint_was, R32(&bios_boot) = boot_was;
        R32(BIOS_SETINT) = (u32)setint;
        R32(BIOS_BOOT) = (u32)boot;
        for (int i = 0; i < 8; i++) R8(LAUNCH + i) = ((volatile const char *)launch)[i];
        PURGE_CACHE();
        ((void (*)(void))STARTER)();
    }
    ((void (*)(void))R32(BIOS_CONSOLE))();      // as the browser leaves on an error: back to the console's own screen
    for (;;) {}
}
