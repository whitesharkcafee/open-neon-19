// A minimal native crash tracer for a debuggable Android app (arm64).
//
//     crashtrace <process name>
//
// Waits for the process, attaches to all its threads and, for every fatal signal,
// prints the signal's origin, registers and call chain as library+offset. Signals
// are passed on unchanged (the Android runtime handles some SIGSEGVs itself), so
// the report that matters is the last one before the process dies. Freestanding:
// raw system calls only, so that no NDK is needed. Run it as the app's user
// (adb shell run-as <package>). tools/crashtrace.sh does all of this.
typedef unsigned long u64;
typedef long i64;

static i64 sys(i64 n, i64 a, i64 b, i64 c, i64 d) {
    register i64 x8 __asm__("x8") = n;
    register i64 x0 __asm__("x0") = a;
    register i64 x1 __asm__("x1") = b;
    register i64 x2 __asm__("x2") = c;
    register i64 x3 __asm__("x3") = d;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2), "r"(x3) : "memory");
    return x0;
}
#define openat(path, flags) sys(56, -100, (i64)(path), flags, 0)
#define close(fd) sys(57, fd, 0, 0, 0)
#define getdents(fd, buf, n) sys(61, fd, (i64)(buf), n, 0)
#define read(fd, buf, n) sys(63, fd, (i64)(buf), n, 0)
#define write(fd, buf, n) sys(64, fd, (i64)(buf), n, 0)
#define quit(code) sys(94, code, 0, 0, 0)
#define ptrace(request, tid, address, data) sys(117, request, tid, (i64)(address), (i64)(data))
#define wait_any(status) sys(260, -1, (i64)(status), 0x40000000 /* __WALL */, 0)

void *memset(void *p, int c, u64 n) { volatile char *d = p; while (n--) *d++ = c; return p; }
void *memcpy(void *p, const void *q, u64 n) { volatile char *d = p; const char *s = q; while (n--) *d++ = *s++; return p; }

static u64 length(const char *s) { u64 n = 0; while (s[n]) n++; return n; }
static int same(const char *a, const char *b) { while (*a && *a == *b) a++, b++; return *a == *b; }

static void text(const char *s) { write(1, s, length(s)); }
static void number(u64 v, int base) {
    char out[24];
    int i = sizeof out;
    do out[--i] = "0123456789abcdef"[v % base]; while (v /= base);
    write(1, out + i, sizeof out - i);
}
static void dec(i64 v) { if (v < 0) text("-"), v = -v; number(v, 10); }
static void hex(u64 v) { text("0x"); number(v, 16); }

static char *join(char *out, const char *a, int id, const char *b) {
    char digits[12];
    int n = 0;
    char *p = out;
    while (*a) *p++ = *a++;
    do digits[n++] = '0' + id % 10; while (id /= 10);
    while (n) *p++ = digits[--n];
    while (*b) *p++ = *b++;
    *p = 0;
    return out;
}

// Calls f for every numeric entry of a directory.
static void each_number(const char *path, void (*f)(int, void *), void *data) {
    i64 fd = openat(path, 0);
    if (fd < 0) return;
    char buf[4096];
    for (i64 n; (n = getdents(fd, buf, sizeof buf)) > 0;)
        for (i64 at = 0; at < n; at += *(unsigned short *)(buf + at + 16)) {
            const char *name = buf + at + 19;
            int id = 0;
            const char *c = name;
            while (*c >= '0' && *c <= '9') id = id * 10 + (*c++ - '0');
            if (!*c && c != name) f(id, data);
        }
    close(fd);
}

struct search { const char *name; int pid; };

static void match(int pid, void *data) {
    struct search *s = data;
    char path[64], line[256] = {0};
    i64 fd = openat(join(path, "/proc/", pid, "/cmdline"), 0);
    if (fd < 0) return;
    if (read(fd, line, sizeof line - 1) > 0 && same(line, s->name)) s->pid = pid;
    close(fd);
}

#define THREADS 1024
static int threads[THREADS], count, attached;

static int known(int tid) {
    for (int i = 0; i < count; i++)
        if (threads[i] == tid) return 1;
    return 0;
}

static void attach(int tid, void *data) {
    (void)data;
    if (known(tid) || count == THREADS) return;
    if (ptrace(0x4206 /* SEIZE */, tid, 0, 0x8 /* TRACECLONE */) == 0) {
        threads[count++] = tid;
        attached++;
    }
}

static char maps[8 << 20];

static void load_maps(int pid) {
    char path[64];
    i64 fd = openat(join(path, "/proc/", pid, "/maps"), 0), n, used = 0;
    if (fd >= 0) {
        while (used < (i64)sizeof maps - 1 && (n = read(fd, maps + used, sizeof maps - 1 - used)) > 0) used += n;
        close(fd);
    }
    maps[used] = 0;
}

static u64 parse_hex(const char **p) {
    u64 v = 0;
    for (;; (*p)++) {
        char c = **p;
        if (c >= '0' && c <= '9') v = v * 16 + c - '0';
        else if (c >= 'a' && c <= 'f') v = v * 16 + c - 'a' + 10;
        else return v;
    }
}

