/* saturn_wait.c: where the browser loads it, and the part that stays in memory */
SECTIONS {
  .text 0x06010000 : { *(.text.start) *(.text*) *(.rodata*) . = ALIGN(4); _stays_from = .; }
  .stays 0x06005800 : AT(ADDR(.text) + SIZEOF(.text)) { _stays_to = .; *(.stays) *(.staysdata) . = ALIGN(4); _stays_end = .; }
  /DISCARD/ : { *(.comment) *(.eh_frame) }
}
