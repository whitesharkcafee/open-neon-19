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
    // In the engine's asset handler x19 holds the group; +0x470 is the scene it
    // looks the stadium up by, in the table 0x49eda68 of the loaded library.
    struct lookup at = {regs[30], 0, 0};
    dl_iterate_phdr(find, &at);
    if (at.offset == 0x9f68d8) {
        const uint64_t *table = (const uint64_t *)(regs[30] - 0x9f68d8 + 0x49eda68);
        const uint64_t *object = (const uint64_t *)table[*(const int *)(regs[19] + 0x470) & 3];
        LOG("crash x21 %llx object data %llx %llx %llx %llx %llx", (unsigned long long)regs[21],
            (unsigned long long)object[0], (unsigned long long)object[1], (unsigned long long)object[2],
            (unsigned long long)object[3], (unsigned long long)object[4]);
        LOG("crash scene %d stadiums %llx %llx %llx", *(const int *)(regs[19] + 0x470),
            (unsigned long long)table[0], (unsigned long long)table[1], (unsigned long long)table[2]);
    }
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

// Log every Lua error. The release build prints none, so a render script that
// fails just leaves its objects uncreated. Entered in place of luaD_throw(L, status)
// (L->top at +16; a string's type byte at +12, its text at +32).
__attribute__((used)) static void log_lua_error(const char *L, int status) {
    const char *top = *(const char *const *)(L + 16);
    const char *string = *(const char *const *)(top - 16);
    int type = *(const int *)(top - 8);
    if (status > 1 && (type & 0x0F) == 4)
        LOG("lua error %d: %s", status, string + 32);
    else if (status > 1)
        LOG("lua error %d (no message)", status);
    // A bad loop limit is raised by the interpreter itself, so the running frame
    // is Lua: show its last instructions (L->ci at +32, ci->savedpc at +40).
    int limit = 0;
    if (status > 1 && (type & 0x0F) == 4)
        for (const char *c = string + 32; *c; c++)
            if (c[0] == '\'' && c[1] == 'f' && c[2] == 'o') limit = 1;
    if (limit) {
        const uint32_t *pc = *(const uint32_t *const *)(*(const char *const *)(L + 32) + 40);
        for (int i = 8; i > 0; i--)
            LOG("lua code -%d %08x", i, pc[-i]);
    }
}

__attribute__((naked)) void lua_hook(void) {
    __asm__("stp x0, x1, [sp, #-32]!\n"
            "str x30, [sp, #16]\n"
            "bl log_lua_error\n"
            "ldr x30, [sp, #16]\n"
            "ldp x0, x1, [sp], #32\n"
            "stp x21, x20, [sp, #-32]!\n"       // the instruction this replaced
            "b lua_resume_throw\n");
}

// Which stadium objects the render scripts create (and for which index).
__attribute__((used)) static void log_stadium(int index) { LOG("stadium created, index %d", index); }

__attribute__((naked)) void stadium_hook(void) {
    __asm__("stp x0, x1, [sp, #-32]!\n"
            "str x30, [sp, #16]\n"
            "bl log_stadium\n"
            "ldr x30, [sp, #16]\n"
            "ldp x0, x1, [sp], #32\n"
            "stp x21, x20, [sp, #-32]!\n"      // the instruction this replaced
            "b stadium_resume\n");
}

__attribute__((used)) static void log_stadium_gone(const uint64_t *object) { LOG("stadium destroyed %llx", (unsigned long long)object); }

__attribute__((naked)) void stadium_end_hook(void) {
    __asm__("stp x0, x1, [sp, #-32]!\n"
            "str x30, [sp, #16]\n"
            "bl log_stadium_gone\n"
            "ldr x30, [sp, #16]\n"
            "ldp x0, x1, [sp], #32\n"
            "str x22, [sp, #-48]!\n"            // the instruction this replaced
            "b stadium_end_resume\n");
}

// The object as its constructor leaves it (to compare with it at a crash).
__attribute__((used)) static void log_stadium_made(const uint64_t *o) {
    LOG("stadium object %llx: %llx %llx %llx %llx %llx", (unsigned long long)o, (unsigned long long)o[0],
        (unsigned long long)o[1], (unsigned long long)o[2], (unsigned long long)o[3], (unsigned long long)o[4]);
}

__attribute__((naked)) void stadium_made_hook(void) {
    __asm__("mov x0, x20\n"
            "bl log_stadium_made\n"
            "ldp x19, x30, [sp, #16]\n"         // the instruction this replaced
            "b stadium_made_resume\n");
}

// The animation packages: the loader skips, silently, any it cannot open.
__attribute__((used)) static void log_package(const char *name, const void *file) {
    LOG("package %s %s", name, file ? "opened" : "NOT opened");
}

