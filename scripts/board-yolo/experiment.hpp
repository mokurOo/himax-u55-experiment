// SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
// SPDX-License-Identifier: Apache-2.0
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include "WE2_device.h"
#include "WE2_core.h"
#include "hx_drv_scu.h"
#include "hx_drv_spi.h"
#include "xprintf.h"
#include "cisdp_sensor.h"
#include "memory_manage.h"
#include "ethosu_driver.h"
#include "pmu_ethosu.h"
#include "experiment_mode.h"

extern "C" volatile unsigned long g_time_loop;

namespace experiment {
constexpr bool kLive = (EXPERIMENT_MODE == 1 || EXPERIMENT_MODE == 2);
constexpr bool kPreview = (EXPERIMENT_MODE == 2);
#if EXPERIMENT_MODE == 2
static uint8_t* previewPixels = nullptr;
static int previewWidth = 112;
static int previewHeight = 112;
static int previewChannels = 0;
#endif
static uint32_t cpuHz = 0;
static uint32_t lastEnd = 0;
static uint32_t frames = 0;
static bool hasRetrigger = false;
static uint32_t retriggerTick = 0;
static uint32_t currentWaitCycles = 0;

static uint64_t elapsed = 0, waitSum = 0, preSum = 0, invokeSum = 0, postSum = 0;
static uint64_t cpuPreSum = 0, npuSum = 0, cpuPostSum = 0;
static uint32_t invokeMin = UINT32_MAX, invokeMax = 0;

// Ethos-U55 hardware PMU state (4 event counters rotated across 4 groups).
constexpr ethosu_pmu_event_type kPmuGroups[4][4] = {
    {ETHOSU_PMU_NPU_ACTIVE, ETHOSU_PMU_NPU_IDLE,
     ETHOSU_PMU_MAC_ACTIVE, ETHOSU_PMU_MAC_DPU_ACTIVE},
    {ETHOSU_PMU_MAC_STALLED_BY_WD, ETHOSU_PMU_MAC_STALLED_BY_IB,
     ETHOSU_PMU_MAC_STALLED_BY_ACC, ETHOSU_PMU_WD_STALLED_BY_WS},
    {ETHOSU_PMU_AXI0_RD_DATA_BEAT_RECEIVED, ETHOSU_PMU_AXI0_WR_DATA_BEAT_WRITTEN,
     ETHOSU_PMU_AXI0_RD_TRAN_REQ_STALLED, ETHOSU_PMU_AXI0_WR_TRAN_REQ_STALLED},
    {ETHOSU_PMU_AXI1_RD_DATA_BEAT_RECEIVED, ETHOSU_PMU_AXI1_RD_TRAN_REQ_STALLED,
     ETHOSU_PMU_AXI_LATENCY_64, ETHOSU_PMU_AXI_LATENCY_256},
};

static uint32_t activePmuGroup = 0;
static uint32_t axiMode = 0;
static uint32_t npuCalls = 0;
static uint32_t npuFirstStart = 0;
static uint32_t npuCurrentStart = 0;
static uint32_t npuLastEnd = 0;
static uint32_t npuWallCycles = 0;
static uint64_t npuCcntr = 0;
static uint64_t npuPmu[4] = {};

static uint32_t batchPmuSamples[4] = {};
static uint64_t batchPmuCcntr[4] = {};
static uint64_t batchPmuEvents[4][4] = {};

// SysTick keeps elapsed time across the Ethos-U driver's WFE wait. Sample
// the SDK overflow counter atomically and account for a pending rollover.
inline uint32_t Now()
{
    const uint32_t mask = __get_PRIMASK();
    __disable_irq();
    uint32_t loops = g_time_loop;
    const uint32_t pending = SCB->ICSR & SCB_ICSR_PENDSTSET_Msk;
    uint32_t value = SysTick->VAL;
    const uint32_t pendingAfter = SCB->ICSR & SCB_ICSR_PENDSTSET_Msk;
    if (pendingAfter) {
        ++loops;
        if (!pending) value = SysTick->VAL;
    }
    const uint32_t result = loops * (SysTick->LOAD + 1U) + SysTick->LOAD - value;
    __set_PRIMASK(mask);
    return result;
}
inline uint32_t Microseconds(uint64_t cycles) { return static_cast<uint32_t>(cycles * 1000000ULL / cpuHz); }
inline uint32_t GetCpuHz() { return cpuHz; }

inline bool ShouldReportDetection() { return kPreview || (!kLive && frames == 0); }

inline void MarkRetrigger()
{
    hasRetrigger = true;
    retriggerTick = Now();
}

inline void MarkFrameReady()
{
    currentWaitCycles = hasRetrigger ? static_cast<uint32_t>(Now() - retriggerTick) : 0U;
}

inline void SetPmuGroup(uint32_t group) { activePmuGroup = group & 3U; }
inline void SetAxiMode(uint32_t mode) { axiMode = mode ? 1U : 0U; }

// Unrolled 32-bit word copy: Newlib-nano memcpy uses byte loads (~2 MB/s on QSPI XIP),
// whereas 32-bit loads reach ~26.2 MB/s.
inline void CopyWords32(void* destination, const void* source, size_t bytes)
{
    auto* dst = reinterpret_cast<uint32_t*>(destination);
    const auto* src = reinterpret_cast<const uint32_t*>(source);
    const size_t words = bytes / 4;
    size_t i = 0;
    for (; i + 7 < words; i += 8) {
        dst[i + 0] = src[i + 0];
        dst[i + 1] = src[i + 1];
        dst[i + 2] = src[i + 2];
        dst[i + 3] = src[i + 3];
        dst[i + 4] = src[i + 4];
        dst[i + 5] = src[i + 5];
        dst[i + 6] = src[i + 6];
        dst[i + 7] = src[i + 7];
    }
    for (; i < words; ++i) {
        dst[i] = src[i];
    }
    auto* dstB = reinterpret_cast<uint8_t*>(dst + words);
    const auto* srcB = reinterpret_cast<const uint8_t*>(src + words);
    for (size_t rem = 0; rem < (bytes & 3U); ++rem) {
        dstB[rem] = srcB[rem];
    }
}

inline void BeginInvoke()
{
#if EXPERIMENT_MODE == 1
    if (frames >= 3) {
        activePmuGroup = ((frames - 3U) / 25U) & 3U;
    } else {
        activePmuGroup = 0;
    }
#endif
    npuCalls = 0;
    npuFirstStart = 0;
    npuCurrentStart = 0;
    npuLastEnd = 0;
    npuWallCycles = 0;
    npuCcntr = 0;
    for (int i = 0; i < 4; ++i) npuPmu[i] = 0;
}

inline uint32_t QueryQspiSckHz()
{
    uint32_t qspiSckHz = 0;
    if (DEV_SPI* qspi = hx_drv_spi_mst_get_dev(USE_DW_SPI_MST_Q)) {
        qspi->spi_control(SPI_CMD_MST_GET_CURRENT_FREQ,
                          reinterpret_cast<SPI_CTRL_PARAM>(&qspiSckHz));
    }
    return qspiSckHz;
}

inline bool Init()
{
    uint32_t npuHz = 0, qspiHz = 0;
    hx_drv_scu_get_freq(SCU_CLK_FREQ_TYPE_HSC_CM55M, &cpuHz);
    hx_drv_scu_get_freq(SCU_CLK_FREQ_TYPE_HSC_U55, &npuHz);
    hx_drv_scu_get_freq(SCU_CLK_FREQ_TYPE_HSC_QSPI_CLK, &qspiHz);
    const uint32_t qspiSckHz = QueryQspiSckHz();
    if (!cpuHz || (SysTick->CTRL & 5U) != 5U) {
        xprintf("WE2_ERROR unavailable SysTick or CPU clock\r\n");
        return false;
    }
#if EXPERIMENT_MODE == 2
    previewPixels = reinterpret_cast<uint8_t*>(mm_reserve_align(112 * 112 * 3, 32));
    if (!previewPixels) {
        xprintf("WE2_ERROR cannot reserve preview SRAM\r\n");
        return false;
    }
#endif
    xprintf("WE2_CLOCK cpu_hz=%u npu_hz=%u qspi_hz=%u qspi_sck_hz=%u mode=%u\r\n",
            cpuHz, npuHz, qspiHz, qspiSckHz, EXPERIMENT_MODE);
    return true;
}

// The SDK camera buffer is planar B, G, R. Use a centered aspect-matched crop and
// bilinear sampling, then RGB NCHW or grayscale NHWC as required by each model.
inline bool FillCamera(void* destination, int outW, int outH, bool gray)
{
    const int width = app_get_raw_width(), height = app_get_raw_height();
    if (width <= 0 || height <= 0 || app_get_raw_channels() != 3 || !app_get_raw_addr()) {
        xprintf("WE2_ERROR camera input contract\r\n");
        return false;
    }
    const auto* raw = reinterpret_cast<const uint8_t*>(app_get_raw_addr());
    const int plane = width * height;
    int cropW = width;
    int cropH = width * outH / outW;
    if (cropH > height) {
        cropH = height;
        cropW = height * outW / outH;
    }
    const int cropX = (width - cropW) / 2, cropY = (height - cropH) / 2;
    hx_InvalidateDCache_by_Addr((volatile void*)raw, plane * 3);
    for (int y = 0; y < outH; ++y) {
        const float sy = std::max(0.0F, (y + 0.5F) * cropH / outH - 0.5F);
        const int y0 = static_cast<int>(sy), y1 = std::min(y0 + 1, cropH - 1);
        const float fy = sy - y0;
        for (int x = 0; x < outW; ++x) {
            const float sx = std::max(0.0F, (x + 0.5F) * cropW / outW - 0.5F);
            const int x0 = static_cast<int>(sx), x1 = std::min(x0 + 1, cropW - 1);
            const float fx = sx - x0;
            float rgb[3];
            for (int c = 0; c < 3; ++c) {
                const auto* channel = raw + (2 - c) * plane;
                const float top = channel[(cropY + y0) * width + cropX + x0] * (1 - fx) +
                                  channel[(cropY + y0) * width + cropX + x1] * fx;
                const float bottom = channel[(cropY + y1) * width + cropX + x0] * (1 - fx) +
                                     channel[(cropY + y1) * width + cropX + x1] * fx;
                rgb[c] = top * (1 - fy) + bottom * fy;
            }
            const int pixel = y * outW + x;
            if (gray) {
                const int value = static_cast<int>(std::round(0.299F * rgb[0] + 0.587F * rgb[1] + 0.114F * rgb[2]));
                static_cast<int8_t*>(destination)[pixel] = value - 128;
            } else {
                for (int c = 0; c < 3; ++c) static_cast<float*>(destination)[c * outW * outH + pixel] = rgb[c] / 255.0F;
            }
        }
    }
    return true;
}

inline void BeginFrame(const char* model, int inW, int inH)
{
    if (kPreview) xprintf("WE2_FRAME model=%s width=%d height=%d sequence=%u\r\n", model, inW, inH, frames);
}

// TFLM can reuse the input allocation during Invoke. Keep a preview-only
// thumbnail before execution, then transmit that immutable copy afterward.
inline void SnapshotInput(const void* input, int inW, int inH, bool gray)
{
#if EXPERIMENT_MODE == 2
    previewWidth = (inW == inH) ? 112 : 120;
    previewHeight = (inW == inH) ? 112 : 100;
    previewChannels = gray ? 1 : 3;
    const int total = previewWidth * previewHeight * previewChannels;
    for (int i = 0; i < total; ++i) {
        const int pixel = i / previewChannels;
        const int py = pixel / previewWidth;
        const int px = pixel % previewWidth;
        const int sy = py * inH / previewHeight;
        const int sx = px * inW / previewWidth;
        const int source = sy * inW + sx;
        const int byte = gray ? static_cast<const int8_t*>(input)[source] + 128 :
            static_cast<int>(std::round(static_cast<const float*>(input)[(i % previewChannels) * inW * inH + source] * 255.0F));
        previewPixels[i] = std::max(0, std::min(255, byte));
    }
#endif
}

inline void SendImage()
{
#if EXPERIMENT_MODE == 2
    constexpr char alphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    const int bytes = previewWidth * previewHeight * previewChannels;
    uint32_t checksum = 2166136261U;
    for (int i = 0; i < bytes; ++i) checksum = (checksum ^ previewPixels[i]) * 16777619U;
    xprintf("WE2_IMAGE_BEGIN width=%d height=%d channels=%d bytes=%d checksum=%u\r\n",
            previewWidth, previewHeight, previewChannels, bytes, checksum);
    // Short independently addressed lines bound packet size and allow the host
    // to detect a missing/reordered chunk before accepting an image.
    for (int offset = 0; offset < bytes; offset += 384) {
        const int count = std::min(384, bytes - offset);
        char encoded[513];
        int written = 0;
        for (int i = 0; i < count; i += 3) {
            const int remaining = count - i;
            const uint32_t value = (uint32_t(previewPixels[offset + i]) << 16) |
                (remaining > 1 ? uint32_t(previewPixels[offset + i + 1]) << 8 : 0) |
                (remaining > 2 ? previewPixels[offset + i + 2] : 0);
            encoded[written++] = alphabet[(value >> 18) & 63];
            encoded[written++] = alphabet[(value >> 12) & 63];
            encoded[written++] = remaining > 1 ? alphabet[(value >> 6) & 63] : '=';
            encoded[written++] = remaining > 2 ? alphabet[value & 63] : '=';
        }
        encoded[written] = 0;
        xprintf("WE2_IMAGE_DATA offset=%d data=%s\r\n", offset, encoded);
    }
    xprintf("WE2_IMAGE_END\r\n");
#endif
}

inline void FinishFrame(uint32_t start, uint32_t afterPre, uint32_t afterInvoke, uint32_t afterPost,
                        const void* /*input*/, int /*inW*/, int /*inH*/, bool /*gray*/)
{
    const uint32_t invoke = afterInvoke - afterPre;
    const uint32_t npu = npuCalls ? npuWallCycles : 0U;
    const uint32_t cpuPre = npuCalls ? static_cast<uint32_t>(npuFirstStart - afterPre) : invoke;
    const uint32_t cpuPost = npuCalls ? static_cast<uint32_t>(invoke - cpuPre - npu) : 0U;

    if (!kLive) {
        xprintf("WE2_SINGLE pass=%u axi_mode=%u pre_us=%u invoke_us=%u cpu_pre_us=%u npu_us=%u cpu_post_us=%u post_us=%u npu_calls=%u\r\n",
                frames, axiMode, Microseconds(afterPre - start), Microseconds(invoke),
                Microseconds(cpuPre), Microseconds(npu), Microseconds(cpuPost),
                Microseconds(afterPost - afterInvoke), npuCalls);
        xprintf("WE2_PMU group=%u axi_mode=%u samples=1 ccntr_mean=%u c0_mean=%u c1_mean=%u c2_mean=%u c3_mean=%u\r\n",
                activePmuGroup, axiMode, static_cast<uint32_t>(npuCcntr),
                static_cast<uint32_t>(npuPmu[0]), static_cast<uint32_t>(npuPmu[1]),
                static_cast<uint32_t>(npuPmu[2]), static_cast<uint32_t>(npuPmu[3]));
    }
    if (frames == 0) {
        xprintf("WE2_COLD invoke_us=%u cpu_pre_us=%u npu_us=%u cpu_post_us=%u\r\n",
                Microseconds(invoke), Microseconds(cpuPre), Microseconds(npu), Microseconds(cpuPost));
    }
    if (kPreview) {
        SendImage();
        xprintf("WE2_END pre_us=%u invoke_us=%u cpu_pre_us=%u npu_us=%u cpu_post_us=%u post_us=%u wait_us=%u\r\n",
                Microseconds(afterPre - start), Microseconds(invoke),
                Microseconds(cpuPre), Microseconds(npu), Microseconds(cpuPost),
                Microseconds(afterPost - afterInvoke), Microseconds(currentWaitCycles));
    }
    // Three warm-up frames. Batch boundaries include capture and application
    // processing, and start after the previous summary's UART transmission.
    if (frames >= 3 && EXPERIMENT_MODE == 1) {
        elapsed += static_cast<uint32_t>(afterPost - lastEnd);
        waitSum += currentWaitCycles;
        preSum += static_cast<uint32_t>(afterPre - start);
        invokeSum += invoke;
        cpuPreSum += cpuPre;
        npuSum += npu;
        cpuPostSum += cpuPost;
        postSum += static_cast<uint32_t>(afterPost - afterInvoke);
        invokeMin = std::min(invokeMin, invoke);
        invokeMax = std::max(invokeMax, invoke);

        ++batchPmuSamples[activePmuGroup];
        batchPmuCcntr[activePmuGroup] += npuCcntr;
        for (int i = 0; i < 4; ++i) batchPmuEvents[activePmuGroup][i] += npuPmu[i];

        if ((frames - 2) % 100 == 0) {
            const uint32_t fpsMilli = elapsed ? static_cast<uint32_t>(100000ULL * cpuHz / elapsed) : 0U;
            xprintf("WE2_PERF samples=100 wait_mean_us=%u pre_mean_us=%u invoke_mean_us=%u invoke_min_us=%u invoke_max_us=%u cpu_pre_mean_us=%u npu_mean_us=%u cpu_post_mean_us=%u post_mean_us=%u pipeline_millifps=%u\r\n",
                    Microseconds(waitSum / 100), Microseconds(preSum / 100), Microseconds(invokeSum / 100),
                    Microseconds(invokeMin), Microseconds(invokeMax),
                    Microseconds(cpuPreSum / 100), Microseconds(npuSum / 100), Microseconds(cpuPostSum / 100),
                    Microseconds(postSum / 100), fpsMilli);
            for (int g = 0; g < 4; ++g) {
                const uint32_t n = batchPmuSamples[g] ? batchPmuSamples[g] : 1U;
                xprintf("WE2_PMU group=%d axi_mode=%u samples=%u ccntr_mean=%u c0_mean=%u c1_mean=%u c2_mean=%u c3_mean=%u\r\n",
                        g, axiMode, batchPmuSamples[g],
                        static_cast<uint32_t>(batchPmuCcntr[g] / n),
                        static_cast<uint32_t>(batchPmuEvents[g][0] / n),
                        static_cast<uint32_t>(batchPmuEvents[g][1] / n),
                        static_cast<uint32_t>(batchPmuEvents[g][2] / n),
                        static_cast<uint32_t>(batchPmuEvents[g][3] / n));
                batchPmuSamples[g] = 0;
                batchPmuCcntr[g] = 0;
                for (int i = 0; i < 4; ++i) batchPmuEvents[g][i] = 0;
            }
            elapsed = waitSum = preSum = invokeSum = cpuPreSum = npuSum = cpuPostSum = postSum = 0;
            invokeMin = UINT32_MAX;
            invokeMax = 0;
        }
    }
    ++frames;
    // For preview this excludes image transmission from the period accumulator.
    // Preview FPS is measured on the host. Performance mode has no image writes.
    lastEnd = afterPost;
    if (kPreview || (frames > 3 && (frames - 3) % 100 == 0)) lastEnd = Now();
}
}  // namespace experiment

