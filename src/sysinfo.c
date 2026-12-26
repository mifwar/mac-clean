#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/sysctl.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

/* kind: 1 = regular file, 2 = directory, 3 = symlink, 0 = other */
int32_t mc_lstat_info(
    const char *path,
    int64_t *out_size,
    int64_t *out_alloc,
    uint64_t *out_dev,
    int32_t *out_kind,
    int64_t *out_mtime
) {
    struct stat st;
    if (lstat(path, &st) != 0) return -1;
    *out_size = (int64_t)st.st_size;
    *out_alloc = (int64_t)st.st_blocks * 512LL;
    *out_dev = (uint64_t)st.st_dev;
    *out_mtime = (int64_t)st.st_mtime;
    if (S_ISREG(st.st_mode)) *out_kind = 1;
    else if (S_ISDIR(st.st_mode)) *out_kind = 2;
    else if (S_ISLNK(st.st_mode)) *out_kind = 3;
    else *out_kind = 0;
    return 0;
}

int32_t mc_file_extents(
    const char *path,
    int64_t file_size,
    int64_t *io_off,
    int64_t *out_offs,
    int64_t *out_lens,
    int32_t cap
) {
    if (file_size <= 0 || cap <= 0) return 0;
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return -1;
    int32_t count = 0;
    off_t off = (off_t)(*io_off);
    while (off < (off_t)file_size && count < cap) {
        struct log2phys l2p;
        memset(&l2p, 0, sizeof(l2p));
        l2p.l2p_contigbytes = (off_t)file_size - off;
        l2p.l2p_devoffset = off;
        if (fcntl(fd, F_LOG2PHYS_EXT, &l2p) == -1) {
            close(fd);
            return -2;
        }
        off_t contig = l2p.l2p_contigbytes;
        off_t phys = l2p.l2p_devoffset;
        if (contig <= 0) {
            off = (off_t)file_size;
            break;
        }
        if (phys >= 0) {
            out_offs[count] = (int64_t)phys;
            out_lens[count] = (int64_t)contig;
            count++;
        }
        off += contig;
    }
    *io_off = (int64_t)off;
    close(fd);
    return count;
}

int32_t mc_disk_info(const char *path, uint64_t *out_total, uint64_t *out_free) {
    struct statvfs st;
    if (statvfs(path, &st) != 0) return -1;
    *out_total = (uint64_t)st.f_blocks * (uint64_t)st.f_frsize;
    *out_free = (uint64_t)st.f_bavail * (uint64_t)st.f_frsize;
    return 0;
}

int32_t mc_swap_info(uint64_t *out_total, uint64_t *out_used, uint64_t *out_free) {
    struct xsw_usage xsw;
    size_t sz = sizeof(xsw);
    if (sysctlbyname("vm.swapusage", &xsw, &sz, NULL, 0) != 0) {
        *out_total = 0;
        *out_used = 0;
        *out_free = 0;
        return -1;
    }
    *out_total = (uint64_t)xsw.xsu_total;
    *out_used = (uint64_t)xsw.xsu_used;
    *out_free = (uint64_t)xsw.xsu_avail;
    return 0;
}

int64_t mc_now_secs(void) {
    return (int64_t)time(NULL);
}

int64_t mc_uptime_secs(void) {
    struct timeval tv;
    size_t sz = sizeof(tv);
    if (sysctlbyname("kern.boottime", &tv, &sz, NULL, 0) != 0) return 0;
    time_t now = time(NULL);
    return now > tv.tv_sec ? (int64_t)(now - tv.tv_sec) : 0;
}

int32_t mc_format_time(uint8_t *buf, int32_t cap) {
    if (cap <= 1) return 0;
    time_t now = time(NULL);
    struct tm tm_buf;
    localtime_r(&now, &tm_buf);
    return (int32_t)strftime((char *)buf, (size_t)cap, "%Y-%m-%d %H:%M", &tm_buf);
}

int32_t mc_hostname(uint8_t *buf, int32_t cap) {
    if (cap <= 1) return 0;
    if (gethostname((char *)buf, (size_t)(cap - 1)) != 0) return 0;
    buf[cap - 1] = 0;
    return (int32_t)strlen((char *)buf);
}

int32_t mc_os_version(uint8_t *buf, int32_t cap) {
    if (cap <= 1) return 0;
    size_t sz = (size_t)(cap - 1);
    if (sysctlbyname("kern.osproductversion", buf, &sz, NULL, 0) != 0) return 0;
    buf[cap - 1] = 0;
    return (int32_t)strlen((char *)buf);
}

int32_t mc_cwd(uint8_t *buf, int32_t cap) {
    if (cap <= 1) return 0;
    if (!getcwd((char *)buf, (size_t)cap)) return 0;
    return (int32_t)strlen((char *)buf);
}

int32_t mc_realpath(const char *path, uint8_t *buf, int32_t cap) {
    char resolved[PATH_MAX];
    if (!realpath(path, resolved)) return -1;
    size_t n = strlen(resolved);
    if ((int32_t)n >= cap) return -1;
    memcpy(buf, resolved, n + 1);
    return (int32_t)n;
}

int32_t mc_readlink(const char *path, uint8_t *buf, int32_t cap) {
    if (cap <= 1) return -1;
    ssize_t n = readlink(path, (char *)buf, (size_t)(cap - 1));
    if (n < 0) return -1;
    buf[n] = 0;
    return (int32_t)n;
}

/* 1 = readable, 0 = missing/other, -1 = EACCES/EPERM */
int32_t mc_tcc_probe(const char *path) {
    struct stat st;
    if (stat(path, &st) != 0) return 0;
    DIR *d = opendir(path);
    if (!d) {
        if (errno == EACCES || errno == EPERM) return -1;
        return 0;
    }
    closedir(d);
    return 1;
}

static int remove_recursive(const char *path) {
    struct stat st;
    if (lstat(path, &st) != 0) return errno == ENOENT ? 0 : -1;
    if (!S_ISDIR(st.st_mode)) {
        return unlink(path) == 0 ? 0 : -1;
    }
    DIR *d = opendir(path);
    if (!d) return -1;
    int rc = 0;
    struct dirent *de;
    size_t plen = strlen(path);
    while ((de = readdir(d)) != NULL) {
        if (de->d_name[0] == '.' && (de->d_name[1] == '\0' ||
            (de->d_name[1] == '.' && de->d_name[2] == '\0'))) continue;
        size_t nlen = plen + 1 + strlen(de->d_name) + 1;
        char *child = malloc(nlen);
        if (!child) { rc = -1; break; }
        snprintf(child, nlen, "%s/%s", path, de->d_name);
        if (remove_recursive(child) != 0) rc = -1;
        free(child);
    }
    closedir(d);
    if (rmdir(path) != 0) rc = -1;
    return rc;
}

int32_t mc_remove_tree(const char *path) {
    return remove_recursive(path) == 0 ? 0 : -1;
}