__attribute__((naked)) void package_hook(void) {
    __asm__("stp x0, x30, [sp, #-16]!\n"
            "mov x1, x0\n"
            "mov x0, x23\n"
            "bl log_package\n"
            "ldp x0, x30, [sp], #16\n"
            "cmp x0, #0\n"                      // the instruction this replaced
            "b package_resume\n");
}

// The state of a file operation, asked of a big file that never opened too (there
// is no handle then, and the engine's getter crashes): say it is finished, and
// name the file.
extern __attribute__((visibility("hidden"))) const char bigfile_name[];

int file_state(const void *loader, const char *handle) {
    if (!handle) {
        LOG("big file not opened: %.200s", bigfile_name);
        return 3;
    }
    __asm__ volatile("dmb ish");
    return *(const volatile int *)(handle + 0x38) & 0x0F;
}

// After the big-file loader opens its file. It is asked for an unnamed one before
// anything has named it, and then fails further on: go idle (state 12) instead of
// waiting for the open (3).
extern __attribute__((visibility("hidden"))) const char bigfile_path[];

__attribute__((used)) static int state_after_open(const void *handle) {
    LOG("big file open: '%.200s' %s", bigfile_path, handle ? "" : "(no handle)");
    return handle && bigfile_path[0] ? 3 : 12;
}

__attribute__((naked)) void open_hook(void) {
    __asm__("stp x0, x30, [sp, #-16]!\n"
            "mov x0, x8\n"
            "bl state_after_open\n"
            "mov w8, w0\n"
            "ldp x0, x30, [sp], #16\n"
            "b open_resume\n");
}

// The route to a drill, step by step: the mode the menus choose, the drill block
// of the match state, the mode a match starts in and the drill file loaded.
#define SAVE "stp x0, x1, [sp, #-176]!\n stp x2, x3, [sp, #16]\n stp x4, x5, [sp, #32]\n" \
    "stp x6, x7, [sp, #48]\n stp x8, x9, [sp, #64]\n stp x10, x11, [sp, #80]\n" \
    "stp x12, x13, [sp, #96]\n stp x14, x15, [sp, #112]\n stp x16, x17, [sp, #128]\n" \
    "str x30, [sp, #144]\n"
#define RESTORE "ldr x30, [sp, #144]\n ldp x16, x17, [sp, #128]\n ldp x14, x15, [sp, #112]\n" \
    "ldp x12, x13, [sp, #96]\n ldp x10, x11, [sp, #80]\n ldp x8, x9, [sp, #64]\n" \
    "ldp x6, x7, [sp, #48]\n ldp x4, x5, [sp, #32]\n ldp x2, x3, [sp, #16]\n" \
    "ldp x0, x1, [sp], #176\n"

__attribute__((used)) static void log_mode(int mode) { LOG("drill: menus chose mode %d", mode); }
__attribute__((used)) static void log_state(const void *drill) { LOG("drill: match state drill block %p", drill); }
__attribute__((used)) static void log_start(int mode) { LOG("drill: match starts in mode %d", mode); }
__attribute__((used)) static void log_drill(const char *source) {
    const char *name = source + 8;      // a string: inline, or a pointer first
    if (source[0x1f] < 0) name = *(const char *const *)name;
    LOG("drill: load wanted %d '%.100s'", source[0x28], source[0x28] ? name : "");
}

// The drill service: its state and flags, whenever they change, and its script's
// start. The last values seen are kept in the spare end of gl_stats.
__attribute__((used)) static void log_service(const unsigned char *service, const int *state) {
    extern __attribute__((visibility("hidden"))) volatile unsigned gl_stats[];
    unsigned now = 1u | (unsigned)*state << 8 | service[0x21670] << 16 | service[0x21671] << 20 |
                   service[0x21672] << 24 | service[0x21673] << 28;
    if (gl_stats[900] == now) return;
    gl_stats[900] = now;
    LOG("drill: service state %d flags %d %d %d %d", *state, service[0x21670], service[0x21671],
        service[0x21672], service[0x21673]);
}
__attribute__((used)) static void log_script(void) { LOG("drill: script starts"); }

__attribute__((naked)) void service_hook(void) {
    __asm__(SAVE "mov x0, x19\n mov x1, x24\n bl log_service\n" RESTORE "ldr w8, [x24]\n b service_resume\n");
}
__attribute__((naked)) void script_hook(void) {
    __asm__(SAVE "bl log_script\n" RESTORE "sub sp, sp, #0x90\n b script_resume\n");
}