#if EXPERIMENT_MODE != 3
extern "C" void ethosu_inference_begin(struct ethosu_driver* drv, void* /*user_arg*/)
{
    const uint32_t t = experiment::Now();
    if (experiment::npuCalls == 0) {
        experiment::npuFirstStart = t;
    }
    experiment::npuCurrentStart = t;
    volatile uint32_t* qcfgReg = reinterpret_cast<volatile uint32_t*>(BASE_ADDR_APB_U55_CTRL_ALIAS + 0x001CU);
    volatile uint32_t* rcfgReg = reinterpret_cast<volatile uint32_t*>(BASE_ADDR_APB_U55_CTRL_ALIAS + 0x003CU);
    if (experiment::axiMode == 1U) {
        *qcfgReg = 0U;
        *rcfgReg = (*rcfgReg & ~0x3U);
    } else {
        *qcfgReg = 2U;
        *rcfgReg = (*rcfgReg & ~0x3U) | 3U;
    }
    __DSB();
    ETHOSU_PMU_Enable(drv);
    ETHOSU_PMU_CYCCNT_Reset(drv);
    ETHOSU_PMU_EVCNTR_ALL_Reset(drv);
    for (uint32_t i = 0; i < 4; ++i) {
        ETHOSU_PMU_Set_EVTYPER(drv, i, experiment::kPmuGroups[experiment::activePmuGroup][i]);
    }
    ETHOSU_PMU_CNTR_Enable(drv, ETHOSU_PMU_CCNT_Msk | ETHOSU_PMU_CNT1_Msk |
                                    ETHOSU_PMU_CNT2_Msk | ETHOSU_PMU_CNT3_Msk |
                                    ETHOSU_PMU_CNT4_Msk);
}

