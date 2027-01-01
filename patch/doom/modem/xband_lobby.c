/* "Go to the Doom lobby?" in XBAND's menu dials the lobby: XBAND's own code connects Saturns where Doom's never did. This is
   called again and again instead of XBAND's look for the other player's RING, see to_lobby() in build.py. With a carrier on
   the line, Doom starts and takes over the open line (see dial() in doomnet.c). It returns 0: keep waiting.
   A mark and the player's name wait for Doom in memory that neither XBAND nor Doom uses. */
#define R8(a) (*(volatile unsigned char *)(a))
#define start_game() ((void (*)(void))0x06027904)()
#define own_player() ((const char *(*)(void))0x0602857C)()
#define copy_string(from, to) ((void (*)(const char *, char *))0x06028118)(from, to)
#define LEFT_FOR_DOOM ((struct { int mark; char name[34]; } *)0x06005200)    /* as in doomnet.c */

int _start(void)
{
    int carrier = R8(0x25895019) & 0x80;
    R8(0x2582503D) = 0;
    if (carrier) {
        copy_string(own_player() + 46, LEFT_FOR_DOOM->name);
        LEFT_FOR_DOOM->mark = (int)LEFT_FOR_DOOM;     /* a value that is not there by chance */
        start_game();
    }
    return 0;
}
