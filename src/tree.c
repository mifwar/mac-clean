/* Fast read-only facts about a folder tree: one getattrlistbulk call per batch of entries
 * returns names, sizes, times and clone counts, so no file has to be opened. */
#include <dirent.h>
#include <dispatch/dispatch.h>
#include <errno.h>
#include <fcntl.h>
#include <libproc.h>
#include <limits.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/attr.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/vnode.h>
#include <unistd.h>

/* A file whose blocks may also belong to something outside the tree. */
typedef struct {
    uint64_t dev, ino, clone;
    int64_t own, shared; /* bytes only this file has / bytes its clones have too */
    uint32_t links, clones;
    int32_t slot;
} Rec;

typedef struct {
    Rec *recs;
    size_t len, cap;
    int64_t files, alloc, plain, newest, errors, flags, cutoff;
    uint32_t dev;
    volatile int *stop; /* shared by all parts of one scan */
} Tree;

enum { HAS_GIT = 1, HAS_RELEASE = 2 };

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static Rec *all;
static size_t all_len;
static int64_t *plain_of;
static int32_t slots;

static int has_suffix(const char *s, const char *end) {
    size_t a = strlen(s), b = strlen(end);
    return a > b && strcasecmp(s + a - b, end) == 0;
}

/* Things people build on purpose and keep: installers, archives, R8 maps, keys. */
static int is_release(const char *n) {
    static const char *const ends[] = {".apk", ".aab", ".ipa", ".dmg", ".pkg", ".zip", ".xip", ".tgz",
        ".tar.gz", ".whl", ".vsix", ".crx", ".keystore", ".jks", ".p12", ".xcarchive"};
    for (size_t i = 0; i < sizeof(ends) / sizeof(ends[0]); i++) if (has_suffix(n, ends[i])) return 1;
    return strcmp(n, "mapping.txt") == 0 || strcmp(n, ".env") == 0 || strncmp(n, ".env.", 5) == 0;
}

/* Asked only for clones: the kernel has to read a file's whole block map to answer. */
static int64_t private_size(int dir, const char *name) {
    struct attrlist want;
    memset(&want, 0, sizeof(want));
    want.bitmapcount = ATTR_BIT_MAP_COUNT;
    want.forkattr = ATTR_CMNEXT_PRIVATESIZE;
    struct { uint32_t len; int64_t size; } __attribute__((packed)) got;
    if (getattrlistat(dir, name, &want, &got, sizeof(got), FSOPT_NOFOLLOW | FSOPT_ATTR_CMN_EXTENDED) != 0) return -1;
    return got.len == sizeof(got) ? got.size : -1;
}

static void walk(int fd, Tree *t, int depth, int swift);

/* Near the top, subfolders are scanned in parallel, each into its own Tree. */
enum { PARALLEL_DEPTH = 3 };

typedef struct { char *name; int swift; Tree tree; } Part;
typedef struct { Part *parts; int fd, depth; } Parts;