extern "C" void ethosu_inference_end(struct ethosu_driver* drv, void* /*user_arg*/)
{
    const uint32_t t = experiment::Now();
    experiment::npuLastEnd = t;
    experiment::npuWallCycles += static_cast<uint32_t>(t - experiment::npuCurrentStart);
    ++experiment::npuCalls;
    ETHOSU_PMU_CNTR_Disable(drv, ETHOSU_PMU_CCNT_Msk | ETHOSU_PMU_CNT1_Msk |
                                     ETHOSU_PMU_CNT2_Msk | ETHOSU_PMU_CNT3_Msk |
                                     ETHOSU_PMU_CNT4_Msk);
    experiment::npuCcntr += ETHOSU_PMU_Get_CCNTR(drv);
    for (uint32_t i = 0; i < 4; ++i) {
        experiment::npuPmu[i] += ETHOSU_PMU_Get_EVCNTR(drv, i);
    }
    ETHOSU_PMU_Disable(drv);
}
#endif

extern "C" void experiment_set_pmu_group(uint32_t group)
{
    experiment::SetPmuGroup(group);
}

extern "C" void experiment_set_axi_mode(uint32_t mode)
{
    experiment::SetAxiMode(mode);
}

extern "C" void experiment_mark_frame_ready(void)
{
    experiment::MarkFrameReady();
}

extern "C" void experiment_mark_retrigger(void)
{
    experiment::MarkRetrigger();
}