// The checks that give the screen the drill's display instead of a match's.
__attribute__((used)) static void log_hud(const char *what, unsigned long value) {
    LOG("hud: %s %#lx", what, value);
}
static const char what_hudtype[] __attribute__((used)) = "match type";
__attribute__((naked)) void hudtype_hook(void) {
    __asm__(SAVE "mov x1, x0\n adrp x0, what_hudtype\n add x0, x0, :lo12:what_hudtype\n bl log_hud\n" RESTORE
            "cmp w0, #0x3\n b hudtype_resume\n");
}
static const char what_hudservice[] __attribute__((used)) = "passed the first check, service";
__attribute__((naked)) void hudservice_hook(void) {
    __asm__(SAVE "mov x1, x21\n adrp x0, what_hudservice\n add x0, x0, :lo12:what_hudservice\n bl log_hud\n" RESTORE
            "ldr x8, [x21]\n b hudservice_resume\n");
}
static const char what_hudentry[] __attribute__((used)) = "entry";
__attribute__((naked)) void hudentry_hook(void) {
    __asm__(SAVE "mov x1, x8\n adrp x0, what_hudentry\n add x0, x0, :lo12:what_hudentry\n bl log_hud\n" RESTORE
            "ldr x0, [x8, #0x18]\n b hudentry_resume\n");
}
static const char what_hudvalue[] __attribute__((used)) = "entry value (4: match)";
__attribute__((naked)) void hudvalue_hook(void) {
    __asm__(SAVE "mov x1, x0\n adrp x0, what_hudvalue\n add x0, x0, :lo12:what_hudvalue\n bl log_hud\n" RESTORE
            "cmp w0, #0x4\n b hudvalue_resume\n");
}
static const char what_hudmatch[] __attribute__((used)) = "falls back to a match";
__attribute__((naked)) void hudmatch_hook(void) {
    __asm__(SAVE "mov x1, xzr\n adrp x0, what_hudmatch\n add x0, x0, :lo12:what_hudmatch\n bl log_hud\n" RESTORE
            "ldr x21, [x19, #0x4d0]\n b hudmatch_resume\n");
}

static const char what_hudmethod[] __attribute__((used)) = "asked of (offset from log_hud)";
__attribute__((naked)) void hudmethod_hook(void) {
    __asm__(SAVE "adrp x1, log_hud\n add x1, x1, :lo12:log_hud\n sub x1, x9, x1\n adrp x0, what_hudmethod\n add x0, x0, :lo12:what_hudmethod\n bl log_hud\n" RESTORE
            "add x8, sp, #0x2e8\n b hudmethod_resume\n");
}

static const char what_chid0[] __attribute__((used)) = "current season";
static const char what_chid1[] __attribute__((used)) = "current week";
static const char what_chid2[] __attribute__((used)) = "current challenge";
__attribute__((naked)) void chid_hook(void) {
    __asm__(SAVE "mov x1, x22\n adrp x0, what_chid0\n add x0, x0, :lo12:what_chid0\n bl log_hud\nmov x1, x23\n adrp x0, what_chid1\n add x0, x0, :lo12:what_chid1\n bl log_hud\nmov x1, x21\n adrp x0, what_chid2\n add x0, x0, :lo12:what_chid2\n bl log_hud\n" RESTORE
            "add x8, sp, #0x18\n b chid_resume\n");
}
static const char what_chweek0[] __attribute__((used)) = "week found";
__attribute__((naked)) void chweek_hook(void) {
    __asm__(SAVE "ldr x1, [sp, #64]\n adrp x0, what_chweek0\n add x0, x0, :lo12:what_chweek0\n bl log_hud\n" RESTORE
            "ldr x0, [x8, #0x18]\n b chweek_resume\n");
}
static const char what_chfound0[] __attribute__((used)) = "challenge";
__attribute__((naked)) void chfound_hook(void) {
    __asm__(SAVE "ldr x1, [sp, #64]\n adrp x0, what_chfound0\n add x0, x0, :lo12:what_chfound0\n bl log_hud\n" RESTORE
            "str x8, [x19]\n b chfound_resume\n");
}

// The sequence after a game: whether it runs, and what decides its branch.
static const char what_endrun[] __attribute__((used)) = "after the game: sequence entered, service";
static const char what_endbool[] __attribute__((used)) = "after the game: match setting";
static const char what_endflag[] __attribute__((used)) = "after the game: flag at +0x100";
static const char what_endscrim[] __attribute__((used)) = "after the game: score state";
__attribute__((naked)) void endrun_hook(void) {
    __asm__(SAVE "mov x1, x0\n adrp x0, what_endrun\n add x0, x0, :lo12:what_endrun\n bl log_hud\n" RESTORE
            "stp x28, x27, [sp, #-0x60]!\n b endrun_resume\n");
}
__attribute__((naked)) void endbool_hook(void) {
    __asm__(SAVE "and x1, x0, #1\n adrp x0, what_endbool\n add x0, x0, :lo12:what_endbool\n bl log_hud\n"
            "ldr w1, [x20, #0x100]\n adrp x0, what_endflag\n add x0, x0, :lo12:what_endflag\n bl log_hud\n"
            "ldr x1, [x20, #0x160]\n adrp x0, what_endscrim\n add x0, x0, :lo12:what_endscrim\n bl log_hud\n"
            RESTORE "str x28, [sp, #0x30]\n b endbool_resume\n");
}

