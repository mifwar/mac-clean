/* The few terminal calls the picker needs, and a progress line for slow steps. */
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

enum { UP = 1000, DOWN, RIGHT, LEFT, PAGE_UP, PAGE_DOWN, RESIZED, CLOSED };

static struct termios before;
static volatile sig_atomic_t is_open;
static volatile sig_atomic_t resized;

static void put(const char *s) { ssize_t n = write(STDOUT_FILENO, s, strlen(s)); (void)n; }

void mc_term_close(void) {
    if (!is_open) return;
    is_open = 0;
    put("\033[?7h\033[?25h\033[?1049l");
    tcsetattr(STDIN_FILENO, TCSAFLUSH, &before);
}

static void on_signal(int sig) {
    if (sig == SIGWINCH) { resized = 1; return; }
    mc_term_close();
    signal(sig, SIG_DFL);
    raise(sig);
}

int32_t mc_is_terminal(void) { return isatty(STDIN_FILENO) && isatty(STDOUT_FILENO); }

/* Own screen, no cursor, no line wrapping, keys one by one. */
int32_t mc_term_open(void) {
    if (!mc_is_terminal() || tcgetattr(STDIN_FILENO, &before) != 0) return -1;
    struct termios raw = before;
    raw.c_lflag &= ~(tcflag_t)(ICANON | ECHO | ISIG | IEXTEN);
    raw.c_iflag &= ~(tcflag_t)IXON;
    raw.c_cc[VMIN] = 1;
    raw.c_cc[VTIME] = 0;
    static int ready;
    if (!ready) {
        atexit(mc_term_close);
        signal(SIGTERM, on_signal);
        signal(SIGHUP, on_signal);
        signal(SIGINT, on_signal);
        signal(SIGWINCH, on_signal);
        ready = 1;
    }
    is_open = 1;
    if (tcsetattr(STDIN_FILENO, TCSAFLUSH, &raw) != 0) { is_open = 0; return -1; }
    put("\033[?1049h\033[?25l\033[?7l");
    return 0;
}

int32_t mc_term_rows(void) {
    struct winsize w;
    return ioctl(STDOUT_FILENO, TIOCGWINSZ, &w) == 0 && w.ws_row > 0 ? w.ws_row : 24;
}

/* Forget keys pressed before a question was on screen. */
void mc_term_drain(void) { tcflush(STDIN_FILENO, TCIFLUSH); }

static int next_byte(int wait_ms) {
    struct pollfd p = {STDIN_FILENO, POLLIN, 0};
    unsigned char c;
    if (poll(&p, 1, wait_ms) <= 0) return -1;
    return read(STDIN_FILENO, &c, 1) == 1 ? c : -2;
}

int32_t mc_read_key(void) {
    int c;
    while ((c = next_byte(200)) == -1) if (resized) { resized = 0; return RESIZED; }
    if (c == -2) return CLOSED;
    if (c != 27) return c;
    int kind = next_byte(50);
    if (kind != '[' && kind != 'O') return 27;
    int code = next_byte(50), last = code;
    while (last >= 0 && !(last >= '@' && last <= '~')) last = next_byte(50);
    switch (last) {
        case 'A': return UP;
        case 'B': return DOWN;
        case 'C': return RIGHT;
        case 'D': return LEFT;
        case '~': return code == '5' ? PAGE_UP : code == '6' ? PAGE_DOWN : 0;
        default: return 0;
    }
}

static pthread_t spinner;
static volatile int spinning;
static char spin_text[128];

static void *spin(void *unused) {
    (void)unused;
    static const char *const frames[] = {"⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"};
    time_t start = time(NULL);
    for (int i = 0; spinning; i++) {
        fprintf(stderr, "\r\033[K%s %s %lds", frames[i % 10], spin_text, (long)(time(NULL) - start));
        fflush(stderr);
        usleep(100000);
    }
    fputs("\r\033[K", stderr);
    fflush(stderr);
    return NULL;
}

/* A line on stderr that is erased when done. Only on a terminal; MAC_CLEAN_PROGRESS=0 turns it off. */
void mc_progress_start(const char *text) {
    const char *off = getenv("MAC_CLEAN_PROGRESS");
    if (spinning || !isatty(STDERR_FILENO) || (off && strcmp(off, "0") == 0)) return;
    strlcpy(spin_text, text, sizeof(spin_text));
    spinning = 1;
    if (pthread_create(&spinner, NULL, spin, NULL) != 0) spinning = 0;
}

void mc_progress_stop(void) {
    if (!spinning) return;
    spinning = 0;
    pthread_join(spinner, NULL);
}
