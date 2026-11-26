@ Startup tracer, placed over an unused NFC callback.
@ Replaces "blx r6" (step.start) in zinc.flow.Flow's step loop and logs
@   flow object, next step index, step vtable and, for Sync/AsyncCall and
@   Condition steps, the
@   closure: its vtable entries +0x80/+0x84, its target function (+8) and the
@   vtable of its bound object (+4). Code addresses are library-relative.
@   The last two are meaningful when the entry is a generic bound-method thunk.
@ In: r4 = flow, r7 = IStep delegate, r6 = step.start, r0/r1 = its arguments.
    .arm
cave:
    push    {r0-r6, lr}
    sub     sp, sp, #24
    adr     r5, cave
    ldr     r0, =CAVE
    sub     r5, r5, r0              @ load bias
    mov     r0, #0
    str     r0, [sp, #8]
    str     r0, [sp, #12]
    str     r0, [sp, #16]
    str     r0, [sp, #20]
    ldr     r6, [r7, #4]            @ the step behind the delegate
    ldr     r2, [r6]
    ldr     r0, =VT_ASYNC
    add     r0, r0, r5
    cmp     r2, r0
    ldrne   r0, =VT_SYNC
    addne   r0, r0, r5
    cmpne   r2, r0
    ldrne   r0, =VT_COND
    addne   r0, r0, r5
    cmpne   r2, r0
    bne     1f
    ldr     r6, [r6, #0xc]          @ closure
    cmp     r6, #0
    beq     1f
    ldr     r0, [r6]
    ldr     r1, [r0, #0x80]
    sub     r1, r1, r5
    str     r1, [sp, #8]
    ldr     r1, [r0, #0x84]
    sub     r1, r1, r5
    str     r1, [sp, #12]
    ldr     r1, [r6, #8]
    sub     r1, r1, r5
    str     r1, [sp, #16]
    ldr     r0, [r6, #4]
    cmp     r0, #0x10000
    blo     1f
    tst     r0, #3
    bne     1f
    ldr     r1, [r0]
    sub     r1, r1, r5
    str     r1, [sp, #20]
1:
    sub     r2, r2, r5
    str     r2, [sp, #4]
    ldr     r0, [r4, #0x10]
    str     r0, [sp]                @ step index
    mov     r3, r4                  @ flow
    adr     r1, tag
    adr     r2, fmt
    mov     r0, #4                  @ ANDROID_LOG_INFO
    ldr     ip, =LOG_PRINT
    add     ip, ip, r5
    blx     ip
    add     sp, sp, #24
    pop     {r0-r6, lr}
    bx      r6
tag:    .asciz "FM19"
fmt:    .asciz "flow %x step %d vt %x s %x a %x f %x o %x"
    .balign 4
    .ltorg

@ Resource logger: entered by a branch that replaces the first instruction of
@ ManifestManager's lookup (r1 = resource name, a C string). Logs the name, runs
@ the displaced "push" and returns to the function.
lookup:
    push    {r0-r3, ip, lr}
    mov     r3, r1
    adr     ip, lookup
    ldr     r0, =LOOKUP
    sub     ip, ip, r0              @ load bias
    ldr     r0, =LOG_PRINT
    add     ip, ip, r0
    adr     r1, lookup_tag
    adr     r2, lookup_fmt
    mov     r0, #4
    blx     ip
    pop     {r0-r3, ip, lr}
    push    {r4, r5, r6, r7, r8, sb, sl, fp, lr}
    .word   0                       @ patched: branch back
lookup_tag: .asciz "FM19"
lookup_fmt: .asciz "res %s"
    .balign 4
    .ltorg