// Storing the final score for that sequence: both ways of doing it.
// The score as the game reports it, each frame, to the screen: ScrimState's whole
// numbers. A drill leaves the attempt limit (at +0x38) -1, "none", and the screen
// then shows no attempts; the released drills allow 20 (their LoopCriterias).
__attribute__((used)) static void fix_score(int *state) {
    extern __attribute__((visibility("hidden"))) volatile unsigned gl_stats[];
    if (!state) return;
    unsigned key = 1;
    for (int i = 6; i < 18; i++) key = key * 31 + (unsigned)state[i];
    if (gl_stats[1016] != key && gl_stats[1017] < 200) {
        gl_stats[1016] = key;
        gl_stats[1017]++;
        LOG("score from +0x18: %d %d %d %d %d %d %d %d %d %d %d %d", state[6], state[7], state[8], state[9],
            state[10], state[11], state[12], state[13], state[14], state[15], state[16], state[17]);
    }
    if (state[14] == -1) state[14] = 20;
}
__attribute__((naked)) void scoreset_hook(void) {
    __asm__(SAVE "ldr x0, [x1]\n bl fix_score\n" RESTORE "str x20, [sp, #-0x20]!\n b scoreset_resume\n");
}
// The drill display: what it is handed (successes, attempts, points needed, limit)
// and how far its update gets. It is handed the limit before fix_score sees it.
__attribute__((used)) static void log_attempts(int successes, int attempts, int needed, int limit) {
    extern __attribute__((visibility("hidden"))) volatile unsigned gl_stats[];
    volatile int *last = (volatile int *)&gl_stats[1000];
    int now[4] = {successes, attempts, needed, limit};
    for (int i = 0; i < 4; i++)
        if (now[i] != last[i]) {
            for (int j = 0; j < 4; j++) last[j] = now[j];
            LOG("hud: display takes successes %d attempts %d needed %d limit %d", successes, attempts, needed, limit);
            return;
        }
}
__attribute__((naked)) void attin_hook(void) {
    __asm__(SAVE "mov w0, w1\n mov w1, w2\n mov w2, w3\n mov w3, w4\n bl log_attempts\n" RESTORE
            "cmn w4, #1\n mov w16, #20\n csel w4, w16, w4, eq\n stp x23, x22, [sp, #-0x30]!\n b attin_resume\n");
}
static const char what_attcount[] __attribute__((used)) = "display: conditions";
__attribute__((naked)) void attcount_hook(void) {
    __asm__(SAVE "ldr w1, [x8, #0xc]\n adrp x0, what_attcount\n add x0, x0, :lo12:what_attcount\n bl log_hud\n" RESTORE
            "ldr w8, [x8, #0xc]\n b attcount_resume\n");
}
static const char what_attdone[] __attribute__((used)) = "display: attempts text set";
__attribute__((naked)) void attdone_hook(void) {
    __asm__(SAVE "mov x1, xzr\n adrp x0, what_attdone\n add x0, x0, :lo12:what_attdone\n bl log_hud\n" RESTORE
            "add x1, sp, #0x50\n b attdone_resume\n");
}
static const char what_attret[] __attribute__((used)) = "display: update left";
__attribute__((naked)) void attret_hook(void) {
    __asm__(SAVE "mov x1, xzr\n adrp x0, what_attret\n add x0, x0, :lo12:what_attret\n bl log_hud\n" RESTORE
            "ldp x19, x30, [sp, #0xc0]\n b attret_resume\n");
}
static const char what_scoreset2[] __attribute__((used)) = "score stored (by the setter)";
__attribute__((naked)) void scoreset2_hook(void) {
    __asm__(SAVE "ldr x1, [x1]\n adrp x0, what_scoreset2\n add x0, x0, :lo12:what_scoreset2\n bl log_hud\n" RESTORE
            "stp x21, x20, [sp, #-0x20]!\n b scoreset2_resume\n");
}

__attribute__((naked)) void mode_hook(void) {
    __asm__(SAVE "mov x0, x1\n bl log_mode\n" RESTORE "ldr w8, [x0, #0x10]\n b mode_resume\n");
}
__attribute__((naked)) void state_hook(void) {
    __asm__(SAVE "ldr x0, [sp, #216]\n bl log_state\n" RESTORE "ldr x0, [sp, #0x28]\n b state_resume\n");
}
__attribute__((naked)) void start_hook(void) {
    __asm__(SAVE "bl log_start\n" RESTORE "mov w20, w0\n b start_resume\n");
}
__attribute__((naked)) void drill_hook(void) {
    __asm__(SAVE "mov x0, x1\n bl log_drill\n" RESTORE "sub sp, sp, #0x160\n b drill_resume\n");
}