static void walk_sub(int fd, const char *name, Tree *t, int depth, int swift) {
    int sub = openat(fd, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (sub < 0) { t->errors++; return; }
    walk(sub, t, depth, swift);
    close(sub);
}

static void walk_part(void *context, size_t i) {
    Parts *all_parts = context;
    Part *p = &all_parts->parts[i];
    walk_sub(all_parts->fd, p->name, &p->tree, all_parts->depth + 1, p->swift);
}

static void merge(Tree *t, Tree *from) {
    if (from->len) {
        Rec *more = realloc(t->recs, (t->len + from->len) * sizeof(Rec));
        if (more) {
            memcpy(more + t->len, from->recs, from->len * sizeof(Rec));
            t->recs = more;
            t->len += from->len;
            t->cap = t->len;
        } else t->errors++;
    }
    free(from->recs);
    t->files += from->files;
    t->alloc += from->alloc;
    t->plain += from->plain;
    t->errors += from->errors;
    t->flags |= from->flags;
    if (from->newest > t->newest) t->newest = from->newest;
}

static void walk(int fd, Tree *t, int depth, int swift) {
    if (depth > 200) { t->errors++; return; }
    struct attrlist want;
    memset(&want, 0, sizeof(want));
    want.bitmapcount = ATTR_BIT_MAP_COUNT;
    want.commonattr = ATTR_CMN_RETURNED_ATTRS | ATTR_CMN_NAME | ATTR_CMN_ERROR | ATTR_CMN_DEVID |
        ATTR_CMN_OBJTYPE | ATTR_CMN_MODTIME | ATTR_CMN_FILEID;
    want.fileattr = ATTR_FILE_LINKCOUNT | ATTR_FILE_ALLOCSIZE;
    want.forkattr = ATTR_CMNEXT_CLONEID | ATTR_CMNEXT_CLONE_REFCNT;
    size_t size = 128 * 1024;
    char *buf = malloc(size);
    if (!buf) { t->errors++; return; }
    Part *parts = NULL;
    size_t part_len = 0;
    for (;;) {
        if (t->newest > t->cutoff) *t->stop = 1;
        if (*t->stop) break; /* in use, so the rest doesn't matter */
        int n = getattrlistbulk(fd, &want, buf, size, FSOPT_ATTR_CMN_EXTENDED);
        if (n < 0) t->errors++;
        if (n <= 0) break;
        char *entry = buf;
        for (int i = 0; i < n; i++) {
            uint32_t len;
            memcpy(&len, entry, 4);
            char *p = entry + 4;
            attribute_set_t got;
            const char *name = NULL;
            uint32_t error = 0, type = 0, links = 1, clones = 1;
            uint64_t ino = 0, clone = 0;
            int64_t alloc = 0;
            dev_t dev = 0;
            struct timespec mod = {0, 0};
#define TAKE(set, bit, var) if (got.set & (bit)) { memcpy(&(var), p, sizeof(var)); p += sizeof(var); }
            memcpy(&got, p, sizeof(got));
            p += sizeof(got);
            TAKE(commonattr, ATTR_CMN_ERROR, error)
            if (got.commonattr & ATTR_CMN_NAME) {
                attrreference_t ref;
                memcpy(&ref, p, sizeof(ref));
                name = p + ref.attr_dataoffset;
                p += sizeof(ref);
            }
            TAKE(commonattr, ATTR_CMN_DEVID, dev)
            TAKE(commonattr, ATTR_CMN_OBJTYPE, type)
            TAKE(commonattr, ATTR_CMN_MODTIME, mod)
            TAKE(commonattr, ATTR_CMN_FILEID, ino)
            TAKE(fileattr, ATTR_FILE_LINKCOUNT, links)
            TAKE(fileattr, ATTR_FILE_ALLOCSIZE, alloc)
            TAKE(forkattr, ATTR_CMNEXT_CLONEID, clone)
            TAKE(forkattr, ATTR_CMNEXT_CLONE_REFCNT, clones)
#undef TAKE
            entry += len;
            if (error || !name) { t->errors++; continue; }
            if (mod.tv_sec > t->newest) t->newest = mod.tv_sec;
            if (is_release(name)) t->flags |= HAS_RELEASE;
            /* SwiftPM keeps downloaded packages as git checkouts right inside .build/checkouts. */
            if (strcmp(name, ".git") == 0 && !(swift && depth == 2)) t->flags |= HAS_GIT;
            if (type == VDIR) {
                if ((uint32_t)dev != t->dev) { t->errors++; continue; }
                int sub_swift = swift && (depth > 0 || strcmp(name, "checkouts") == 0);
                if (depth >= PARALLEL_DEPTH) { walk_sub(fd, name, t, depth + 1, sub_swift); continue; }
                Part *more = realloc(parts, (part_len + 1) * sizeof(Part));
                char *copy = strdup(name);
                if (more) parts = more;
                if (!more || !copy) { free(copy); t->errors++; continue; }
                Part *p = &parts[part_len++];
                memset(p, 0, sizeof(*p));
                p->name = copy;
                p->swift = sub_swift;
                p->tree.dev = t->dev;
                p->tree.cutoff = t->cutoff;
                p->tree.stop = t->stop;
                continue;
            }
            t->files++;
            t->alloc += alloc;
            if (links <= 1 && clones <= 1) { t->plain += alloc; continue; }
            if (t->len == t->cap) {
                size_t cap = t->cap ? t->cap * 2 : 256;
                Rec *more = realloc(t->recs, cap * sizeof(Rec));
                if (!more) { t->errors++; continue; }
                t->recs = more;
                t->cap = cap;
            }
            int64_t own = clones > 1 ? private_size(fd, name) : alloc;
            if (own < 0 || own > alloc) own = 0;
            t->recs[t->len++] = (Rec){(uint64_t)dev, ino, clone, own, alloc - own, links, clones, 0};
        }
    }
    free(buf);
    Parts work = {parts, fd, depth};
    if (part_len) dispatch_apply_f(part_len, DISPATCH_APPLY_AUTO, &work, walk_part);
    for (size_t i = 0; i < part_len; i++) {
        merge(t, &parts[i].tree);
        free(parts[i].name);
    }
    free(parts);
}

/* Parallel scans hold many folders open; shells often allow only 256. */
__attribute__((constructor)) static void allow_open_files(void) {
    struct rlimit r;
    if (getrlimit(RLIMIT_NOFILE, &r) != 0 || r.rlim_cur >= 4096) return;
    r.rlim_cur = r.rlim_max < 4096 ? r.rlim_max : 4096;
    setrlimit(RLIMIT_NOFILE, &r);
}

/* out: files, allocated bytes, newest change, errors, flags. Stops early, with incomplete facts,
 * once something changed after `cutoff` turns up. Returns a slot for mc_tree_freeable, or -1. */
int32_t mc_tree_scan(const char *path, int64_t *out, int64_t cutoff, int32_t swift) {
    Tree t;
    memset(&t, 0, sizeof(t));
    int fd = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return -1;
    struct stat st;
    if (fstat(fd, &st) != 0) { close(fd); return -1; }
    volatile int stop = 0;
    t.stop = &stop;
    t.cutoff = cutoff;
    t.dev = (uint32_t)st.st_dev;
    t.newest = st.st_mtimespec.tv_sec;
    walk(fd, &t, 0, swift);
    close(fd);

    int32_t slot = -1;
    pthread_mutex_lock(&lock);
    int64_t *plain = realloc(plain_of, (size_t)(slots + 1) * sizeof(int64_t));
    if (plain) plain_of = plain;
    Rec *more = t.len ? realloc(all, (all_len + t.len) * sizeof(Rec)) : all;
    if (more) all = more;
    if (plain && (more || !t.len)) {
        slot = slots++;
        plain_of[slot] = t.plain;
        for (size_t i = 0; i < t.len; i++) {
            t.recs[i].slot = slot;
            all[all_len++] = t.recs[i];
        }
    }
    pthread_mutex_unlock(&lock);
    free(t.recs);
    out[0] = t.files;
    out[1] = t.alloc;
    out[2] = t.newest;
    out[3] = t.errors;
    out[4] = t.flags;
    return slot;
}

static int by_file(const void *a, const void *b) {
    const Rec *x = a, *y = b;
    if (x->dev != y->dev) return x->dev < y->dev ? -1 : 1;
    return x->ino == y->ino ? 0 : x->ino < y->ino ? -1 : 1;
}

static int by_clone(const void *a, const void *b) {
    const Rec *x = a, *y = b;
    if (x->dev != y->dev) return x->dev < y->dev ? -1 : 1;
    return x->clone == y->clone ? 0 : x->clone < y->clone ? -1 : 1;
}

/* Bytes that come free when all the given scanned trees go. A hard-linked file counts only when
 * every link is in them, and blocks shared by clones only when every clone is. */
int64_t mc_tree_freeable(const int32_t *want, int32_t n) {
    pthread_mutex_lock(&lock);
    int64_t total = 0;
    size_t len = 0;
    char *in = calloc((size_t)slots + 1, 1);
    Rec *r = malloc((all_len + 1) * sizeof(Rec));
    if (in && r) {
        for (int32_t i = 0; i < n; i++) {
            if (want[i] < 0 || want[i] >= slots || in[want[i]]) continue;
            in[want[i]] = 1;
            total += plain_of[want[i]];
        }
        for (size_t i = 0; i < all_len; i++) if (in[all[i].slot]) r[len++] = all[i];
        qsort(r, len, sizeof(Rec), by_file);
        size_t whole = 0;
        for (size_t i = 0, j; i < len; i = j) {
            for (j = i; j < len && by_file(&r[i], &r[j]) == 0; j++) {}
            if (j - i < r[i].links) continue;
            total += r[i].own;
            if (r[i].clones > 1) r[whole++] = r[i];
        }
        qsort(r, whole, sizeof(Rec), by_clone);
        for (size_t i = 0, j; i < whole; i = j) {
            int64_t shared = r[i].shared;
            for (j = i; j < whole && by_clone(&r[i], &r[j]) == 0; j++) if (r[j].shared < shared) shared = r[j].shared;
            if (j - i >= r[i].clones) total += shared;
        }
    }
    free(in);
    free(r);
    pthread_mutex_unlock(&lock);
    return total;
}

/* Working folders and programs of all readable processes, one per line. Returns the length needed. */
int32_t mc_busy_paths(uint8_t *buf, int32_t cap) {
    int room = proc_listpids(PROC_ALL_PIDS, 0, NULL, 0) * 2;
    if (room <= 0) return -1;
    pid_t *pids = malloc((size_t)room);
    if (!pids) return -1;
    int count = proc_listpids(PROC_ALL_PIDS, 0, pids, room) / (int)sizeof(pid_t);
    int32_t used = 0;
    for (int i = 0; i < count; i++) {
        if (pids[i] <= 0) continue;
        struct proc_vnodepathinfo v;
        char exe[PROC_PIDPATHINFO_MAXSIZE];
        const char *found[2] = {NULL, NULL};
        if (proc_pidinfo(pids[i], PROC_PIDVNODEPATHINFO, 0, &v, sizeof(v)) == (int)sizeof(v)) found[0] = v.pvi_cdir.vip_path;
        if (proc_pidpath(pids[i], exe, sizeof(exe)) > 0) found[1] = exe;
        for (int k = 0; k < 2; k++) {
            if (!found[k] || !found[k][0]) continue;
            int32_t n = (int32_t)strlen(found[k]);
            if (used + n + 1 <= cap) {
                memcpy(buf + used, found[k], (size_t)n);
                buf[used + n] = '\n';
            }
            used += n + 1;
        }
    }
    free(pids);
    return used;
}
