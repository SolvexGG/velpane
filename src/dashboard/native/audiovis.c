/* Pure C real-time audio capture + Radix-2 FFT DSP engine for Desktop Dashboard.
 *
 * - Captures system audio from PipeWire / PulseAudio (@DEFAULT_SINK@.monitor) via parec pipe.
 * - Zero external -dev dependencies: compiles with \`gcc -O3 -shared -fPIC -lm -lpthread\`.
 * - 1024-point Hann-windowed Radix-2 FFT -> 24 logarithmic bands + bass/mid/high energy.
 * - Built-in silence gate + pause/resume (kills parec & sleeps on condvar -> 0.0% idle CPU).
 */

#define _GNU_SOURCE
#include <errno.h>
#include <math.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#define FFT_SIZE 512
#define NUM_BANDS 24
#define SAMPLE_RATE 22050.0f
#define PI_F 3.14159265358979323846f

static float g_hann[FFT_SIZE];
static int g_band_edges[NUM_BANDS + 1];
static int g_tables_ready = 0;

static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_cond = PTHREAD_COND_INITIALIZER;
static pthread_t g_thread;
static int g_running = 0;
static int g_paused = 0;
static pid_t g_child_pid = -1;

static float g_bands[NUM_BANDS];
static float g_energy[3]; /* bass, mid, high */
static float g_running_peak = 0.12f;
static int g_active_hold = 0;

static void init_tables(void) {
    if (g_tables_ready) {
        return;
    }
    for (int i = 0; i < FFT_SIZE; ++i) {
        g_hann[i] = 0.5f * (1.0f - cosf((2.0f * PI_F * (float)i) / (float)(FFT_SIZE - 1)));
    }
    /* Logarithmic frequency edges from 35 Hz to 15000 Hz */
    const float f_min = 35.0f;
    const float f_max = 10500.0f;
    const float ratio = f_max / f_min;
    const float bin_hz = SAMPLE_RATE / (float)FFT_SIZE;
    int prev = 1;
    g_band_edges[0] = 1;
    for (int b = 1; b <= NUM_BANDS; ++b) {
        float freq = f_min * powf(ratio, (float)b / (float)NUM_BANDS);
        int bin = (int)lroundf(freq / bin_hz);
        if (bin <= prev) {
            bin = prev + 1;
        }
        if (bin > (FFT_SIZE / 2)) {
            bin = FFT_SIZE / 2;
        }
        g_band_edges[b] = bin;
        prev = bin;
    }
    g_tables_ready = 1;
}

static void fft_radix2(float *re, float *im, int n) {
    int j = 0;
    for (int i = 1; i < n; ++i) {
        int bit = n >> 1;
        while (j & bit) {
            j ^= bit;
            bit >>= 1;
        }
        j ^= bit;
        if (i < j) {
            float tr = re[i];
            re[i] = re[j];
            re[j] = tr;
            float ti = im[i];
            im[i] = im[j];
            im[j] = ti;
        }
    }

    for (int len = 2; len <= n; len <<= 1) {
        float ang = -2.0f * PI_F / (float)len;
        float wlen_r = cosf(ang);
        float wlen_i = sinf(ang);
        int half = len >> 1;
        for (int i = 0; i < n; i += len) {
            float wr = 1.0f;
            float wi = 0.0f;
            for (int k = 0; k < half; ++k) {
                int idx1 = i + k;
                int idx2 = idx1 + half;
                float ur = re[idx1];
                float ui = im[idx1];
                float vr = re[idx2] * wr - im[idx2] * wi;
                float vi = re[idx2] * wi + im[idx2] * wr;
                re[idx1] = ur + vr;
                im[idx1] = ui + vi;
                re[idx2] = ur - vr;
                im[idx2] = ui - vi;
                float nwr = wr * wlen_r - wi * wlen_i;
                wi = wr * wlen_i + wi * wlen_r;
                wr = nwr;
            }
        }
    }
}