// What is drawn, and to where, and the picture brought to the screen: the 3D
// scene stays in off-screen buffers (its copy to the screen is a screen effect the
// engine cannot run), so after the screen is cleared the buffer that took the most
// vertices in the last frame is copied onto it; the interface then draws on top.
// State lives in zeroed space build_apk.py adds after the library's data.
extern __attribute__((visibility("hidden"))) volatile unsigned gl_stats[];
#define BUFFERS 128
struct buffer { unsigned vertices, draws, width, height; };
struct state {
    unsigned frames, bound, scene, screen_width, screen_height, copied;
    unsigned long blit;
    struct buffer buffers[BUFFERS];
};
#define STATE ((volatile struct state *)gl_stats)
void glBindFramebuffer(unsigned target, unsigned buffer);
void glDrawElements(unsigned mode, int count, unsigned type, const void *indices);
void glDrawArrays(unsigned mode, int first, int count);
void glClear(unsigned mask);
void glViewport(int x, int y, int width, int height);
void *eglGetProcAddress(const char *name);
unsigned eglSwapBuffers(void *display, void *surface);
typedef void (*blit_function)(int, int, int, int, int, int, int, int, unsigned, unsigned);

static void drawn(int count) {
    unsigned buffer = STATE->bound;
    if (buffer < BUFFERS) {
        STATE->buffers[buffer].draws++;
        STATE->buffers[buffer].vertices += count;
    }
}

void watch_glBindFramebuffer(unsigned target, unsigned buffer) {
    if (target != 0x8CA8) STATE->bound = buffer;            // not the read target
    glBindFramebuffer(target, buffer);
}

void watch_glViewport(int x, int y, int width, int height) {
    unsigned buffer = STATE->bound;
    if (buffer == 0) {
        STATE->screen_width = width;
        STATE->screen_height = height;
    } else if (buffer < BUFFERS) {
        STATE->buffers[buffer].width = width;
        STATE->buffers[buffer].height = height;
    }
    glViewport(x, y, width, height);
}

// Separately placed meshes (the goals' parts, a drill's mannequins) are handed
// another camera than the rest of the scene, and so land off the screen: give them
// the scene's, as the stadium's meshes have it, applied to their own place in the
// world. A fix that lives here for now, so only --crash-log builds draw them.
#define CAMERA ((volatile float *)&gl_stats[976])       // 16 floats: its four columns
#define CAMERA_FRAME gl_stats[992]
#define CAMERA_BUFFER gl_stats[993]
// A changed setting stays with the shader program, which draws other meshes too and
// is not given it again: the mesh's own is returned in kept, to be put back.
struct kept { int columns[4]; float values[4][4]; };

// Which separately placed meshes get another camera than the scene's (as a goal's
// parts do), reported once for each size: the camera times the mesh's World against
// the WorldViewProjection it is drawn with. Seen sizes are kept in gl_stats.
static void check_camera(int count) {
    extern __attribute__((visibility("hidden"))) volatile unsigned gl_stats[];
    if (!STATE->bound || CAMERA_FRAME != STATE->frames + 1) return;
    void (*integers)(unsigned, int *) = (void (*)(unsigned, int *))eglGetProcAddress("glGetIntegerv");
    int (*location)(unsigned, const char *) = (int (*)(unsigned, const char *))eglGetProcAddress("glGetUniformLocation");
    void (*values)(unsigned, int, float *) = (void (*)(unsigned, int, float *))eglGetProcAddress("glGetUniformfv");
    int program = 0;
    integers(0x8B8D, &program);
    char name[] = "WorldViewProjection[0]", world[] = "World[0]";
    if (location(program, name) < 0 || location(program, world) < 0) return;
    float far = 0, size = 0, scale[4], place[4][4];
    for (int i = 0; i < 4; i++) {
        float given[4];
        world[6] = '0' + i, name[20] = '0' + i;
        values(program, location(program, world), place[i]);
        values(program, location(program, name), given);
        for (int k = 0; k < 4; k++) {
            float expected = CAMERA[k] * place[i][0] + CAMERA[4 + k] * place[i][1] + CAMERA[8 + k] * place[i][2] +
                             CAMERA[12 + k] * place[i][3];
            float off = expected - given[k], magnitude = expected < 0 ? -expected : expected;
            if (off < 0) off = -off;
            if (off > far) far = off;
            if (magnitude > size) size = magnitude;
        }
    }
    for (int k = 0; k < 4; k++) scale[k] = place[0][k];
    // Where each ball model (1830 indices) is drawn, every couple of seconds.
    if (count == 1830 && STATE->frames % 120 == 0 && gl_stats[1005] < 120) {
        gl_stats[1005]++;
        LOG("ball: frame %u at %d %d %d, buffer %u, camera %s", STATE->frames, (int)place[3][0], (int)place[3][1],
            (int)place[3][2], STATE->bound, far > size * 0.01f ? "differs" : "ok");
    }
    unsigned key = (unsigned)count * 2 + (far > size * 0.01f);
    for (int i = 600; i < 890; i++) {
        if (gl_stats[i] == key) return;
        if (gl_stats[i]) continue;
        gl_stats[i] = key;
        LOG("camera %s: %d indices, world scale %d/1000, at %d %d %d, buffer %u", key & 1 ? "differs" : "ok", count,
            (int)(scale[0] * 1000), (int)place[3][0], (int)place[3][1], (int)place[3][2], STATE->bound);
        return;
    }
}

