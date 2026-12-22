/*
 * phys - measure real on-disk bytes for files/directories, APFS-clone aware.
 *
 * Usage:
 *   phys [-j] PATH...
 *
 * Output (one JSON object on stdout):
 *   {"physical": TOTAL, "items": [
 *      {"path": "...", "files": N, "logical": N, "allocated": N, "physical": N}, ...]}
 *
 *   logical   = sum of st_size
 *   allocated = sum of st_blocks * 512 (what `du` reports; clones counted each time)
 *   physical  = sum of unique physical extents. "physical" at the top level
 *               dedupes clones/hardlinks/sparse holes across ALL paths given;
 *               each item's "physical" dedupes within that path only.
 *
 * Unreadable files/dirs are skipped (counted in "errors").
 * Build: clang -O2 -o phys phys.c
 */
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

struct extent {
    dev_t dev;
    off_t off;
    off_t len;
    unsigned int item;
};

static struct extent *ext = NULL;
static size_t next = 0, cap = 0;
static unsigned int cur_item = 0;

static void add_extent(dev_t dev, off_t off, off_t len) {
    if (len <= 0 || off < 0) return;
    if (next == cap) {
        cap = cap ? cap * 2 : 65536;
        ext = realloc(ext, cap * sizeof(*ext));
        if (!ext) { perror("realloc"); exit(2); }
    }
    ext[next].dev = dev;
    ext[next].off = off;
    ext[next].len = len;
    ext[next].item = cur_item;
    next++;
}

static int cmp_ext(const void *a, const void *b) {
    const struct extent *x = a, *y = b;
    if (x->dev != y->dev) return x->dev < y->dev ? -1 : 1;
    if (x->off != y->off) return x->off < y->off ? -1 : 1;
    if (x->len != y->len) return x->len < y->len ? -1 : 1;
    return 0;
}

static off_t unique_bytes(void) {
    if (next == 0) return 0;
    qsort(ext, next, sizeof(*ext), cmp_ext);
    off_t total = 0;
    dev_t dev = ext[0].dev;
    off_t start = ext[0].off, end = ext[0].off + ext[0].len;
    for (size_t i = 1; i < next; i++) {
        if (ext[i].dev == dev && ext[i].off <= end) {
            off_t e = ext[i].off + ext[i].len;
            if (e > end) end = e;
        } else {
            total += end - start;
            dev = ext[i].dev;
            start = ext[i].off;
            end = ext[i].off + ext[i].len;
        }
    }
    total += end - start;
    return total;
}

/* ext must already be sorted by (dev, off) */
static void per_item_bytes(unsigned int n, off_t *out) {
    for (unsigned int i = 0; i < n; i++) out[i] = 0;
    if (next == 0) return;
    char *has = calloc(n, 1);
    dev_t *cdev = calloc(n, sizeof(dev_t));
    off_t *cstart = calloc(n, sizeof(off_t));
    off_t *cend = calloc(n, sizeof(off_t));
    if (!has || !cdev || !cstart || !cend) { perror("calloc"); exit(2); }
    for (size_t i = 0; i < next; i++) {
        unsigned int k = ext[i].item;
        if (k >= n) continue;
        dev_t d = ext[i].dev;
        off_t s = ext[i].off, e = ext[i].off + ext[i].len;
        if (has[k] && d == cdev[k] && s <= cend[k]) {
            if (e > cend[k]) cend[k] = e;
        } else {
            if (has[k]) out[k] += cend[k] - cstart[k];
            has[k] = 1;
            cdev[k] = d;
            cstart[k] = s;
            cend[k] = e;
        }
    }
    for (unsigned int i = 0; i < n; i++) {
        if (has[i]) out[i] += cend[i] - cstart[i];
    }
    free(has); free(cdev); free(cstart); free(cend);
}

struct stats {
    unsigned long long files;
    unsigned long long logical;
    unsigned long long allocated;
    unsigned long long errors;
};

