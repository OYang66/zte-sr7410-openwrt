ENTRY(web_recovery_entry)
SECTIONS {
  . = 0x88000000;
  .text.entry : { KEEP(*(.text.web_recovery_entry)) }
  .text : { *(.text .text.*) }
  .rodata : { *(.rodata .rodata.*) }
  .data : { *(.data .data.*) }
  __bss_start = .;
  .bss : ALIGN(64) { *(.bss .bss.* COMMON) }
  __bss_end = .;
  /DISCARD/ : { *(.comment) *(.note*) *(.eh_frame*) }
}
