! Lets a real Saturn wait for a game call without a phone line that rings (Daytona USA CCE NetLink Edition, US).
! The zone's Wait link sends this as application/x-planetweb-app-segasaturn: the game's browser loads it at
! 0x06010000, over its own first bytes, and jumps to it. It reads the disc's NETLINK/XS028000.EXE with the disc
! library in the browser, still in memory, and starts it as the disc's own Wait link does, with one change, made in
! memory once the game is loaded: its modem setup text ends in DT0. So the game calls its bridge before it waits, and the bridge
! sends the RING and CONNECT that a ringing line would bring.
!
! Build: sh2eb-elf-as -big -o w.o saturn_wait.s && sh2eb-elf-objcopy -O binary -j .text w.o w.bin
! then: base64 -w 108 w.bin, into WAIT_PROGRAM in netlink_zone.py
 .text
start:
 mov.l name,r4
 mov.l name_to_id,r0
 jsr @r0
 nop
 cmp/pz r0
 bf fail
 mov r0,r4
 mov #0,r5
 mov.l starter,r6
 mov.l load,r0
 jsr @r0
 mov #-1,r7            ! the whole file
 cmp/pl r0
 bf fail
 ! Call hook where the starter, once XBAND.BIN is loaded, would report a disc error. Another starter: leave it alone.
 mov.l site,r1
 mov.l @r1,r0
 mov.l old1,r2
 cmp/eq r2,r0
 bf go
 mov.l @(4,r1),r0
 mov.l old2,r2
 cmp/eq r2,r0
 bf go
 mov.l new1,r0
 mov.l r0,@r1
 mov.l new2,r0
 mov.l r0,@(4,r1)
 mov.l pointer,r1
 mov.l hook_at,r2
 mov.l r2,@r1
 mova hook,r0
 mov r0,r1
 mov #(hook_end-hook)/4,r3
1: mov.l @r1+,r0
 mov.l r0,@r2
 dt r3
 bf/s 1b
 add #4,r2
go:
 mov.l launch,r1       ! as <A mpathlaunch="8"> leaves it
 mov.l launch1,r0
 mov.l r0,@r1
 mov.l launch2,r0
 mov.l r0,@(4,r1)
 mov.l ccr,r1          ! empty the instruction cache
 mov.b @r1,r0
 or #0x10,r0
 mov.b r0,@r1
 mov.l starter,r0
 jmp @r0
 nop
fail:                  ! as the browser leaves on an error: back to the console's own screen
 mov.l exit,r1
 mov.l @r1,r1
 jsr @r1
 nop
2: bra 2b
 nop
 .align 2
name_to_id: .long 0x0606a9ec   ! GFS_NameToId and GFS_Load of the browser's copy of Sega's disc library
load: .long 0x0606af44
name: .long 0x06012e2c   ! "XS028000.EXE"
starter: .long 0x00280000
site: .long 0x00280a74
old1: .long 0x40118903   ! cmp/pz r0; bt
old2: .long 0xd416d107   ! mov.l 0x280ad4,r4; mov.l 0x280a98,r1
new1: .long 0x40110009   ! cmp/pz r0; nop
new2: .long 0xd416d116   ! mov.l 0x280ad4,r4; mov.l 0x280ad4,r1
pointer: .long 0x00280ad4
hook_at: .long 0x002e0000
launch: .long 0x06000210
launch1: .long 0x08526963
launch2: .long 0x68617264
ccr: .long 0xfffffe92
exit: .long 0x0600026c

hook:                  ! at 0x002e0000, position independent; the starter jumps to the game after it
 mov.l getter,r2
 mov.l @r2,r0
 mov.l getter_old,r1
 cmp/eq r1,r0
 bf 4f                 ! another version of the game: leave it alone
 mov.l getter_new,r0
 mov.l r0,@r2
 mov.l place,r2
 mova new,r0
 mov r0,r1
 mov #(new_end-new)/4,r3
3: mov.l @r1+,r0
 mov.l r0,@r2
 dt r3
 bf/s 3b
 add #4,r2
4: mov.l ccr2,r1
 mov.b @r1,r0
 or #0x10,r0
 rts
 mov.b r0,@r1
 .align 2
getter: .long 0x0602b6bc     ! where the game's modem setup finds the function that gives its text
getter_old: .long 0x0602bec0
getter_new: .long 0x0602bea0
place: .long 0x0602be9c      ! that function and the one before, which frees the text: used nowhere else
ccr2: .long 0xfffffe92
new:
 rts                   ! 0x0602be9c: free nothing
 nop
 mov.l 5f,r0           ! 0x0602bea0: our text
 rts
 nop
 nop
5: .long 0x0602beac
 .ascii "AT &F0&D0&Q6&S1E0V1&C1W2L3M1s7=50s8=1\\NDT0\r\0"  ! the game's own, and DT0
 .align 2
new_end:
hook_end:
