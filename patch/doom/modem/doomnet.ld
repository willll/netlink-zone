/* 0x060728B0: the end of 0.BIN, where the appended part is loaded. 0x06006800: memory the game leaves empty. */
SECTIONS {
  .boot 0x060728B0 : { *(.boot) . = ALIGN(4); }
  .net 0x06006800 : AT(ADDR(.boot) + SIZEOF(.boot)) {
    _net_start = .; *(.text*) *(.rodata*) *(.data*) *(.bss*) *(COMMON) . = ALIGN(4); _net_end = .;
  }
  _net_words = (_net_end - _net_start) / 4;
  ASSERT(_net_end < 0x0600C000, "too big")
  /DISCARD/ : { *(.comment) *(.eh_frame) }
}
