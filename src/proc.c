/* Running programs of this user: what they use, where they came from, and ending them. */
#include <copyfile.h>
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <libproc.h>
#include <pwd.h>
#include <signal.h>
#include <spawn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/proc_info.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static int facts(pid_t pid, struct proc_bsdinfo *b) {
    return proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, b, sizeof(*b)) == (int)sizeof(*b) && b->pbi_uid == getuid();
}

static int64_t start_of(const struct proc_bsdinfo *b) {
    return (int64_t)b->pbi_start_tvsec * 1000000 + (int64_t)b->pbi_start_tvusec;
}

/* Memory including what is compressed or swapped out, as Activity Monitor shows it. */
static int64_t footprint(pid_t pid) {
    struct rusage_info_v4 r;
    return proc_pid_rusage(pid, RUSAGE_INFO_V4, (rusage_info_t *)&r) == 0 ? (int64_t)r.ri_phys_footprint : 0;
}

static pid_t *all_pids(int *count) {
    int room = proc_listpids(PROC_ALL_PIDS, 0, NULL, 0) * 2;
    pid_t *pids = room > 0 ? malloc((size_t)room) : NULL;
    int got = pids ? proc_listpids(PROC_ALL_PIDS, 0, pids, room) : 0;
    if (got <= 0) { free(pids); return NULL; }
    *count = got / (int)sizeof(pid_t);
    return pids;
}

static void clean_text(char *s) {
    for (; *s; s++) if (iscntrl((unsigned char)*s)) *s = '?';
}

/* The arguments joined by spaces (ASCII only), and the HOME it was started with, else the user's. */
static void read_args(pid_t pid, char *args, size_t cap, char *home, size_t home_cap) {
    args[0] = 0;
    struct passwd *pw = getpwuid(getuid());
    snprintf(home, home_cap, "%s", pw ? pw->pw_dir : "");
    int mib[3] = {CTL_KERN, KERN_PROCARGS2, pid};
    size_t size = 0;
    if (sysctl(mib, 3, NULL, &size, NULL, 0) != 0 || size < sizeof(int)) return;
    char *buf = malloc(size + 1);
    if (!buf) return;
    if (sysctl(mib, 3, buf, &size, NULL, 0) != 0 || size < sizeof(int)) { free(buf); return; }
    buf[size] = 0;
    int argc;
    memcpy(&argc, buf, sizeof(argc));
    char *p = buf + sizeof(argc), *end = buf + size;
    p += strlen(p);
    while (p < end && !*p) p++;
    size_t used = 0;
    for (int i = 0; p < end; i++, p += strlen(p) + 1) {
        if (i < argc) {
            int n = snprintf(args + used, cap - used, i ? " %s" : "%s", p);
            used = n < 0 || used + (size_t)n >= cap ? cap - 1 : used + (size_t)n;
        } else if (strncmp(p, "HOME=", 5) == 0) {
            snprintf(home, home_cap, "%s", p + 5);
            break;
        }
    }
    free(buf);
}

/* One line per program: pid, parent, start, memory, start day, HOME, program, folder, arguments,
 * separated by tabs. Returns the length needed, or -1. */
int32_t mc_programs(uint8_t *buf, int32_t cap) {
    int count = 0;
    pid_t *pids = all_pids(&count);
    if (!pids) return -1;
    int32_t used = 0;
    for (int i = 0; i < count; i++) {
        struct proc_bsdinfo b;
        if (pids[i] <= 1 || !facts(pids[i], &b)) continue;
        char exe[PROC_PIDPATHINFO_MAXSIZE], args[2048], home[1024], day[32];
        if (proc_pidpath(pids[i], exe, sizeof(exe)) <= 0) continue;
        struct proc_vnodepathinfo v;
        if (proc_pidinfo(pids[i], PROC_PIDVNODEPATHINFO, 0, &v, sizeof(v)) != (int)sizeof(v)) v.pvi_cdir.vip_path[0] = 0;
        read_args(pids[i], args, sizeof(args), home, sizeof(home));
        time_t at = (time_t)b.pbi_start_tvsec;
        struct tm tm;
        strftime(day, sizeof(day), "%b %e", localtime_r(&at, &tm));
        clean_text(exe);
        clean_text(args);
        for (char *c = args; *c; c++) if (*c & 0x80) *c = '?';
        clean_text(home);
        clean_text(v.pvi_cdir.vip_path);
        int32_t left = cap > used ? cap - used : 0;
        int n = snprintf((char *)buf + (left ? used : 0), (size_t)left, "%d\t%u\t%lld\t%lld\t%s\t%s\t%s\t%s\t%s\n",
            pids[i], b.pbi_ppid, (long long)start_of(&b), (long long)footprint(pids[i]), day, home, exe, v.pvi_cdir.vip_path, args);
        if (n < 0) { free(pids); return -1; }
        used += n;
    }
    free(pids);
    return used;
}

