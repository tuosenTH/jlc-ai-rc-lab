// RC Lab input-direction fixture. The host supplies timestamps and external pin levels.
// A Cortex-M0+ core reads all eight SIO bits in a single load and commits words to SRAM.
typedef unsigned int word;
#define REG(a) (*(volatile word *)(a))
#define PARAM ((volatile word *)0x20001000u)
#define SAMPLES ((volatile word *)0x20002000u)
#define INPUT 0xd0000004u
#define CTRL(n) (0x40014004u + 8u * (n))
#define PAD(n) (0x4001c004u + 4u * (n))

__attribute__((used,section(".text.entry")))
void entry(void) {
    const word base = PARAM[0];
    const word mask = 255u << base;
    REG(0xd0000028u) = mask;   // GPIO_OE_CLR, never drive the analyzer input.
    for (word i = base; i < base + 8; ++i) {
        REG(CTRL(i)) = 5u;
        REG(PAD(i)) = 0x42u;   // IE, Schmitt, no internal pull.
    }
    PARAM[1] = 1;
    for (word index = 0; index < 512; ++index) {
        while (PARAM[2] == index) {}
        const word raw = REG(INPUT);
        SAMPLES[index] = (raw >> base) & 255u;
        PARAM[3] = index + 1;
    }
    for (;;) {}
}