static int scene_camera(int count, struct kept *kept) {
    extern __attribute__((visibility("hidden"))) volatile unsigned gl_stats[];
    if (!STATE->bound) return 0;
    void (*integers)(unsigned, int *) = (void (*)(unsigned, int *))eglGetProcAddress("glGetIntegerv");
    int (*location)(unsigned, const char *) = (int (*)(unsigned, const char *))eglGetProcAddress("glGetUniformLocation");
    void (*values)(unsigned, int, float *) = (void (*)(unsigned, int, float *))eglGetProcAddress("glGetUniformfv");
    void (*uniform)(int, int, const float *) = (void (*)(int, int, const float *))eglGetProcAddress("glUniform4fv");
    int program = 0;
    integers(0x8B8D, &program);
    char name[] = "WorldViewProjection[0]", world[] = "World[0]";
    if (location(program, name) < 0) return 0;
    if (location(program, world) < 0) {         // a mesh already in world coordinates
        if (count < 4000 || CAMERA_FRAME == STATE->frames + 1) return 0;
        for (int i = 0; i < 4; i++) {
            float column[4];
            name[20] = '0' + i;
            values(program, location(program, name), column);
            for (int k = 0; k < 4; k++) CAMERA[4 * i + k] = column[k];
        }
        CAMERA_FRAME = STATE->frames + 1;
        CAMERA_BUFFER = STATE->bound;
        return 0;
    }
    // Only where the scene is drawn, and only what stands on or by the pitch (in
    // centimetres): other passes have cameras of their own.
    if (CAMERA_FRAME != STATE->frames + 1 || CAMERA_BUFFER != STATE->bound) return 0;
    float column[4][4], far = 0, size = 0;
    for (int i = 0; i < 4; i++) {
        float place[4];
        world[6] = '0' + i, name[20] = '0' + i;
        values(program, location(program, world), place);
        if (i == 3 && (place[0] < -6500 || place[0] > 6500 || place[2] < -4500 || place[2] > 4500 ||
                       place[1] < -100 || place[1] > 500))
            return 0;
        kept->columns[i] = location(program, name);
        values(program, kept->columns[i], kept->values[i]);
        for (int k = 0; k < 4; k++) {
            column[i][k] = CAMERA[k] * place[0] + CAMERA[4 + k] * place[1] + CAMERA[8 + k] * place[2] +
                           CAMERA[12 + k] * place[3];
            float off = column[i][k] - kept->values[i][k], magnitude = column[i][k] < 0 ? -column[i][k] : column[i][k];
            if (off < 0) off = -off;
            if (off > far) far = off;
            if (magnitude > size) size = magnitude;
        }
    }
    if (far <= size * 0.01f) return 0;          // it has the scene's camera already
    for (int i = 0; i < 4; i++) uniform(kept->columns[i], 1, column[i]);
    return 1;
}

// Every draw of one frame in a while (frames 600, 1800, ...), to see what a scene is made of.
// The engine code that makes each kind of draw: the first time an index count is
// drawn into a scene buffer, the chain of return addresses (library + offset).
static void callers(int count) {
    if (!STATE->bound || count < 300 || STATE->frames < 300) return;
    const uint64_t *word = (const uint64_t *)__builtin_frame_address(0);
    uint64_t chain[3] = {0, 0, 0};
    for (int w = 0, found = 0; w < 1024 && found < 3; w++) {
        uint64_t address = word[w];
        if ((address & 3) || !in_engine(address - 4)) continue;
        uint32_t before = *(const uint32_t *)(address - 4);
        if ((before & 0xFC000000) != 0x94000000 && (before & 0xFFFFFC1F) != 0xD63F0000) continue;
        chain[found++] = address;
    }
    unsigned key = (unsigned)(chain[1] ^ chain[2] * 31) | 1;       // the callers, not the first return
    for (int i = 560; i < 600; i++) {
        if (gl_stats[i] == key) return;
        if (gl_stats[i]) continue;
        gl_stats[i] = key;
        LOG("draw %d indices (buffer %u) comes from:", count, STATE->bound);
        for (int k = 0; k < 3; k++) if (chain[k]) describe("draw caller", chain[k]);
        return;
    }
}

