// RC Lab bare-metal RP2040 simulation firmware, Cortex-M0+ core 0.
// Test harness supplies clock, reset state, stack and sample parameters in SRAM.
// This is a simulator entry point, not a bootable board image.
typedef unsigned int u32;
#define REG(address) (*(volatile u32 *)(address))
#define SIO 0xd0000000u
#define ADC 0x4004c000u
#define CTRL(pin) (0x40014004u + 8u*(pin))
#define PARAM ((volatile u32 *)0x20000000u)

__attribute__((used,section(".text.entry")))
void entry(void) {
    const u32 pin = PARAM[0];
    const u32 mask = 1u << pin;
    const u32 lower = PARAM[1], upper = PARAM[2], wait = PARAM[3];
    REG(CTRL(pin)) = 5u;                 // GPIO function SIO
    REG(SIO + 0x14) = mask;              // OUT_SET
    REG(SIO + 0x24) = mask;              // OE_SET
    REG(ADC) = 1u;                       // enable, ADC0
    for (;;) {
        for (volatile u32 i = 0; i < wait; ++i) __asm__ volatile ("nop");
        REG(ADC) = 5u;                   // START_ONCE | EN
        while (!(REG(ADC) & 0x100u)) {}
        u32 sample = REG(ADC + 4) & 4095u;
        PARAM[4] = sample;
        if (sample >= upper) REG(SIO + 0x18) = mask;
        if (sample <= lower) REG(SIO + 0x14) = mask;
        PARAM[5] += 1u;                  // completed conversions for verification
    }
}
