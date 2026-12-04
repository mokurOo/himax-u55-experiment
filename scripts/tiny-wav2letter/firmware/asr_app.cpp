#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>

#include "WE2_device.h"
#include "WE2_core.h"
#include "WE2_device_addr.h"
#include "hx_drv_scu.h"
extern "C" {
#include "hx_drv_pmu.h"
#include "powermode.h"
}
#include "spi_eeprom_comm.h"
#include "xprintf.h"
#include "ethosu_driver.h"
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"
#include "tensorflow/lite/schema/schema_generated.h"

#include "asr_config.h"
#include "frontend.hpp"
#include "pdm_capture.hpp"
#include "telemetry.hpp"

namespace {
constexpr uintptr_t kModelFlashOffset = ASR_MODEL_FLASH_OFFSET;
constexpr uintptr_t kModelAddress = BASE_ADDR_FLASH1_R_ALIAS + kModelFlashOffset;
constexpr unsigned kArenaBytes = ASR_ARENA_BYTES;
static_assert(BASE_ADDR_FLASH1_R_ALIAS == 0x3A000000, "Expected WE2 flash XIP alias");
static_assert(kModelFlashOffset + ASR_MODEL_BYTES < 0x1000000, "Model exceeds WE2 flash");
alignas(32) __attribute__((section(".asr_workspace"))) uint8_t arena[kArenaBytes];
alignas(32) __attribute__((section(".asr_workspace"))) asr::Frontend frontend;
ethosu_driver npu{};
tflite::MicroInterpreter* interpreter;

#if ASR_LIVE_MODE
alignas(32) __attribute__((section(".asr_workspace"))) int16_t snapshot[asr::kWindow];
#else
alignas(32) __attribute__((section(".asr_pcm"))) constexpr int16_t kClip[] = {
#include "fixed_pcm.inc"
};
constexpr unsigned kClipSamples = sizeof(kClip) / sizeof(kClip[0]);
#endif

bool Error(const char* reason)
{
    xprintf("WE2_ERROR %s\r\n", reason);
    return false;
}

void NpuIrq() { ethosu_irq_handler(&npu); }

bool IsTensor(const TfLiteTensor* tensor, const int* shape, int rank, unsigned bytes)
{
    return tensor && tensor->type == kTfLiteInt8 && tensor->dims &&
           tensor->dims->size == rank && tensor->bytes == bytes &&
           std::memcmp(tensor->dims->data, shape, rank * sizeof(int)) == 0 &&
           std::isfinite(tensor->params.scale) && tensor->params.scale > 0.0f;
}

bool InitModel()
{
    const auto* buffer = reinterpret_cast<const uint8_t*>(kModelAddress);
    flatbuffers::Verifier verifier(buffer, ASR_MODEL_BYTES);
    if (!tflite::VerifyModelBuffer(verifier)) {
        xprintf("WE2_ERROR invalid TFLite model at 0x%x\r\n", kModelAddress);
        return false;
    }
    const auto* model = tflite::GetModel(buffer);
    if (model->version() != TFLITE_SCHEMA_VERSION || model->subgraphs()->size() != 1 ||
        model->subgraphs()->Get(0)->operators()->size() != 1 || model->operator_codes()->size() != 1 ||
        !model->operator_codes()->Get(0)->custom_code() ||
        std::strcmp(model->operator_codes()->Get(0)->custom_code()->c_str(), "ethos-u") != 0) {
        return Error("TFLite schema or operator contract");
    }
    if (ethosu_init(&npu, reinterpret_cast<void*>(BASE_ADDR_APB_U55_CTRL_ALIAS),
                    nullptr, 0, true, true) != 0) return Error("Ethos-U initialization");
    EPII_NVIC_SetVector(U55_IRQn, reinterpret_cast<uint32_t>(NpuIrq));
    NVIC_ClearPendingIRQ(U55_IRQn);
    NVIC_EnableIRQ(U55_IRQn);

    static tflite::MicroMutableOpResolver<1> resolver;
    if (resolver.AddEthosU() != kTfLiteOk) return Error("Ethos-U operator registration");
    static tflite::MicroInterpreter modelInterpreter(model, resolver, arena, sizeof(arena));
    if (modelInterpreter.AllocateTensors() != kTfLiteOk) return Error("TFLM AllocateTensors");
    const int input[] = {1, asr::kFrames, asr::kFeatures};
    const int output[] = {1, 1, asr::kRows, asr::kClasses};
    if (modelInterpreter.inputs_size() != 1 || modelInterpreter.outputs_size() != 1 ||
        !IsTensor(modelInterpreter.input(0), input, 3, asr::kInputBytes) ||
        !IsTensor(modelInterpreter.output(0), output, 4, asr::kOutputBytes)) {
        return Error("TFLM int8 tensor contract");
    }
    interpreter = &modelInterpreter;
    xprintf("ASR_READY model=0x%x arena_used=%u arena_bytes=%u window_samples=%u\r\n",
            kModelAddress, static_cast<unsigned>(interpreter->arena_used_bytes()), kArenaBytes, asr::kWindow);
    return true;
}

bool RunWindow(const int16_t* pcm, unsigned samples, unsigned pass, unsigned window,
               asr::Ctc& ctc, unsigned first, unsigned end, char* text, unsigned capacity,
               char* debug = nullptr)
{
    const uint32_t start = telemetry::Now();
    auto* input = interpreter->input(0);
    if (!frontend.Compute(pcm, samples, input->params.scale, input->params.zero_point, input->data.int8)) {
        return Error("ASR frontend");
    }
    const uint32_t pre = telemetry::Now();
    telemetry::BeginInvoke(pass);
    if (interpreter->Invoke() != kTfLiteOk) return Error("TFLM Invoke");
    const uint32_t invoke = telemetry::Now();
    const auto* logits = interpreter->output(0)->data.int8;
    ctc.Append(logits, first, end, text, capacity);
    if (debug) {
        asr::Ctc full;
        full.Append(logits, 0, asr::kRows, debug, asr::kRows + 1);
    }
    telemetry::EndWindow(pass, window, start, pre, invoke, telemetry::Now());
    return true;
}

#if ASR_LIVE_MODE
bool RunLive()
{
    constexpr unsigned hopRows = ASR_HOP_SLOTS * capture::kSlotSamples / (2 * asr::kFrameStride);
    static_assert(hopRows * 2 * asr::kFrameStride == ASR_HOP_SLOTS * capture::kSlotSamples, "Integer CTC row hop");
    constexpr unsigned firstEnd = asr::kContext + hopRows;
    static_assert(firstEnd <= asr::kRows - asr::kContext, "Keep reference right context");
    constexpr unsigned windowSlots = (asr::kWindow + capture::kSlotSamples - 1) / capture::kSlotSamples;
    if (!capture::Start()) return Error("PDM or DMA LLI initialization");
    telemetry::Clock();
    xprintf("ASR_READY sample_rate=%u slot_bytes=%u slots=%u hop_samples=%u rms_threshold=%u\r\n",
            asr::kRate, capture::kSlotBytes, capture::kSlots, ASR_HOP_SLOTS * capture::kSlotSamples,
            ASR_RMS_THRESHOLD);

    asr::Ctc ctc;
    uint32_t next = windowSlots;
    unsigned pass = 0, dropped = 0;
    bool initial = true;
    while (capture::Poll()) {
        const uint32_t available = capture::Completed();
        if (static_cast<int32_t>(available - next) < 0) {
            __WFI();
            continue;
        }
        bool gap = false;
        while (available - next >= capture::kSlots - windowSlots) {
            next += ASR_HOP_SLOTS;
            ++dropped;
            gap = true;
        }
        if (gap) {
            ctc.Reset();
            xprintf("ASR_GAP dropped=%u completed_slots=%u\r\n", dropped, available);
        }
        if (!capture::Snapshot(next, snapshot)) {
            next += ASR_HOP_SLOTS;
            ++dropped;
            ctc.Reset();
            xprintf("ASR_GAP dropped=%u completed_slots=%u\r\n", dropped, capture::Completed());
            continue;
        }
        constexpr unsigned strideSamples = ASR_HOP_SLOTS * capture::kSlotSamples;
        const auto level = asr::Measure(snapshot + asr::kWindow - strideSamples, strideSamples);
        const unsigned first = initial ? 0 : asr::kContext;
        initial = false;
        char segment[asr::kRows + 1]{}, full[asr::kRows + 1]{};
        // Measure the newest stride, but gate optional silence on the emitted
        // region as well so right-context lag does not discard trailing speech.
        constexpr unsigned emitStart = asr::kContext * 2 * asr::kFrameStride;
        const auto emitLevel = asr::Measure(snapshot + emitStart, strideSamples);
        const bool silent = ASR_RMS_THRESHOLD != 0 && level.rms < ASR_RMS_THRESHOLD &&
                            emitLevel.rms < ASR_RMS_THRESHOLD && first != 0;
        if (silent) {
            ctc.Reset();
        } else if (!RunWindow(snapshot, asr::kWindow, pass, 0, ctc, first, firstEnd,
                              segment, sizeof(segment), full)) {
            capture::Stop();
            return false;
        }
        xprintf("ASR_LIVE pass=%u end_slot=%u rms=%u peak=%u dc=%d clip=%u dropped=%u silent=%u text=\"%s\" window=\"%s\"\r\n",
                pass, next, level.rms, level.peak, level.dc, level.clip,
                dropped, static_cast<unsigned>(silent), segment, full);
        next += ASR_HOP_SLOTS;
        if (!silent) {
            ++pass;
            if (pass % 4 == 0) telemetry::Summary();
        }
    }
    capture::Stop();
    return false;
}
#else
bool RunFixed()
{
    const auto level = asr::Measure(kClip, kClipSamples);
    constexpr unsigned last = asr::LastWindow(kClipSamples);
    for (unsigned pass = 0; ; ++pass) {
        if (pass % 4 == 0 && pass != 0) telemetry::Clock();
        asr::Ctc ctc;
        char text[(last + 1) * asr::kRows + 1]{};
        for (unsigned window = 0; window <= last; ++window) {
            const unsigned start = window * asr::kHop;
            const unsigned samples = std::min(asr::kWindow, kClipSamples - start);
            const unsigned first = window == 0 ? 0 : asr::kContext;
            const unsigned end = window == last ? asr::kRows : asr::kRows - asr::kContext;
            const unsigned used = std::strlen(text);
            if (!RunWindow(kClip + start, samples, pass, window, ctc, first, end,
                           text + used, sizeof(text) - used)) return false;
        }
        xprintf("ASR_FIXED pass=%u rms=%u peak=%u windows=%u text=\"%s\"\r\n",
                pass, level.rms, level.peak, last + 1, text);
        if (pass % 4 == 3) telemetry::Summary();
        const uint32_t rest = telemetry::Now();
        while (telemetry::Us(telemetry::Now() - rest) < 350000) __WFI();
    }
}
#endif
}  // namespace

