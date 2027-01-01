/* XBAND's loader asks whether there is a modem: Sega's developer build always says yes. This is the real check, put behind
   the loader's own memory. Without a modem, or with START held, the loader starts Doom instead of the XBAND menu. */
#define R8(a) (*(volatile unsigned char *)(a))
#define SPARE R8(0x2589501D)
#define LATCH R8(0x2582503D)

static void smpc(int command)
{
    while (R8(0x20100063) & 1) {}
    R8(0x20100063) = 1;
    R8(0x2010001F) = command;
    while (R8(0x20100063) & 1) {}
}

static int keeps(unsigned char v)
{
    SPARE = v;
    LATCH = 0;
    unsigned char got = SPARE;
    LATCH = 0;
    return got == v;
}

int _start(void)
{
    LATCH = 0;
    smpc(0x0A);                                  /* modem on */
    for (int tries = 0; tries < 100; tries++) {  /* 1.5 seconds */
        if (keeps(0x5A) && keeps(0xA1)) return 1;
        for (int i = 0; i < 100000; i++) __asm__ volatile("");
    }
    smpc(0x0B);
    return 0;
}