/* 1 when the program used the processor noticeably during a fifth of a second. */
int32_t mc_is_working(int64_t pid) {
    struct proc_taskinfo a, b;
    if (proc_pidinfo((pid_t)pid, PROC_PIDTASKINFO, 0, &a, sizeof(a)) != (int)sizeof(a)) return 0;
    usleep(200000);
    if (proc_pidinfo((pid_t)pid, PROC_PIDTASKINFO, 0, &b, sizeof(b)) != (int)sizeof(b)) return 0;
    /* Counted in clock ticks of about 42 ns on Apple silicon, 1 ns on Intel. */
    static const uint64_t busy =
#ifdef __arm64__
        10000000 * 3 / 125;
#else
        10000000;
#endif
    return b.pti_total_user + b.pti_total_system - a.pti_total_user - a.pti_total_system > busy;
}

typedef struct { pid_t pid; int64_t start; } Target;

static int alive(Target t) {
    struct proc_bsdinfo b;
    return facts(t.pid, &b) && b.pbi_status != SZOMB && start_of(&b) == t.start;
}

/* Asks the program and everything it started to quit, and after 5 seconds forces it when `force`
 * is 1. With 2 it is forced right away, for one that was already asked.
 * Only while it is still the program that began at `start` and its parent is still gone.
 * Returns 0 gone, 1 it is another program now, -1 still running. */
int32_t mc_end_program(int64_t pid, int64_t start, int32_t force) {
    struct proc_bsdinfo b;
    Target root = {(pid_t)pid, start};
    if (pid <= 1 || !alive(root) || !facts(root.pid, &b) || b.pbi_ppid != 1) return 1;
    int count = 0;
    pid_t *pids = all_pids(&count);
    if (!pids) return -1;
    Target *t = calloc((size_t)count + 1, sizeof(Target));
    if (!t) { free(pids); return -1; }
    int n = 0;
    t[n++] = root;
    for (int at = 0; at < n; at++)
        for (int i = 0; i < count; i++) {
            if (pids[i] <= 1 || !facts(pids[i], &b) || (pid_t)b.pbi_ppid != t[at].pid) continue;
            if (pids[i] == getpid()) { free(t); free(pids); return 1; }
            int known = 0;
            for (int k = 0; k < n; k++) known |= t[k].pid == pids[i];
            if (!known && n <= count) t[n++] = (Target){pids[i], start_of(&b)};
        }
    int left = n;
    for (int round = force == 2; round < 2 && left; round++) {
        if (round && !force) break;
        for (int i = 0; i < n; i++) if (alive(t[i])) kill(t[i].pid, round ? SIGKILL : SIGTERM);
        for (int wait = 0; wait < 50; wait++) {
            left = 0;
            for (int i = 0; i < n; i++) left += alive(t[i]);
            if (!left) break;
            usleep(100000);
        }
    }
    free(t);
    free(pids);
    return left ? -1 : 0;
}

/* Files with unsaved changes in the Neovim or Vim `pid`, read from its swap file `path`.
 * Returns the length of the name put in `buf`, or 0. */
