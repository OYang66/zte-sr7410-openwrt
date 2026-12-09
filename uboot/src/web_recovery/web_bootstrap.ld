ENTRY(prefix_boot)
SECTIONS {
  . = 0x840f8000;
  .text : {
    KEEP(*(.text.prefix_boot))
    *(.text* .rodata* .data*)
  }
  .bss : { *(.bss* COMMON) }
  /DISCARD/ : { *(.comment) *(.note*) *(.eh_frame*) }
}
