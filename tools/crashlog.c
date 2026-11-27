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

void watch_glDrawElements(unsigned mode, int count, unsigned type, const void *indices) {
    drawn(count);
    glDrawElements(mode, count, type, indices);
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