int32_t mc_unsaved_in(const char *path, int64_t pid, int64_t start, uint8_t *buf, int32_t cap) {
    /* Block 0: id, version, page size, mtime, inode, pid, user, host, then 900 bytes of file name
     * whose last byte is 0x55 while there are unsaved changes. */
    enum { PID = 24, NAME = 108, DIRTY = 1007 };
    unsigned char b[DIRTY + 1];
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    size_t n = fread(b, 1, sizeof(b), f);
    struct stat st;
    int ok = n == sizeof(b) && b[0] == 'b' && b[1] == '0' && b[DIRTY] == 0x55 && fstat(fileno(f), &st) == 0;
    fclose(f);
    if (!ok || (int64_t)st.st_mtimespec.tv_sec < start / 1000000) return 0;
    int64_t owner = b[PID] | b[PID + 1] << 8 | b[PID + 2] << 16 | (int64_t)b[PID + 3] << 24;
    if (owner != pid) return 0;
    b[DIRTY] = 0;
    b[DIRTY - 100] = 0;
    clean_text((char *)b + NAME);
    int32_t len = (int32_t)strlen((char *)b + NAME);
    if (!len) { memcpy(b + NAME, "a new file", 11); len = 10; }
    if (len > cap) len = cap;
    memcpy(buf, b + NAME, (size_t)len);
    return len;
}

static int make_folders(const char *dir) {
    char p[PATH_MAX];
    if (snprintf(p, sizeof(p), "%s", dir) >= (int)sizeof(p)) return -1;
    for (char *s = p + 1;; s++) {
        if (*s != '/' && *s) continue;
        char c = *s;
        *s = 0;
        if (mkdir(p, 0700) && errno != EEXIST) return -1;
        if (!c) return 0;
        *s = c;
    }
}

/* Copies the swap file into `dir` as N.swp, then has the same Neovim write its text to N.txt.
 * Returns 0 only when both are there and recovery reported no error. */
int32_t mc_keep_unsaved(int64_t pid, const char *swap, const char *dir, int32_t n) {
    char copy[32], text[32], write_cmd[96], exe[PROC_PIDPATHINFO_MAXSIZE], path[PATH_MAX];
    snprintf(copy, sizeof(copy), "%d.swp", n);
    snprintf(text, sizeof(text), "%d.txt", n);
    snprintf(write_cmd, sizeof(write_cmd), "try | noautocmd w ++enc=utf-8 %s | catch | cquit | endtry", text);
    if (make_folders(dir)) return -1;
    if (snprintf(path, sizeof(path), "%s/%s", dir, copy) >= (int)sizeof(path) || copyfile(swap, path, NULL, COPYFILE_DATA | COPYFILE_EXCL)) return -1;
    if (proc_pidpath((pid_t)pid, exe, sizeof(exe)) <= 0) return -1;

    /* No config, plugins or autocommands: they change the text or leave errors behind. */
    char *argv[] = {exe, "--headless", "-u", "NONE", "-n", "-i", "NONE", "-r", copy,
                    "-c", "if v:errmsg != '' | cquit | endif", "-c", write_cmd, "-c", "qa!", NULL};
    extern char **environ;
    posix_spawn_file_actions_t fa;
    posix_spawn_file_actions_init(&fa);
    /* The replacement without _np needs macOS 26. */
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
    posix_spawn_file_actions_addchdir_np(&fa, dir);
#pragma clang diagnostic pop
    for (int fd = 0; fd < 3; fd++) posix_spawn_file_actions_addopen(&fa, fd, "/dev/null", O_RDWR, 0);
    pid_t child;
    int failed = posix_spawn(&child, exe, &fa, NULL, argv, environ);
    posix_spawn_file_actions_destroy(&fa);
    if (failed) return -1;

    int status = 0, done = 0;
    for (int wait = 0; wait < 100 && !done; wait++) {
        pid_t got = waitpid(child, &status, WNOHANG);
        if (got < 0) return -1;
        done = got == child;
        if (!done) usleep(100000);
    }
    if (!done) { kill(child, SIGKILL); waitpid(child, &status, 0); return -1; }
    struct stat st;
    snprintf(path, sizeof(path), "%s/%s", dir, text);
    return WIFEXITED(status) && !WEXITSTATUS(status) && !stat(path, &st) ? 0 : -1;
}

int64_t mc_own_pid(void) { return getpid(); }
