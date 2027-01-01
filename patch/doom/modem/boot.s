! Appended to 0.BIN and run first: copies the network code to its place, then starts the game as before.
! The game clears this memory right after.
        .section .boot, "ax"
        .align 2
        mova    code, r0
        mov     r0, r1
        mov.l   to, r2
        mov.l   words, r3
1:      mov.l   @r1+, r0
        mov.l   r0, @r2
        dt      r3
        bf/s    1b
        add     #4, r2
        mov.l   ccr, r1                 ! purge the cache
        mov.b   @r1, r0
        or      #0x10, r0
        mov.b   r0, @r1
        mov.l   game, r0
        jmp     @r0
        nop
        .align 2
to:     .long   _net_start
words:  .long   _net_words
ccr:    .long   0xFFFFFE92
game:   .long   0x06031ED0
code:
