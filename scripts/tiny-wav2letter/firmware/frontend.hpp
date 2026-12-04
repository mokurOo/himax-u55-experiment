#pragma once

#include <cstddef>
#include <cstdint>
#include "arm_math.h"

namespace asr {
constexpr unsigned kRate = 16000;
constexpr unsigned kFrame = 512;
constexpr unsigned kFrameStride = 160;
constexpr unsigned kFrames = 296;
constexpr unsigned kMfcc = 13;
constexpr unsigned kFeatures = 3 * kMfcc;
constexpr unsigned kRows = 148;
constexpr unsigned kClasses = 29;
constexpr unsigned kBlank = 28;
constexpr unsigned kContext = 49;
constexpr unsigned kWindow = (kFrames - 1) * kFrameStride + kFrame;
constexpr unsigned kHop = (kRows - 2 * kContext) * 2 * kFrameStride;
constexpr unsigned kInputBytes = kFrames * kFeatures;
constexpr unsigned kOutputBytes = kRows * kClasses;

constexpr unsigned LastWindow(unsigned samples)
{
    return samples <= kWindow ? 0 : (samples - kWindow + kHop - 1) / kHop;
}

class Frontend {
public:
    bool Init();
    bool Compute(const int16_t* pcm, unsigned samples, float scale, int zero, int8_t* output);

private:
    static constexpr unsigned kMels = 128;
    struct Filter {
        uint16_t first;
        uint16_t count;
        uint16_t offset;
    };

    void Frame(const int16_t* pcm, float* mfcc);
    void Deltas();
    void Quantize(float scale, int zero, int8_t* output);

    arm_rfft_fast_instance_f32 fft_{};
    Filter filters_[kMels]{};
    float weights_[kFrame]{};
    float window_[kFrame]{};
    float dct_[kMfcc][kMels]{};
    float fft_input_[kFrame]{};
    float fft_output_[kFrame]{};
    float mel_[kMels]{};
    float features_[3][kFrames][kMfcc]{};
    float silence_[kMfcc]{};
};

class Ctc {
public:
    unsigned Append(const int8_t* logits, unsigned first, unsigned end, char* text, unsigned capacity);
    void Reset() { previous_ = kBlank; }

private:
    unsigned previous_ = kBlank;
};

struct Level {
    unsigned rms;
    unsigned peak;
    int32_t dc;
    unsigned clip;
};
Level Measure(const int16_t* pcm, unsigned samples);
}  // namespace asr