void audiovis_process_pcm(const float *samples, int count) {
    init_tables();
    if (!samples || count <= 0) {
        return;
    }

    float re[FFT_SIZE];
    float im[FFT_SIZE];
    double sq_sum = 0.0;
    int copy_n = count < FFT_SIZE ? count : FFT_SIZE;
    for (int i = 0; i < copy_n; ++i) {
        float s = samples[i];
        sq_sum += (double)s * (double)s;
        re[i] = s * g_hann[i];
        im[i] = 0.0f;
    }
    for (int i = copy_n; i < FFT_SIZE; ++i) {
        re[i] = 0.0f;
        im[i] = 0.0f;
    }

    float rms = sqrtf((float)(sq_sum / (double)copy_n));
    int has_signal = (rms > 0.0012f);

    float raw_bands[NUM_BANDS];
    memset(raw_bands, 0, sizeof(raw_bands));

    if (has_signal) {
        fft_radix2(re, im, FFT_SIZE);
        const float norm = 2.0f / (float)FFT_SIZE;
        float frame_max = 0.0f;
        for (int b = 0; b < NUM_BANDS; ++b) {
            int b0 = g_band_edges[b];
            int b1 = g_band_edges[b + 1];
            if (b1 <= b0) {
                b1 = b0 + 1;
            }
            float acc = 0.0f;
            for (int k = b0; k < b1 && k < (FFT_SIZE / 2); ++k) {
                float mag = sqrtf(re[k] * re[k] + im[k] * im[k]) * norm;
                acc += mag;
            }
            float avg = acc / (float)(b1 - b0);
            /* Slight treble lift so highs stay expressive alongside bass */
            float lift = 1.0f + 1.6f * ((float)b / (float)(NUM_BANDS - 1));
            float val = log1pf(avg * 28.0f * lift);
            raw_bands[b] = val;
            if (val > frame_max) {
                frame_max = val;
            }
        }
        pthread_mutex_lock(&g_lock);
        if (frame_max > g_running_peak) {
            g_running_peak = g_running_peak * 0.7f + frame_max * 0.3f;
        } else {
            g_running_peak = g_running_peak * 0.994f;
            if (g_running_peak < 0.14f) {
                g_running_peak = 0.14f;
            }
        }
        float inv_peak = 1.0f / g_running_peak;
        for (int b = 0; b < NUM_BANDS; ++b) {
            float target = raw_bands[b] * inv_peak;
            if (target > 1.0f) {
                target = 1.0f;
            }
            float cur = g_bands[b];
            float alpha = (target > cur) ? 0.62f : 0.20f;
            g_bands[b] = cur + (target - cur) * alpha;
        }
        float bass = 0.0f, mid = 0.0f, high = 0.0f;
        for (int b = 0; b < 6; ++b) bass += g_bands[b];
        for (int b = 6; b < 15; ++b) mid += g_bands[b];
        for (int b = 15; b < NUM_BANDS; ++b) high += g_bands[b];
        g_energy[0] = bass / 6.0f;
        g_energy[1] = mid / 9.0f;
        g_energy[2] = high / (float)(NUM_BANDS - 15);
        g_active_hold = 42;
        pthread_mutex_unlock(&g_lock);
    } else {
        pthread_mutex_lock(&g_lock);
        for (int b = 0; b < NUM_BANDS; ++b) {
            g_bands[b] *= 0.80f;
            if (g_bands[b] < 0.002f) {
                g_bands[b] = 0.0f;
            }
        }
        for (int e = 0; e < 3; ++e) {
            g_energy[e] *= 0.80f;
            if (g_energy[e] < 0.002f) {
                g_energy[e] = 0.0f;
            }
        }
        if (g_active_hold > 0) {
            g_active_hold--;
        }
        pthread_mutex_unlock(&g_lock);
    }
}

static void kill_child_locked(void) {
    if (g_child_pid > 0) {
        pid_t pid = g_child_pid;
        g_child_pid = -1;
        kill(pid, SIGTERM);
        waitpid(pid, NULL, WNOHANG);
    }
}

static int spawn_parec(pid_t *out_pid) {
    int pipefd[2];
    if (pipe(pipefd) != 0) {
        return -1;
    }
    pid_t pid = fork();
    if (pid < 0) {
        close(pipefd[0]);
        close(pipefd[1]);
        return -1;
    }
    if (pid == 0) {
        prctl(PR_SET_PDEATHSIG, SIGTERM);
        close(pipefd[0]);
        dup2(pipefd[1], STDOUT_FILENO);
        close(pipefd[1]);
        FILE *devnull = fopen("/dev/null", "w");
        if (devnull) {
            dup2(fileno(devnull), STDERR_FILENO);
            fclose(devnull);
        }
        char *argv[] = {
            "parec",
            "--raw",
            "--format=float32le",
            "--rate=22050",
            "--channels=1",
            "--latency-msec=45",
            "-d",
            "@DEFAULT_SINK@.monitor",
            NULL,
        };
        execvp("parec", argv);
        _exit(127);
    }
    close(pipefd[1]);
    *out_pid = pid;
    return pipefd[0];
}

