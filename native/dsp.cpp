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

// State: DC pair, low-pass pair, envelope, previous RMS, slow floor, phase, two side envelopes.
API void pp_process(const short* src, float* dst, float* state, const float* cfg, float* metrics) {
    float hp = 1 - std::exp(-tau * cfg[0] / 48000);
    float lp = 1 - std::exp(-tau * cfg[1] / 48000);
    float power = 0, energy = 0;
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
            energy += band * band;
            dst[index] = band;
        }
        bins[i] = mid * (.5f - .5f * std::cos(tau * i / 479));
        float& env = state[4];
        env += (peak > env ? .009f : .00045f) * (peak - env);
        // Quiet game mixes need substantial make-up gain. Track the background
        // slowly so that stationary music has less weight than a new impact.
        state[6] += .000065f * (env - state[6]);
        state[7] += tau * 95 / 48000;
        if (state[7] >= tau) state[7] -= tau;
        float gate = std::clamp((env - cfg[2]) / std::max(.0002f, cfg[2]), 0.f, 1.f);
        float emphasis = std::clamp((env - state[6]) / (env + .0001f), 0.f, 1.f);
        float makeup = std::min(45.f, .28f / (env + .003f));
        float gain = gate * cfg[4] * makeup * (.33f + .67f * emphasis);
        if (env > cfg[3]) gain *= (.25f + .75f * cfg[3] / env);
        float carrier = std::sin(state[7]);
        for (int ch = 0; ch < 2; ++ch) {
            float& value = dst[2*i + ch];
            float& side = state[8 + ch];
            side += .002f * (std::abs(value) - side);
            value = gain * (.65f * value + .7f * carrier * side);
        }
    }
    metrics[0] = std::sqrt(power / 960);
    metrics[1] = state[4];
    metrics[2] = std::max(0.f, metrics[0] - state[5]);
    state[5] = metrics[0];
    spectrum(bins, metrics + 3);
    // Relative onset gate. Simultaneous changes across bands reject sustained music.
    float bass = std::sqrt(energy / 960), high = 0;
    for (int i = 16; i < 64; ++i) high += metrics[3+i] * metrics[3+i];
    high = std::sqrt(high);
    float& lowFloor = state[10];
    float& highFloor = state[11];
    float& age = state[12];
    float& pulse = state[13];
    float& warmup = state[14];
    if (warmup == 0) { lowFloor = bass; highFloor = high; age = 20; }
    float lowRise = bass / (.00035f + lowFloor);
    float highRise = high / (.00012f + highFloor);
    bool onset = (lowRise > 1.48f && highRise > 1.18f) ||
                 (lowRise > 2.05f && metrics[2] > .0007f) ||
                 (highRise > 3.f && lowRise > 1.12f);
    // Audio-only cadence emphasis. Require coincident texture in multiple
    // bands; do not generate synthetic steps from an oscillator or a stick.
    bool cadence = cfg[6] > 0;
    // Gait hints are valid only while the corresponding controls are held.
    // Otherwise infer a period from recent sound onsets. Never free-run.
    float& interval = state[16];
    float& alternate = state[17];
    if (age > 65) interval = 0;
    int gait = int(cfg[7]);
    if (!gait && interval > 0) gait = interval > 39 ? 1 : (interval < 31 ? 3 : 2);
    int refractory = gait == 1 ? 31 : gait == 3 ? 21 : 24;
    if (cadence) {
        auto magnitude = [&](int lo, int hi) {
            float energy = 0;
            for (int i = lo; i < hi; ++i) energy += std::norm(bins[i]);
            return std::sqrt(energy) / 120;
        };
        float texture = magnitude(34, 70);
        float air = magnitude(70, 155);
        float gate = cfg[6] * .00001f * (gait == 1 ? .86f : gait == 3 ? 1.12f : 1.f);
        float& floor = state[15];
        onset = texture > gate && air > gate * .68f && texture + air > std::max(floor * 1.28f, gate * 2.2f) &&
                magnitude(16, 34) > gate * .6f && magnitude(3, 8) + magnitude(8, 16) > gate * 2;
        floor += .033f * (texture + air - floor);
    }
    if (onset && age >= (cadence ? refractory : 17) && warmup >= 15 && bass > cfg[2]) {
        if (alternate && age >= 21 && age <= 53)
            interval = interval ? .55f * interval + .45f * age : age;
        alternate = alternate > 0 ? -1.f : 1.f;
        pulse = std::clamp(.38f * lowRise + .08f * highRise, cadence ? .82f : 0.f, 1.f);
        if (cadence) pulse *= gait == 1 ? .7f : gait == 3 ? 1.12f : 1.f;
        age = 0;
    }
    float accent = pulse * std::exp(-(cadence ? .36f : .22f) * age);
    for (int i = 0; i < 480; ++i) {
        float t = (age + i / 480.f) * .01f;
        float hit = std::sin(tau * 90 * t) * std::min(1.f, t * 300) * accent;
        for (int c = 0; c < 2; ++c) {
            float& sample = dst[2*i + c];
            float pan = cadence && (c ? alternate : -alternate) > 0 ? .58f : 1.f;
            // Leave room above the walking pulse for takeoff and impacts.
            // Keep the ambience independent of the accent level.
            sample = sample * cfg[5] + (sample * accent * .34f + hit * cfg[4] * .105f) * pan;
        }
    }
    lowFloor += .045f * (bass - lowFloor);
    highFloor += .045f * (high - highFloor);
    age = std::min(100.f, age + 1);
    warmup = std::min(20.f, warmup + 1);
    metrics[67] = accent;
    metrics[68] = cadence ? float(gait) : 0;
    metrics[69] = interval * 10;
    metrics[70] = age == 1 ? 1.f : 0.f;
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
        if (v[12] > 1) {
            const float remaining = period * .68f - local;
            env *= std::clamp(remaining / 288.f, 0.f, 1.f);
        }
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

API void pp_mix_channels(float* dst, const float* background, float gain, float bed, float* peak,
                         float left, float right) {
    peak[0] = peak[1] = 0;
    for (int i = 0; i < 960; ++i) {
        float x = (dst[i] + background[i] * bed) * gain;
        const float trim = (i % 2) ? right : left;
        dst[i] = std::isfinite(x) ? .45f * std::tanh(x / .45f) * std::clamp(trim, 0.f, 1.f) : 0;
        peak[i%2] = std::max(peak[i%2], std::abs(dst[i]));
    }
}

API void pp_mix(float* dst, const float* background, float gain, float bed, float* peak) {
    pp_mix_channels(dst, background, gain, bed, peak, 1.f, 1.f);
}
