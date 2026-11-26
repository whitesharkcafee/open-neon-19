// Resource logger for the arm64 engine: entered by a branch that replaces the
// first instruction of ManifestManager's lookup (x0 = this, x1 = resource name,
// a C string). Logs the name, runs the displaced instruction and goes back.
// build_apk.py fills in the two branches (the zero words).
    stp     x29, x30, [sp, #-48]!
    stp     x0, x1, [sp, #16]
    str     x8, [sp, #32]
    mov     x3, x1
    mov     w0, #4                      // ANDROID_LOG_INFO
    adr     x1, tag
    adr     x2, fmt
    .word   0                           // bl __android_log_print
    ldr     x8, [sp, #32]
    ldp     x0, x1, [sp, #16]
    ldp     x29, x30, [sp], #48
    stp     x28, x27, [sp, #-0x60]!     // displaced
    .word   0                           // b lookup + 4
tag:    .asciz "FM19"
fmt:    .asciz "res %s"
