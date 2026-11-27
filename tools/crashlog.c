// Native crash logger placed inside the engine (build_apk.py --crash-log).
//
// Neither Android's crash dumper nor the game's reporter leaves a trace of the
// engine's segmentation faults, so install our own handler when the engine is
// loaded. It logs (tag FM19) the faulting address and the chain of return
// addresses, each as library + offset, then lets the signal take the process down.
//
// Freestanding code linked at its final address: no writable data, and libc is
// reached through the engine's own PLT (addresses come from the linker).
#include <stdint.h>

typedef unsigned long size_t;
struct sigaction_t { int flags; void *handler; unsigned long mask; void *restorer; };
struct phdr { uint32_t type, flags; uint64_t offset, vaddr, paddr, filesz, memsz, align; };
struct phdr_info { uint64_t base; const char *name; const struct phdr *headers; uint16_t count; };

int __android_log_print(int priority, const char *tag, const char *format, ...);
int sigaction(int signal, const struct sigaction_t *action, struct sigaction_t *old);
void *signal(int signal, void *handler);
int dl_iterate_phdr(int (*callback)(struct phdr_info *, size_t, void *), void *data);

#define LOG(...) __android_log_print(6, "FM19", __VA_ARGS__)
#define SA_SIGINFO 4
#define SA_ONSTACK 0x08000000

struct lookup { uint64_t address, offset; const char *name; };

static int find(struct phdr_info *info, size_t size, void *data) {
    struct lookup *want = data;
    for (int i = 0; i < info->count; i++) {
        const struct phdr *p = &info->headers[i];
        uint64_t start = info->base + p->vaddr;
        if (p->type == 1 && want->address >= start && want->address < start + p->memsz) {
            want->offset = want->address - info->base;
            want->name = info->name;
            return 1;
        }
    }
    return 0;
}

static void describe(const char *what, uint64_t address) {
    struct lookup want = {address, 0, 0};
    dl_iterate_phdr(find, &want);
    const char *name = want.name, *slash = name;
    if (name) {
        for (const char *c = name; *c; c++)
            if (*c == '/') slash = c + 1;
        LOG("crash %s %s+0x%llx", what, slash, (unsigned long long)want.offset);
    } else {
        LOG("crash %s 0x%llx (no library)", what, (unsigned long long)address);
    }
}

static int in_engine(uint64_t address) {
    struct lookup want = {address, 0, 0};
    dl_iterate_phdr(find, &want);
    if (!want.name) return 0;
    for (const char *c = want.name; *c; c++)
        if (c[0] == 'F' && c[1] == 'I' && c[2] == 'F' && c[3] == 'A' && c[4] == 'M') return 1;
    return 0;
}

// The engine's frame chain often ends early, so also list every word on the stack
// that points just past a call in the engine. Some may be left over from before.
static void scan(uint64_t sp) {
    const uint64_t *word = (const uint64_t *)sp;
    for (int i = 0, found = 0; i < 2048 && found < 48; i++) {
        uint64_t address = word[i];
        if ((address & 3) || !in_engine(address - 4)) continue;
        uint32_t before = *(const uint32_t *)(address - 4);
        if ((before & 0xFC000000) != 0x94000000 && (before & 0xFFFFFC1F) != 0xD63F0000) continue;
        describe("stack", address);
        found++;
    }
}

// arm64 bionic ucontext: uc_mcontext starts at byte 176 as
// { fault_address, regs[31], sp, pc, pstate }.
static void handler(int signal, void *info, void *context) {
    const uint64_t *machine = (const uint64_t *)((const char *)context + 176);
    const uint64_t *regs = machine + 1;
    uint64_t sp = machine[32], pc = machine[33], fp = regs[29];
    LOG("crash signal %d fault address 0x%llx", signal, (unsigned long long)machine[0]);
    describe("pc", pc);
    describe("lr", regs[30]);
    for (int i = 0; i < 24 && !(fp & 15) && fp >= sp && fp - sp < 0x800000; i++) {
        const uint64_t *frame = (const uint64_t *)fp;
        describe("frame", frame[1]);
        if (frame[0] <= fp) break;
        fp = frame[0];
    }
    scan(sp);
    struct sigaction_t fatal = {0, 0 /* SIG_DFL */, 0, 0};
    sigaction(signal, &fatal, 0);           // the faulting instruction runs again
}

void install(void) {
    static const int signals[] = {4 /* ILL */, 6 /* ABRT */, 7 /* BUS */, 8 /* FPE */, 11 /* SEGV */};
    // Filled at run time: an initialised constant would hold the handler's link
    // address, which nothing relocates when the library is loaded.
    volatile struct sigaction_t action;
    action.flags = SA_SIGINFO | SA_ONSTACK;
    action.handler = (void *)handler;
    action.mask = 0;
    action.restorer = 0;
    int failed = 0;
    for (int i = 0; i < 5; i++)
        failed |= sigaction(signals[i], (const struct sigaction_t *)&action, 0);
    LOG("crash logger installed (%d)", failed);
}

// The engine installs crash handlers of its own afterwards, which would replace
// ours; build_apk.py sends its sigaction() and signal() calls here instead.
static int claimed(int number) {
    return number == 4 || number == 6 || number == 7 || number == 8 || number == 11;
}

int kept_sigaction(int number, const struct sigaction_t *action, struct sigaction_t *old) {
    return sigaction(number, claimed(number) ? 0 : action, old);
}

void *kept_signal(int number, void *handler_) {
    return claimed(number) ? 0 : signal(number, handler_);
}

// Entered by a branch that replaces the first instruction of JNI_OnLoad.
__attribute__((naked, section(".text.entry"))) void entry(void) {
    __asm__("stp x29, x30, [sp, #-32]!\n"
            "stp x0, x1, [sp, #16]\n"
            "bl install\n"
            "ldp x0, x1, [sp, #16]\n"
            "ldp x29, x30, [sp], #32\n"
            "sub sp, sp, #0x20\n"           // displaced
            "b resume\n");
}