// board_init calls pinmux_init before setting up the peripherals. The PDM pin
// selection belongs to capture::Start. ASR needs only the standard console and QSPI.
extern "C" void pinmux_init(void) {}

extern "C" int tflm_yolov8_pose_app(void)
{
    uint32_t wake = 0, wake1 = 0;
    hx_drv_pmu_get_ctrl(PMU_pmu_wakeup_EVT, &wake);
    hx_drv_pmu_get_ctrl(PMU_pmu_wakeup_EVT1, &wake1);
    if (wake != PMU_WAKEUP_NONE || wake1 != PMU_WAKEUPEVENT1_NONE) hx_lib_pm_ctrl_fromPMUtoCPU(nullptr);

    if (hx_lib_spi_eeprom_open(USE_DW_SPI_MST_Q) != 0 ||
        hx_lib_spi_eeprom_enable_XIP(USE_DW_SPI_MST_Q, true, FLASH_QUAD, true) != 0) {
        Error("QSPI flash XIP initialization");
        return -1;
    }
    if (!telemetry::Init()) {
        Error("expected 400 MHz CM55M and Ethos-U55 with SysTick");
        return -1;
    }
    if (!frontend.Init()) {
        Error("CMSIS-DSP frontend initialization");
        return -1;
    }
    if (!InitModel()) return -1;
#if ASR_LIVE_MODE
    return RunLive() ? 0 : -1;
#else
    return RunFixed() ? 0 : -1;
#endif
}
