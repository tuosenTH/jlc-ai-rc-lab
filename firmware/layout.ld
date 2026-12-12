ENTRY(entry)
SECTIONS {
 . = 0x10000000;
 .text : { KEEP(*(.text.entry)) *(.text*) *(.rodata*) }
 /DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.comment) *(.note*) }
}