// "address  file+offset", from the mapping that holds the address.
static void describe(const char *what, u64 address) {
    text("  "); text(what); text(" "); hex(address);
    for (const char *line = maps; *line;) {
        const char *p = line;
        u64 start = parse_hex(&p); p++;
        u64 end = parse_hex(&p);
        const char *next = line;
        while (*next && *next != '\n') next++;
        if (address >= start && address < end) {
            p++;
            while (*p != ' ') p++;                      // permissions
            p++;
            u64 offset = parse_hex(&p);
            for (int field = 0; field < 2; field++) {   // device, inode
                while (*p == ' ') p++;
                while (*p != ' ' && p < next) p++;
            }
            while (*p == ' ') p++;
            const char *name = p;
            for (const char *c = p; c < next; c++)
                if (*c == '/') name = c + 1;
            text("  ");
            if (name < next) write(1, name, next - name); else text("[anonymous]");
            text("+"); hex(address - start + offset);
            break;
        }
        line = *next ? next + 1 : next;
    }
    text("\n");
}

static int peek(int tid, u64 address, u64 *value) { return ptrace(2 /* PEEKDATA */, tid, address, value) == 0; }

struct regs { u64 x[31], sp, pc, pstate; };

static void report(int pid, int tid, int signal) {
    struct { int signo, error, code, pad; u64 first; } info = {0};
    struct regs r = {0};
    struct { void *base; u64 size; } io = {&r, sizeof r};
    ptrace(0x4202 /* GETSIGINFO */, tid, 0, &info);
    ptrace(0x4204 /* GETREGSET */, tid, 1 /* NT_PRSTATUS */, &io);
    load_maps(pid);
    text("signal "); dec(signal); text(" thread "); dec(tid); text(" code "); dec(info.code);
    if (info.code <= 0) text(" sent by pid "), dec((int)info.first);
    else text(" fault address "), hex(info.first);
    char path[64], name[64] = {0};
    i64 fd = openat(join(path, "/proc/", tid, "/comm"), 0);
    if (fd >= 0) { i64 n = read(fd, name, sizeof name - 1); if (n > 0) name[n - 1] = 0; close(fd); }
    text(" name "); text(name); text("\n");
    describe("pc", r.pc);
    describe("lr", r.x[30]);
    for (u64 fp = r.x[29], i = 0; i < 30 && fp && !(fp & 7); i++) {
        u64 next, back;
        if (!peek(tid, fp, &next) || !peek(tid, fp + 8, &back)) break;
        describe("frame", back);
        if (next <= fp) break;
        fp = next;
    }
    u64 code;
    if (peek(tid, r.pc & ~7UL, &code)) { text("  instruction "); hex((r.pc & 4 ? code >> 32 : code) & 0xffffffff); text("\n"); }
    for (int i = 0; i < 31; i++) { text(i % 6 ? " x" : "  x"); dec(i); text("="); hex(r.x[i]); if (i % 6 == 5 || i == 30) text("\n"); }
    text("  sp="); hex(r.sp); text("\n");
}

__attribute__((used)) static void run(u64 *stack) {
    const char *name = ((const char **)(stack + 1))[1];
    if (stack[0] < 2) text("usage: crashtrace <process name>\n"), quit(2);
    struct search s = {name, 0};
    for (int tries = 0; !s.pid && tries < 4000; tries++) {
        each_number("/proc", match, &s);
        if (!s.pid) { u64 pause[2] = {0, 5000000}; sys(101, (i64)pause, 0, 0, 0); }
    }
    if (!s.pid) text("process not seen\n"), quit(1);
    char path[64];
    join(path, "/proc/", s.pid, "/task");
    do attached = 0, each_number(path, attach, 0); while (attached);
    text("attached to "); dec(s.pid); text(", "); dec(count); text(" threads\n");
    int faults = 0;
    for (;;) {
        int status = 0;
        i64 tid = wait_any(&status);
        if (tid < 0) break;
        if ((status & 0x7f) == 0) {                     // a thread exited
            if (tid == s.pid) { text("process exited, status "); dec(status >> 8 & 0xff); text("\n"); break; }
        } else if ((status & 0xff) != 0x7f) {           // killed by a signal
            if (tid == s.pid) { text("process killed by signal "); dec(status & 0x7f); text("\n"); break; }
        } else {
            int signal = status >> 8 & 0xff, event = status >> 16;
            if (event) signal = 0;                      // clone and group stops
            if (signal == 19) signal = 0;               // a new thread's first stop
            if ((signal == 4 || signal == 6 || signal == 7 || signal == 8 || signal == 11) && faults++ < 200)
                report(s.pid, tid, signal);
            ptrace(7 /* CONT */, tid, 0, (i64)signal);
        }
    }
    quit(0);
}

__asm__(".global _start\n_start:\n mov x0, sp\n b run\n");