static int measure_file(const char *path, const struct stat *st, struct stats *s) {
    s->files++;
    s->logical += (unsigned long long)st->st_size;
    s->allocated += (unsigned long long)st->st_blocks * 512ULL;
    if (st->st_size == 0 || st->st_blocks == 0) return 0;

    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) { s->errors++; return -1; }
    off_t off = 0;
    while (off < st->st_size) {
        struct log2phys l2p;
        memset(&l2p, 0, sizeof(l2p));
        l2p.l2p_contigbytes = st->st_size - off; /* bytes to query */
        l2p.l2p_devoffset = off;                 /* IN: logical offset in file */
        if (fcntl(fd, F_LOG2PHYS_EXT, &l2p) == -1) { s->errors++; break; }
        off_t contig = l2p.l2p_contigbytes;
        off_t phys = l2p.l2p_devoffset;
        if (contig <= 0) break;
        if (phys >= 0) add_extent(st->st_dev, phys, contig);
        off += contig;
    }
    close(fd);
    return 0;
}

static int walk(const char *path, struct stats *s) {
    struct stat st;
    if (lstat(path, &st) != 0) { s->errors++; return -1; }
    if (S_ISREG(st.st_mode)) {
        return measure_file(path, &st, s);
    }
    if (!S_ISDIR(st.st_mode)) return 0; /* skip symlinks, sockets, etc. */
    DIR *d = opendir(path);
    if (!d) { s->errors++; return -1; }
    struct dirent *de;
    int rc = 0;
    size_t plen = strlen(path);
    while ((de = readdir(d)) != NULL) {
        if (de->d_name[0] == '.' && (de->d_name[1] == '\0' ||
            (de->d_name[1] == '.' && de->d_name[2] == '\0'))) continue;
        size_t nlen = plen + 1 + strlen(de->d_name) + 1;
        char *child = malloc(nlen);
        if (!child) { rc = -1; break; }
        snprintf(child, nlen, "%s/%s", path, de->d_name);
        struct stat cst;
        if (lstat(child, &cst) == 0) {
            if (S_ISREG(cst.st_mode)) {
                if (measure_file(child, &cst, s) != 0) rc = -1;
            } else if (S_ISDIR(cst.st_mode)) {
                if (walk(child, s) != 0) rc = -1;
            }
        } else {
            s->errors++;
        }
        free(child);
    }
    closedir(d);
    return rc;
}

static void print_json_string(const char *s) {
    putchar('"');
    for (; *s; s++) {
        unsigned char c = (unsigned char)*s;
        if (c == '"' || c == '\\') { putchar('\\'); putchar(c); }
        else if (c == '\n') fputs("\\n", stdout);
        else if (c == '\t') fputs("\\t", stdout);
        else if (c < 0x20) printf("\\u%04x", c);
        else putchar(c);
    }
    putchar('"');
}

int main(int argc, char **argv) {
    int argi = 1;
    if (argi < argc && strcmp(argv[argi], "-j") == 0) argi++;
    if (argi >= argc) {
        fprintf(stderr, "usage: phys [-j] PATH...\n");
        return 64;
    }
    int n = argc - argi;
    struct stats *all = calloc((size_t)n, sizeof(*all));
    off_t *per = calloc((size_t)n, sizeof(*per));
    if (!all || !per) { perror("calloc"); return 2; }
    for (int i = 0; i < n; i++) {
        cur_item = (unsigned int)i;
        walk(argv[argi + i], &all[i]);
    }
    if (next > 0) qsort(ext, next, sizeof(*ext), cmp_ext);
    off_t phys = unique_bytes();
    per_item_bytes((unsigned int)n, per);
    printf("{\"physical\":%lld,\"items\":[", (long long)phys);
    for (int i = 0; i < n; i++) {
        if (i) putchar(',');
        putchar('{');
        fputs("\"path\":", stdout);
        print_json_string(argv[argi + i]);
        printf(",\"files\":%llu,\"logical\":%llu,\"allocated\":%llu,\"physical\":%lld,\"errors\":%llu}",
               all[i].files, all[i].logical, all[i].allocated, (long long)per[i], all[i].errors);
    }
    printf("]}\n");
    free(all); free(per); free(ext);
    return 0;
}
