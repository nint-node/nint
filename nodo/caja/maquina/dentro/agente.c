/* Primer programa del ordenador en miniatura (PID 1). Espera peticiones en el buzón, las cumple y toca el timbre.
 * Petición: u32 tipo, usuario, segundos, modo, largo; los datos van en +64. Respuesta: u32 código, largo, marcas; datos en +64.
 * Tipo 1: ejecutar la orden con /bin/sh. Tipo 2: dejar un fichero ("ruta\0contenido"). Las órdenes corren sin privilegios:
 * no pueden abrir /dev/mem, así que el buzón y el timbre solo los toca este programa. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/reboot.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define BUZON_N 0x40000
#define DATOS_N (BUZON_N - 64)
#define SALIDA_N 65536
#define CORTADA 1 /* salida más larga que el tope */
#define TARDE 2   /* se acabó su tiempo */

static volatile uint32_t *timbre;
static unsigned char *buzon;
static unsigned char datos[DATOS_N + 1], salida[SALIDA_N];

static void limite(int que, rlim_t n) {
    struct rlimit r = {n, n};
    if (setrlimit(que, &r)) _exit(126);
}

static long ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

static int ejecutar(uint32_t usuario, uint32_t segundos, uint32_t *n, uint32_t *marcas) {
    int p[2], estado = 0, fin = 0;
    while (waitpid(-1, 0, WNOHANG) > 0) {} /* los que acabaron mientras tanto, que ps no los enseñe */
    if (pipe2(p, O_CLOEXEC)) return 126;
    fchown(p[1], usuario, usuario); /* para que pueda abrir /dev/stdout */
    pid_t h = fork();
    if (h < 0) { close(p[0]); close(p[1]); return 126; }
    if (h == 0) {
        setsid();
        int nada = open("/dev/null", O_RDONLY);
        dup2(nada, 0); dup2(p[1], 1); dup2(p[1], 2);
        close(nada);
        limite(RLIMIT_CORE, 0);
        if (usuario) {
            limite(RLIMIT_NPROC, 48);
            limite(RLIMIT_AS, 32 << 20);
            limite(RLIMIT_NOFILE, 128);
        }
        int f = open("/proc/self/oom_score_adj", O_WRONLY);
        if (f >= 0) { write(f, "500", 3); close(f); }
        if (setgroups(0, 0) || setgid(usuario) || setuid(usuario) || chdir("/srv")) _exit(126);
        prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0);
        umask(022);
        char *arg[] = {"sh", "-c", (char *)datos, 0};
        char *env[] = {"PATH=/bin", "HOME=/srv", "SHELL=/bin/sh", 0};
        execve("/bin/sh", arg, env);
        _exit(127);
    }
    close(p[1]);
    fcntl(p[0], F_SETFL, O_NONBLOCK);
    long hasta = ms() + 1000L * segundos;
    for (;;) {
        struct pollfd pf = {p[0], POLLIN, 0};
        poll(&pf, 1, 10);
        for (int vueltas = 0; vueltas < 64; vueltas++) { /* con tope: quien escribe sin parar no impide mirar la hora */
            char b[4096];
            ssize_t k = read(p[0], b, sizeof b);
            if (k == 0) { close(p[0]); p[0] = -1; } /* todos cerraron la salida: a esperar sin gastar */
            if (k <= 0) break;
            size_t cabe = SALIDA_N - *n;
            if ((size_t)k > cabe) { *marcas |= CORTADA; k = cabe; }
            memcpy(salida + *n, b, k);
            *n += k;
        }
        if (fin) break;
        for (pid_t q; (q = waitpid(-1, &estado, WNOHANG)) > 0;) /* también recoge huérfanos de antes */
            if (q == h) { fin = 1; break; }
        if (!fin && ms() >= hasta) {
            *marcas |= TARDE;
            kill(-h, SIGKILL);
            waitpid(h, &estado, 0);
            fin = 1;
        }
    }
    if (p[0] >= 0) close(p[0]);
    if (*marcas & TARDE) return 124;
    return WIFEXITED(estado) ? WEXITSTATUS(estado) : 128 + WTERMSIG(estado);
}