static void list_draw(int count) {
    callers(count);
    if (STATE->frames % 1200 != 600 || !STATE->bound) return;
    void (*integers)(unsigned, int *) = (void (*)(unsigned, int *))eglGetProcAddress("glGetIntegerv");
    int program = 0, texture = 0;
    integers(0x8B8D, &program);
    integers(0x8069, &texture);
    LOG("draw: buffer %u program %d texture %d indices %d", STATE->bound, program, texture, count);
}

// A draw the driver refuses (an unset sampler of another type on the same unit, a
// missing buffer ...) shows nothing, and the engine never looks: say which, once.
static void draw_failed(unsigned code, int count) {
    int program = 0;
    void (*integers)(unsigned, int *) = (void (*)(unsigned, int *))eglGetProcAddress("glGetIntegerv");
    integers(0x8B8D, &program);
    unsigned key = (unsigned)program * 65536 + (unsigned)count % 65536;
    for (int i = 520; i < 560; i++) {
        if (gl_stats[i] == key) return;
        if (gl_stats[i]) continue;
        gl_stats[i] = key;
        LOG("draw refused: error %#x program %d, %d indices, buffer %u", code, program, count, STATE->bound);
        return;
    }
}

void watch_glDrawElements(unsigned mode, int count, unsigned type, const void *indices) {
    struct kept kept;
#ifdef FM19_DRAW_LOG        // asks the driver about every draw: the game crawls
    list_draw(count);
    check_camera(count);        // reports only, with several driver queries a draw
#endif
    int changed = scene_camera(count, &kept);
    drawn(count);
#ifdef FM19_DRAW_LOG
    unsigned (*error)(void) = (unsigned (*)(void))eglGetProcAddress("glGetError");
    while (error()) {}
#endif
    glDrawElements(mode, count, type, indices);
#ifdef FM19_DRAW_LOG
    unsigned failure = error();
    if (failure) draw_failed(failure, count);
#endif
    if (!changed) return;
    void (*uniform)(int, int, const float *) = (void (*)(int, int, const float *))eglGetProcAddress("glUniform4fv");
    for (int i = 0; i < 4; i++) uniform(kept.columns[i], 1, kept.values[i]);
}

// Shaders that fail to compile or programs that fail to link leave their meshes
// undrawn without a word: say so, with the driver's message.
void glCompileShader(unsigned shader);
void glLinkProgram(unsigned program);
void watch_glCompileShader(unsigned shader) {
    glCompileShader(shader);
    void (*get)(unsigned, unsigned, int *) = (void (*)(unsigned, unsigned, int *))eglGetProcAddress("glGetShaderiv");
    void (*text)(unsigned, int, int *, char *) = (void (*)(unsigned, int, int *, char *))eglGetProcAddress("glGetShaderInfoLog");
    int ok = 1;
    get(shader, 0x8B81, &ok);
    if (ok) return;
    char log[700];
    int length = 0;
    text(shader, 690, &length, log);
    log[length > 0 ? length : 0] = 0;
    LOG("shader %u does not compile: %.690s", shader, log);
}

void watch_glLinkProgram(unsigned program) {
    glLinkProgram(program);
    void (*get)(unsigned, unsigned, int *) = (void (*)(unsigned, unsigned, int *))eglGetProcAddress("glGetProgramiv");
    void (*text)(unsigned, int, int *, char *) = (void (*)(unsigned, int, int *, char *))eglGetProcAddress("glGetProgramInfoLog");
    int ok = 1;
    get(program, 0x8B82, &ok);
    if (ok) return;
    char log[700];
    int length = 0;
    text(program, 690, &length, log);
    log[length > 0 ? length : 0] = 0;
    LOG("program %u does not link: %.690s", program, log);
}

void watch_glDrawArrays(unsigned mode, int first, int count) {
    drawn(count);
    glDrawArrays(mode, first, count);
}

void watch_glClear(unsigned mask) {
    glClear(mask);
    unsigned scene = STATE->scene;
    if (STATE->bound || !scene || !(mask & 0x4000)) return;
    if (!STATE->blit) STATE->blit = (unsigned long)eglGetProcAddress("glBlitFramebuffer");
    if (!STATE->blit) return;
    glBindFramebuffer(0x8CA8, scene);                       // read from the scene
    ((blit_function)STATE->blit)(0, 0, STATE->buffers[scene].width, STATE->buffers[scene].height,
                                 0, 0, STATE->screen_width, STATE->screen_height, 0x4000, 0x2601);
    glBindFramebuffer(0x8CA8, 0);
    STATE->copied++;
}

