// Wav2Letter frontend based on the Arm MLEK ASR reference (Apache-2.0).
#include "frontend.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

namespace asr {
namespace {
constexpr float kPi = 3.14159265358979323846f;
constexpr float kFreqStep = 200.0f / 3.0f;
constexpr float kLogStep = 1.8562979903656f / 27.0f;
constexpr float kMinLogMel = 1000.0f / kFreqStep;
constexpr float kDelta1[] = {0.0666666667f, 0.05f, 0.0333333333f, 0.0166666667f,
                             -3.46944695e-18f, -0.0166666667f, -0.0333333333f,
                             -0.05f, -0.0666666667f};
constexpr float kDelta2[] = {0.06060606f, 0.01515152f, -0.01731602f, -0.03679654f,
                             -0.04329004f, -0.03679654f, -0.01731602f, 0.01515152f,
                             0.06060606f};
constexpr char kLabels[] =
#include "labels.inc"
;
static_assert(sizeof(kLabels) == kClasses + 1, "CTC class count");

float Mel(float hz)
{
    return hz < 1000.0f ? hz / kFreqStep : kMinLogMel + std::log(hz / 1000.0f) / kLogStep;
}

float Hertz(float mel)
{
    return mel < kMinLogMel ? kFreqStep * mel : 1000.0f * std::exp(kLogStep * (mel - kMinLogMel));
}
}  // namespace

bool Frontend::Init()
{
    if (arm_rfft_fast_init_f32(&fft_, kFrame) != ARM_MATH_SUCCESS) return false;
    for (unsigned i = 0; i < kFrame; ++i) {
        window_[i] = 0.5f - 0.5f * std::cos(i * (2.0f * kPi / kFrame));
    }

    const float melStep = Mel(kRate / 2.0f) / (kMels + 1);
    unsigned offset = 0;
    for (unsigned bank = 0; bank < kMels; ++bank) {
        const float left = bank * melStep;
        const float center = (bank + 1) * melStep;
        const float right = (bank + 2) * melStep;
        const float norm = 2.0f / (Hertz(right) - Hertz(left));
        auto& filter = filters_[bank];
        filter = {0, 0, static_cast<uint16_t>(offset)};
        for (unsigned bin = 0; bin < kFrame / 2; ++bin) {
            const float mel = Mel(bin * (static_cast<float>(kRate) / kFrame));
            if (mel <= left || mel >= right) continue;
            if (offset == sizeof(weights_) / sizeof(weights_[0])) return false;
            if (filter.count == 0) filter.first = bin;
            const float triangle = mel <= center ? (mel - left) / (center - left) :
                                                   (right - mel) / (right - center);
            weights_[offset++] = triangle * norm;
            ++filter.count;
        }
    }

    float angle = 0.0f;
    for (unsigned k = 0; k < kMfcc; ++k) {
        const float norm = std::sqrt((k == 0 ? 1.0f : 2.0f) / kMels);
        for (unsigned m = 0; m < kMels; ++m) {
            dct_[k][m] = norm * std::cos((m + 0.5f) * angle);
        }
        angle += kPi / kMels;
    }

    const int16_t zeros[kFrame]{};
    Frame(zeros, silence_);
    return true;
}

void Frontend::Frame(const int16_t* pcm, float* mfcc)
{
    for (unsigned i = 0; i < kFrame; ++i) {
        fft_input_[i] = static_cast<float>(pcm[i]) * (1.0f / 32768.0f) * window_[i];
    }
    arm_rfft_fast_f32(&fft_, fft_input_, fft_output_, 0);

    // CMSIS packs DC and Nyquist together. The reference bank excludes Nyquist.
    fft_input_[0] = fft_output_[0] * fft_output_[0];
    for (unsigned bin = 1; bin < kFrame / 2; ++bin) {
        const float real = fft_output_[2 * bin];
        const float imag = fft_output_[2 * bin + 1];
        fft_input_[bin] = real * real + imag * imag;
    }

    float maximum = -INFINITY;
    for (unsigned m = 0; m < kMels; ++m) {
        const auto& filter = filters_[m];
        float energy = 1e-10f;
        for (unsigned i = 0; i < filter.count; ++i) {
            energy += fft_input_[filter.first + i] * weights_[filter.offset + i];
        }
        mel_[m] = std::log(energy) * 4.342944819032518f;
        maximum = std::max(maximum, mel_[m]);
    }
    for (float& energy : mel_) energy = std::max(energy, maximum - 80.0f);
    for (unsigned k = 0; k < kMfcc; ++k) arm_dot_prod_f32(dct_[k], mel_, kMels, &mfcc[k]);
}

void Frontend::Deltas()
{
    std::memset(features_[1], 0, sizeof(features_[1]));
    std::memset(features_[2], 0, sizeof(features_[2]));
    for (unsigned frame = 4; frame < kFrames - 4; ++frame) {
        for (unsigned feature = 0; feature < kMfcc; ++feature) {
            float first = 0.0f, second = 0.0f;
            for (unsigned tap = 0; tap < 9; ++tap) {
                const float mfcc = features_[0][frame + tap - 4][feature];
                first += mfcc * kDelta1[8 - tap];
                second += mfcc * kDelta2[8 - tap];
            }
            features_[1][frame][feature] = first;
            features_[2][frame][feature] = second;
        }
    }
}

void Frontend::Quantize(float scale, int zero, int8_t* output)
{
    for (unsigned group = 0; group < 3; ++group) {
        // Each whole feature block has its own mean and sample standard deviation.
        float mean = 0.0f, variance = 0.0f;
        constexpr unsigned count = kFrames * kMfcc;
        for (const auto& row : features_[group]) {
            for (float value : row) mean += value;
        }
        mean /= count;
        for (const auto& row : features_[group]) {
            for (float value : row) {
                const float diff = value - mean;
                variance += diff * diff;
            }
        }
        const float stddev = std::sqrt(variance / (count - 1));
        const float inverse = stddev == 0.0f ? 0.0f : 1.0f / stddev;
        const float centeredMean = mean * inverse;
        for (unsigned frame = 0; frame < kFrames; ++frame) {
            for (unsigned feature = 0; feature < kMfcc; ++feature) {
                const float norm = features_[group][frame][feature] * inverse - centeredMean;
                const float q = std::round(norm / scale + zero);
                output[frame * kFeatures + group * kMfcc + feature] =
                    static_cast<int8_t>(std::max(-128.0f, std::min(127.0f, q)));
            }
        }
    }
}

bool Frontend::Compute(const int16_t* pcm, unsigned samples, float scale, int zero, int8_t* output)
{
    if (samples > kWindow || !std::isfinite(scale) || scale <= 0.0f) return false;
    unsigned frame = 0;
    for (; frame * kFrameStride + kFrame <= samples; ++frame) {
        Frame(pcm + frame * kFrameStride, features_[0][frame]);
    }
    for (; frame < kFrames; ++frame) std::memcpy(features_[0][frame], silence_, sizeof(silence_));
    Deltas();
    Quantize(scale, zero, output);
    return true;
}

unsigned Ctc::Append(const int8_t* logits, unsigned first, unsigned end, char* text, unsigned capacity)
{
    if (first > end || end > kRows || capacity == 0) return 0;
    unsigned size = 0;
    for (unsigned i = first; i < end; ++i) {
        const int8_t* row = logits + i * kClasses;
        const unsigned best = std::max_element(row, row + kClasses) - row;
        if (best != previous_ && best != kBlank && size + 1 < capacity) text[size++] = kLabels[best];
        previous_ = best;
    }
    text[size] = '\0';
    return size;
}

Level Measure(const int16_t* pcm, unsigned samples)
{
    if (samples == 0) return {};
    uint64_t squares = 0;
    int64_t sum = 0;
    int peak = 0;
    unsigned clip = 0;
    for (unsigned i = 0; i < samples; ++i) {
        const int value = pcm[i];
        const int magnitude = std::abs(value);
        peak = std::max(peak, magnitude);
        squares += static_cast<uint32_t>(value * value);
        sum += value;
        clip += magnitude >= 32700;
    }
    const unsigned rms = static_cast<unsigned>(std::sqrt(static_cast<float>(squares) / samples));
    return {rms, static_cast<unsigned>(peak), static_cast<int32_t>(sum / samples), clip};
}
}  // namespace asr
