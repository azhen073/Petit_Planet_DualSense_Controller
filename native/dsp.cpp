// Fixed-size blocks. State and all buffers are owned by the calling worker.
#include <algorithm>
#include <cmath>
#include <complex>
#include <numbers>
#define API extern "C" __declspec(dllexport)
constexpr float tau = 2 * std::numbers::pi_v<float>;
using Complex = std::complex<float>;

static void spectrum(Complex* bins, float* out) {
    constexpr int n = 512;
    for (int i = 1, j = 0; i < n; ++i) {
        int bit = n / 2;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) std::swap(bins[i], bins[j]);
    }
    for (int length = 2; length <= n; length *= 2) {
        auto step = std::polar(1.f, -tau / length);
        for (int i = 0; i < n; i += length) {
            Complex w = 1;
            for (int j = 0; j < length / 2; ++j) {
                auto& a = bins[i + j];
                auto& b = bins[i + j + length / 2];
                auto t = b * w;
                b = a - t;
                a += t;
                w *= step;
            }
        }
    }
    for (int i = 0; i < 64; ++i) out[i] = std::abs(bins[i]) / 120;
}

// state: two DC estimators, two low-pass states, amplitude envelope, previous RMS
API void pp_process(const short* src, float* dst, float* state, const float* cfg, float* metrics) {
    float hp = 1 - std::exp(-tau * cfg[0] / 48000);
    float lp = 1 - std::exp(-tau * cfg[1] / 48000);
    float power = 0;
    Complex bins[512]{};
    for (int i = 0; i < 480; ++i) {
        float mid = 0, peak = 0;
        for (int ch = 0; ch < 2; ++ch) {
            int index = i * 2 + ch;
            float x = src[index] / 32768.f;
            mid += x * .5f;
            power += x*x;
            state[ch] += hp * (x - state[ch]);
            float high = x - state[ch];
            float& band = state[ch + 2];
            band += lp * (high - band);
            peak = std::max(peak, std::abs(band));
            dst[index] = band;
        }
        bins[i] = mid * (.5f - .5f * std::cos(tau * i / 479));
        float& env = state[4];
        env += (peak > env ? .009f : .00045f) * (peak - env);
        float gain = env > cfg[2] ? cfg[4] : 0.f;
        if (env > cfg[3]) gain *= (.25f + .75f * cfg[3] / env);
        dst[2*i] *= gain;
        dst[2*i+1] *= gain;
    }
    metrics[0] = std::sqrt(power / 960);
    metrics[1] = state[4];
    metrics[2] = std::max(0.f, metrics[0] - state[5]);
    state[5] = metrics[0];
    spectrum(bins, metrics + 3);
}

// Parameters per voice: kind, sample offset, duration, start/end Hz, ADSR in ms
// (sustain is a ratio), left/right gains, PCM length, pulse repeats, seed.
API void pp_voice(float* dst, const float* v, const short* wav, float* history) {
    int kind = int(v[0]), duration = int(v[2]) * 48;
    int period = duration / std::max(1, int(v[12]));
    unsigned seed = unsigned(v[13]) + unsigned(v[1]);
    for (int i = 0; i < 480; ++i) {
        int pos = int(v[1]) + i;
        if (pos >= duration) break;
        int local = pos % period;
        float ms = local / 48.f;
        float env = ms < v[5] ? ms / v[5] :
            std::lerp(1.f, v[7], std::min(1.f, (ms - v[5]) / std::max(.01f, v[6])));
        env *= std::min(1.f, (period - local - 1) / std::max(1.f, v[8] * 48));
        if (v[12] > 1 && local > period * .68f) env = 0;
        float hz = v[3];
        if (kind == 3) hz += (v[4] - hz) * local / (2.f * period);
        float phase = tau * hz * local / 48000.f;
        float x = std::sin(phase);
        if (kind == 1) x *= std::exp(-5.f * local / period);
        if (kind == 2) {
            seed = 1664525u * seed + 1013904223u;
            float white = (seed >> 8) / 8388608.f - 1;
            history[0] += .004f * (white - history[0]);
            history[1] += std::min(.08f, tau * hz / 48000) * (white - history[0] - history[1]);
            x = history[1] * 5;
        }
        for (int ch = 0; ch < 2; ++ch) {
            float sample = kind == 4 ? (wav && pos < int(v[11]) ? wav[2*pos + ch]/32768.f : 0) : x;
            dst[2*i + ch] += sample * env * v[9 + ch];
        }
    }
}

API void pp_mix(float* dst, const float* background, float gain, float bed, float* peak) {
    peak[0] = peak[1] = 0;
    for (int i = 0; i < 960; ++i) {
        float x = (dst[i] + background[i] * bed) * gain;
        dst[i] = std::isfinite(x) ? .45f * std::tanh(x / .45f) : 0;
        peak[i%2] = std::max(peak[i%2], std::abs(dst[i]));
    }
}