unsigned watch_eglSwapBuffers(void *display, void *surface) {
    // The scene: the most vertices among buffers at least half the screen wide.
    unsigned best = 0, most = 20000;
    for (unsigned i = 1; i < BUFFERS; i++)
        if (STATE->buffers[i].vertices > most && STATE->buffers[i].width * 2 >= STATE->screen_width
                && STATE->buffers[i].width > STATE->buffers[i].height) {
            best = i;
            most = STATE->buffers[i].vertices;
        }
    STATE->scene = best;
    if (++STATE->frames % 120 == 0) {
        LOG("gl frame %u: screen %ux%u %u draws, scene buffer %u, %u copies", STATE->frames,
            STATE->screen_width, STATE->screen_height, STATE->buffers[0].draws, best, STATE->copied);
        for (unsigned i = 1; i < BUFFERS; i++)
            if (STATE->buffers[i].vertices > 3000)
                LOG("gl buffer %u: %ux%u %u draws %u vertices", i, STATE->buffers[i].width,
                    STATE->buffers[i].height, STATE->buffers[i].draws, STATE->buffers[i].vertices);
        STATE->copied = 0;
    }
    for (unsigned i = 0; i < BUFFERS; i++) STATE->buffers[i].vertices = STATE->buffers[i].draws = 0;
    return eglSwapBuffers(display, surface);
}

// The parts of a player's meshes the draw list leaves out (no geometry or no
// material): which mesh, and what the part holds. x22 the part, x28 the mesh.
extern __attribute__((visibility("hidden"))) const char part_next[];
__attribute__((used)) static void log_part(const unsigned long *part, unsigned long mesh) {
    if (gl_stats[899] >= 150) return;
    gl_stats[899]++;
    LOG("part left out: mesh %lu part %p: %lx %lx %lx %lx %lx", mesh, part, part[0], part[1], part[2], part[3], part[4]);
}
__attribute__((naked)) void part_skipped_hook(void) {
    __asm__(SAVE "mov x0, x22\n mov x1, x28\n bl log_part\n" RESTORE "b part_next\n");
}

// Each mesh of each player, once in a while: what decides whether it is drawn.
__attribute__((used)) static void log_mesh(const unsigned char *data, int parts, const unsigned char *list, unsigned long mesh) {
    unsigned calls = gl_stats[897]++;
    if (calls >= 60 && calls % 997) return;
    LOG("mesh calls %u frame %u, %lu: +0x18 %d +0x1b %d, %d parts, list %p flag %d", calls, STATE->frames, mesh, data[0x18], data[0x1b], parts, list,
        list ? list[0x10] : -1);
}
extern __attribute__((visibility("hidden"))) const char mesh_resume[];
__attribute__((naked)) void mesh_hook(void) {
    __asm__(SAVE "mov x0, x8\n mov w1, w23\n mov x2, x22\n mov x3, x28\n bl log_mesh\n" RESTORE
            "ldrb w9, [x8, #0x1b]\n b mesh_resume\n");
}

// The name of each mesh of a player's chosen level of detail, as it is sorted into
// a material (eye, shorts, jersey, face, or none): x22 the player, x25 the mesh, x24 how many.
__attribute__((used)) static void log_name(const char *name, unsigned long player, unsigned long mesh, unsigned long count,
                                           const unsigned char *table) {
    if (gl_stats[896]++ >= 300) return;
    const unsigned char *entry = table + mesh * 0x28;
    unsigned info = entry[0x12] | entry[0x13] << 8;
    LOG("player %lu mesh %lu of %lu: %.40s category %u parts %d", player, mesh, count, name, info >> 8 & 15, (signed char)info);
}
extern __attribute__((visibility("hidden"))) const char name_resume[];
__attribute__((naked)) void name_hook(void) {
    __asm__(SAVE "mov x1, x22\n mov x2, x25\n mov x3, x24\n mov x4, x29\n bl log_name\n" RESTORE
            "add x1, x1, #0x323\n b name_resume\n");
}

// A part going into a draw bucket: its shader, and what its geometry is (x0 the
// geometry: +0x44 the index count, +0x1a the primitive; x25 the slot holding the material).
__attribute__((used)) static void log_geometry(const unsigned char *geometry, const unsigned long *slot) {
    unsigned calls = gl_stats[894]++;
    if (calls >= 120 && calls % 4001) return;
    const char *shader = "(none)";
    if (slot[0]) {
        const char *(*name)(const void *) = *(const char *(**)(const void *))(*(const char *const *)slot[0] + 0xd0);
        shader = name((const void *)slot[0]);
    }
    LOG("part %u frame %u: %.24s indices %d primitive %d", calls, STATE->frames, shader,
        geometry ? *(const int *)(geometry + 0x44) : -1, geometry ? geometry[0x1a] : -1);
}
extern __attribute__((visibility("hidden"))) const char geometry_resume[];
__attribute__((naked)) void geometry_hook(void) {
    __asm__(SAVE "mov x1, x25\n bl log_geometry\n" RESTORE "str x0, [x24, #0x10]\n b geometry_resume\n");
}