static void *capture_loop(void *arg) {
    (void)arg;
    float pcm[FFT_SIZE];
    const size_t chunk_bytes = sizeof(pcm);

    while (1) {
        pthread_mutex_lock(&g_lock);
        while (g_running && g_paused) {
            kill_child_locked();
            memset(g_bands, 0, sizeof(g_bands));
            memset(g_energy, 0, sizeof(g_energy));
            g_active_hold = 0;
            pthread_cond_wait(&g_cond, &g_lock);
        }
        if (!g_running) {
            kill_child_locked();
            pthread_mutex_unlock(&g_lock);
            break;
        }
        pthread_mutex_unlock(&g_lock);

        pid_t pid = -1;
        int fd = spawn_parec(&pid);
        if (fd < 0) {
            usleep(500000);
            continue;
        }
        pthread_mutex_lock(&g_lock);
        g_child_pid = pid;
        pthread_mutex_unlock(&g_lock);

        while (1) {
            pthread_mutex_lock(&g_lock);
            int stop_now = (!g_running || g_paused);
            pthread_mutex_unlock(&g_lock);
            if (stop_now) {
                break;
            }
            size_t got = 0;
            uint8_t *buf = (uint8_t *)pcm;
            int eof_or_err = 0;
            while (got < chunk_bytes) {
                ssize_t n = read(fd, buf + got, chunk_bytes - got);
                if (n > 0) {
                    got += (size_t)n;
                } else if (n < 0 && errno == EINTR) {
                    continue;
                } else {
                    eof_or_err = 1;
                    break;
                }
            }
            if (eof_or_err) {
                break;
            }
            audiovis_process_pcm(pcm, FFT_SIZE);
        }

        close(fd);
        pthread_mutex_lock(&g_lock);
        if (g_child_pid == pid) {
            g_child_pid = -1;
        }
        pthread_mutex_unlock(&g_lock);
        kill(pid, SIGTERM);
        waitpid(pid, NULL, 0);

        pthread_mutex_lock(&g_lock);
        int still_active = (g_running && !g_paused);
        pthread_mutex_unlock(&g_lock);
        if (still_active) {
            usleep(400000);
        }
    }
    return NULL;
}

int audiovis_start(void) {
    init_tables();
    pthread_mutex_lock(&g_lock);
    if (g_running) {
        pthread_mutex_unlock(&g_lock);
        return 1;
    }
    g_running = 1;
    g_paused = 0;
    if (pthread_create(&g_thread, NULL, capture_loop, NULL) != 0) {
        g_running = 0;
        pthread_mutex_unlock(&g_lock);
        return 0;
    }
    pthread_mutex_unlock(&g_lock);
    return 1;
}

void audiovis_pause(int paused) {
    pthread_mutex_lock(&g_lock);
    g_paused = paused ? 1 : 0;
    if (g_paused) {
        kill_child_locked();
    }
    pthread_cond_broadcast(&g_cond);
    pthread_mutex_unlock(&g_lock);
}

void audiovis_stop(void) {
    pthread_mutex_lock(&g_lock);
    if (!g_running) {
        pthread_mutex_unlock(&g_lock);
        return;
    }
    g_running = 0;
    g_paused = 0;
    kill_child_locked();
    pthread_cond_broadcast(&g_cond);
    pthread_mutex_unlock(&g_lock);
    pthread_join(g_thread, NULL);
}

int audiovis_get_bands(float *out_bands, int max_bands, float *out_energy) {
    pthread_mutex_lock(&g_lock);
    int n = max_bands < NUM_BANDS ? max_bands : NUM_BANDS;
    if (out_bands && n > 0) {
        memcpy(out_bands, g_bands, (size_t)n * sizeof(float));
    }
    if (out_energy) {
        out_energy[0] = g_energy[0];
        out_energy[1] = g_energy[1];
        out_energy[2] = g_energy[2];
    }
    int active = (g_active_hold > 0) ? 1 : 0;
    pthread_mutex_unlock(&g_lock);
    return active;
}