static int dejar(uint32_t usuario, uint32_t modo, uint32_t largo) {
    size_t r = strnlen((char *)datos, largo);
    if (r == largo || datos[0] != '/') return 1;
    unlink((char *)datos);
    int f = open((char *)datos, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (f < 0) return 1;
    unsigned char *c = datos + r + 1;
    size_t falta = largo - r - 1;
    int mal = 0;
    while (falta && !mal) {
        ssize_t k = write(f, c, falta);
        if (k <= 0) mal = 1; else { c += k; falta -= k; }
    }
    if (fchown(f, usuario, usuario) || fchmod(f, modo & 07777)) mal = 1;
    close(f);
    return mal;
}

int main(void) {
    mkdir("/proc", 0555); mkdir("/dev", 0755); mkdir("/srv", 0755); mkdir("/tmp", 01777);
    mount("proc", "/proc", "proc", MS_NOSUID | MS_NODEV | MS_NOEXEC, 0);
    mount("tmpfs", "/srv", "tmpfs", MS_NOSUID | MS_NODEV, "size=8m,nr_inodes=4096,mode=1777");
    mount("tmpfs", "/tmp", "tmpfs", MS_NOSUID | MS_NODEV, "size=1m,nr_inodes=1024,mode=1777");
    umask(0);
    mknod("/dev/null", S_IFCHR | 0666, makedev(1, 3));
    mknod("/dev/zero", S_IFCHR | 0666, makedev(1, 5));
    mknod("/dev/urandom", S_IFCHR | 0444, makedev(1, 9));
    mknod("/dev/mem", S_IFCHR | 0600, makedev(1, 1));
    umask(022);
    while (open("/dev/null", O_RDWR) < 2) {} /* sin consola: que 0, 1 y 2 existan */
    symlink("/proc/self/fd", "/dev/fd"); symlink("/proc/self/fd/0", "/dev/stdin");
    symlink("/proc/self/fd/1", "/dev/stdout"); symlink("/proc/self/fd/2", "/dev/stderr");
    chmod("/", 0755);
    sethostname("server", 6);
    int m = open("/dev/mem", O_RDWR | O_SYNC | O_CLOEXEC);
    timbre = mmap(0, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, m, 0x10000000);
    buzon = mmap(0, BUZON_N, PROT_READ | PROT_WRITE, MAP_SHARED, m, 0x10010000);
    if (m < 0 || timbre == MAP_FAILED || buzon == MAP_FAILED) reboot(RB_AUTOBOOT);
    madvise((void *)timbre, 4096, MADV_DONTFORK);
    madvise(buzon, BUZON_N, MADV_DONTFORK);
    close(m);
    unlink("/dev/mem");
    int f = open("/proc/self/oom_score_adj", O_WRONLY | O_CLOEXEC);
    if (f >= 0) { write(f, "-1000", 5); close(f); }
    struct timespec hoy = {1767225600, 0}; /* 1 de enero de 2026, 00:00 UTC: siempre la misma fecha al empezar */
    clock_settime(CLOCK_REALTIME, &hoy);
    for (;;) {
        *timbre = 1; /* aquí se para el ordenador hasta la siguiente petición */
        uint32_t c[5];
        memcpy(c, buzon, sizeof c);
        uint32_t largo = c[4] < DATOS_N ? c[4] : DATOS_N, r[3] = {126, 0, 0};
        memcpy(datos, buzon + 64, largo);
        datos[largo] = 0;
        if (c[0] == 1) r[0] = ejecutar(c[1], c[2], &r[1], &r[2]);
        else if (c[0] == 2) r[0] = dejar(c[1], c[3], largo);
        memset(buzon, 0, 64);
        memcpy(buzon + 64, salida, r[1]);
        memcpy(buzon, r, sizeof r);
    }
}
