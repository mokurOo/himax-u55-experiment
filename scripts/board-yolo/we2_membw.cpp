// SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
// SPDX-License-Identifier: Apache-2.0
#include <cstdint>
#include <cstring>

#include "cvapp_yolov8_pose.h"
#include "experiment.hpp"
#include "WE2_device.h"
#include "WE2_core.h"
#include "WE2_device_addr.h"
#include "hx_drv_scu.h"
#include "memory_manage.h"
#include "xprintf.h"

namespace {
constexpr size_t kDtcmBytes = 8192;
constexpr size_t kSramBytes = 512 * 1024;
constexpr size_t kFlash1MBytes = 1024 * 1024;
constexpr size_t kFlash512KBytes = 512 * 1024;
constexpr size_t kFlash384KBytes = 384 * 1024;
constexpr uint32_t kFlashTestAddr = BASE_ADDR_FLASH1_R_ALIAS + 0x3BB000;

alignas(32) uint8_t dtcmSrc[kDtcmBytes];
alignas(32) uint8_t dtcmDst[kDtcmBytes];

uint8_t* sramA = nullptr;
uint8_t* sramB = nullptr;
uint32_t cpuHz = 0;

uint32_t SeqRead32(const volatile uint32_t* ptr, size_t bytes)
{
    const size_t words = bytes / 4;
    uint32_t s0 = 0, s1 = 0, s2 = 0, s3 = 0;
    uint32_t s4 = 0, s5 = 0, s6 = 0, s7 = 0;
    for (size_t i = 0; i + 7 < words; i += 8) {
        s0 += ptr[i + 0];
        s1 += ptr[i + 1];
        s2 += ptr[i + 2];
        s3 += ptr[i + 3];
        s4 += ptr[i + 4];
        s5 += ptr[i + 5];
        s6 += ptr[i + 6];
        s7 += ptr[i + 7];
    }
    uint32_t acc = s0 ^ s1 ^ s2 ^ s3 ^ s4 ^ s5 ^ s6 ^ s7;
    asm volatile("" : "+r"(acc));
    return acc;
}

void SeqWrite32(volatile uint32_t* ptr, size_t bytes, uint32_t seed)
{
    const size_t words = bytes / 4;
    for (size_t i = 0; i + 7 < words; i += 8) {
        ptr[i + 0] = seed + 0U;
        ptr[i + 1] = seed + 1U;
        ptr[i + 2] = seed + 2U;
        ptr[i + 3] = seed + 3U;
        ptr[i + 4] = seed + 4U;
        ptr[i + 5] = seed + 5U;
        ptr[i + 6] = seed + 6U;
        ptr[i + 7] = seed + 7U;
        seed += 8U;
    }
    asm volatile("" : "+r"(seed) :: "memory");
}

uint32_t StridedRead32(const volatile uint32_t* ptr, size_t bytes, size_t strideBytes, uint32_t* opsOut)
{
    const size_t stepWords = strideBytes / 4;
    const size_t words = bytes / 4;
    uint32_t acc = 0;
    uint32_t ops = 0;
    for (size_t i = 0; i < words; i += stepWords) {
        acc += ptr[i];
        ++ops;
    }
    asm volatile("" : "+r"(acc));
    *opsOut = ops;
    return acc;
}

void CopyWords32(uint32_t* dst, const uint32_t* src, size_t bytes)
{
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
    asm volatile("" :: "r"(dst) : "memory");
}

void ReportMetric(const char* name, uint32_t bytes, uint64_t cycles, uint32_t ops)
{
    const uint32_t us = experiment::Microseconds(cycles);
    const uint32_t mbpsX100 = (cycles && cpuHz)
        ? static_cast<uint32_t>((static_cast<uint64_t>(bytes) * cpuHz * 100ULL) / (cycles * 1000000ULL))
        : 0U;
    const uint64_t cycPerOpX100U64 = ops ? (cycles * 100ULL) / ops : 0ULL;
    const uint32_t cycPerOpX100 = cycPerOpX100U64 > UINT32_MAX ? UINT32_MAX : static_cast<uint32_t>(cycPerOpX100U64);
    const uint64_t nsPerOpX10U64 = (ops && cpuHz)
        ? (cycles * 10000000000ULL) / (static_cast<uint64_t>(ops) * cpuHz)
        : 0ULL;
    const uint32_t nsPerOpX10 = nsPerOpX10U64 > UINT32_MAX ? UINT32_MAX : static_cast<uint32_t>(nsPerOpX10U64);
    xprintf("WE2_MEMBW name=%s bytes=%u us=%u mbps_x100=%u ops=%u cyc_per_op_x100=%u ns_per_op_x10=%u\r\n",
            name, bytes, us, mbpsX100, ops, cycPerOpX100, nsPerOpX10);
}

uint32_t RunPtrChase(uint32_t* buf, size_t bytes, size_t strideBytes, uint32_t* opsOut)
{
    const size_t count = bytes / strideBytes;
    const size_t strideWords = strideBytes / 4;
    // Coprime step across power-of-two count visits every 64 B cache line once.
    for (size_t i = 0; i < count; ++i) {
        const size_t next = (i + 1021U) % count;
        buf[i * strideWords] = static_cast<uint32_t>(next * strideWords);
    }
    hx_CleanInvalidateDCache_by_Addr(buf, static_cast<int32_t>(bytes));
    __DSB();
    const uint32_t hops = static_cast<uint32_t>(count);
    uint32_t idx = 0;
    const uint32_t t0 = experiment::Now();
    for (uint32_t k = 0; k < hops; ++k) {
        idx = buf[idx];
    }
    const uint32_t t1 = experiment::Now();
    asm volatile("" : "+r"(idx));
    *opsOut = hops;
    return static_cast<uint32_t>(t1 - t0);
}
}  // namespace

int cv_yolov8_pose_init(bool, bool, uint32_t)
{
    if (!experiment::Init()) {
        return -1;
    }
    cpuHz = experiment::GetCpuHz();
    uint32_t npuHz = 0, qspiClkHz = 0;
    hx_drv_scu_get_freq(SCU_CLK_FREQ_TYPE_HSC_U55, &npuHz);
    hx_drv_scu_get_freq(SCU_CLK_FREQ_TYPE_HSC_QSPI_CLK, &qspiClkHz);
    const uint32_t qspiSckHz = experiment::QueryQspiSckHz();

    sramA = reinterpret_cast<uint8_t*>(mm_reserve_align(kSramBytes, 32));
    sramB = reinterpret_cast<uint8_t*>(mm_reserve_align(kSramBytes, 32));
    if (!sramA || !sramB) {
        xprintf("WE2_MEMBW_ERROR cannot reserve 1024 KiB SRAM buffers\r\n");
        return -1;
    }
    for (size_t i = 0; i < kDtcmBytes; ++i) {
        dtcmSrc[i] = static_cast<uint8_t>(i & 0xFFU);
    }
    for (size_t i = 0; i < kSramBytes; ++i) {
        sramA[i] = static_cast<uint8_t>((i * 3U) & 0xFFU);
    }
    hx_CleanDCache_by_Addr(sramA, static_cast<int32_t>(kSramBytes));
    xprintf("WE2_MEMBW_CLOCK cpu_hz=%u npu_hz=%u qspi_hz=%u qspi_sck_hz=%u sram_a=0x%x sram_b=0x%x flash_addr=0x%x\r\n",
            cpuHz, npuHz, qspiClkHz, qspiSckHz,
            static_cast<unsigned>(reinterpret_cast<uintptr_t>(sramA)),
            static_cast<unsigned>(reinterpret_cast<uintptr_t>(sramB)),
            static_cast<unsigned>(kFlashTestAddr));
    return 0;
}

int cv_yolov8_pose_run(struct_yolov8_pose_algoResult*)
{
    constexpr int kIters = 5;
    volatile uint32_t sink = 0;

    // 1. DTCM (0x30000000, zero-wait TCM)
    {
        uint64_t totalCyc = 0;
        for (int it = 0; it < kIters; ++it) {
            const uint32_t t0 = experiment::Now();
            sink ^= SeqRead32(reinterpret_cast<const volatile uint32_t*>(dtcmSrc), kDtcmBytes);
            totalCyc += static_cast<uint32_t>(experiment::Now() - t0);
        }
        ReportMetric("dtcm_seq_read_8k", static_cast<uint32_t>(kDtcmBytes * kIters), totalCyc, static_cast<uint32_t>((kDtcmBytes / 4U) * kIters));
    }
    {
        uint64_t totalCyc = 0;
        for (int it = 0; it < kIters; ++it) {
            const uint32_t t0 = experiment::Now();
            SeqWrite32(reinterpret_cast<volatile uint32_t*>(dtcmDst), kDtcmBytes, static_cast<uint32_t>(it));
            totalCyc += static_cast<uint32_t>(experiment::Now() - t0);
        }
        ReportMetric("dtcm_seq_write_8k", static_cast<uint32_t>(kDtcmBytes * kIters), totalCyc, static_cast<uint32_t>((kDtcmBytes / 4U) * kIters));
    }
    {
        uint64_t totalCyc = 0;
        for (int it = 0; it < kIters; ++it) {
            const uint32_t t0 = experiment::Now();
            std::memcpy(dtcmDst, dtcmSrc, kDtcmBytes);
            __DSB();
            totalCyc += static_cast<uint32_t>(experiment::Now() - t0);
        }
        ReportMetric("dtcm_memcpy_8k", static_cast<uint32_t>(kDtcmBytes * kIters), totalCyc, static_cast<uint32_t>(kIters));
    }

    // 2. L1 DCache warm hit in SRAM (16 KiB <= 32 KiB L1 DCache)
    {
        constexpr size_t kWarmBytes = 16384;
        sink ^= SeqRead32(reinterpret_cast<const volatile uint32_t*>(sramA), kWarmBytes);
        uint64_t totalCyc = 0;
        for (int it = 0; it < kIters; ++it) {
            const uint32_t t0 = experiment::Now();
            sink ^= SeqRead32(reinterpret_cast<const volatile uint32_t*>(sramA), kWarmBytes);
            totalCyc += static_cast<uint32_t>(experiment::Now() - t0);
        }
        ReportMetric("sram_l1_warm_read_16k", static_cast<uint32_t>(kWarmBytes * kIters), totalCyc, static_cast<uint32_t>((kWarmBytes / 4U) * kIters));
    }

    // 3. SRAM cold sequential read / write / memcpy (512 KiB)
    {
        uint64_t totalCyc = 0;
        for (int it = 0; it < 3; ++it) {
            hx_InvalidateDCache_by_Addr(sramA, static_cast<int32_t>(kSramBytes));
            __DSB();
            const uint32_t t0 = experiment::Now();
            sink ^= SeqRead32(reinterpret_cast<const volatile uint32_t*>(sramA), kSramBytes);
            totalCyc += static_cast<uint32_t>(experiment::Now() - t0);
        }
        ReportMetric("sram_cold_seq_read_512k", static_cast<uint32_t>(kSramBytes * 3U), totalCyc, static_cast<uint32_t>((kSramBytes / 4U) * 3U));
    }
    {
        uint64_t totalCyc = 0;
        for (int it = 0; it < 3; ++it) {
            const uint32_t t0 = experiment::Now();
            SeqWrite32(reinterpret_cast<volatile uint32_t*>(sramB), kSramBytes, static_cast<uint32_t>(it));
            hx_CleanDCache_by_Addr(sramB, static_cast<int32_t>(kSramBytes));
            __DSB();
            totalCyc += static_cast<uint32_t>(experiment::Now() - t0);
        }
        ReportMetric("sram_cold_seq_write_512k", static_cast<uint32_t>(kSramBytes * 3U), totalCyc, static_cast<uint32_t>((kSramBytes / 4U) * 3U));
    }
    {
        uint64_t totalCyc = 0;
        for (int it = 0; it < 3; ++it) {
            hx_InvalidateDCache_by_Addr(sramA, static_cast<int32_t>(kSramBytes));
            __DSB();
            const uint32_t t0 = experiment::Now();
            std::memcpy(sramB, sramA, kSramBytes);
            hx_CleanDCache_by_Addr(sramB, static_cast<int32_t>(kSramBytes));
            __DSB();
            totalCyc += static_cast<uint32_t>(experiment::Now() - t0);
        }
        ReportMetric("sram_cold_memcpy_512k", static_cast<uint32_t>(kSramBytes * 3U), totalCyc, 3U);
    }
    {
        uint64_t totalCyc = 0;
        for (int it = 0; it < 3; ++it) {
            hx_InvalidateDCache_by_Addr(sramA, static_cast<int32_t>(kSramBytes));
            __DSB();
            const uint32_t t0 = experiment::Now();
            CopyWords32(reinterpret_cast<uint32_t*>(sramB), reinterpret_cast<const uint32_t*>(sramA), kSramBytes);
            hx_CleanDCache_by_Addr(sramB, static_cast<int32_t>(kSramBytes));
            __DSB();
            totalCyc += static_cast<uint32_t>(experiment::Now() - t0);
        }
        ReportMetric("sram_cold_copy32_512k", static_cast<uint32_t>(kSramBytes * 3U), totalCyc, 3U);
    }
    {
        uint32_t hops = 0;
        const uint32_t cyc = RunPtrChase(reinterpret_cast<uint32_t*>(sramB), kSramBytes, 64, &hops);
        ReportMetric("sram_rand_ptrchase_512k_64b", hops * 4U, cyc, hops);
    }

    // 4. QSPI Flash XIP cold sequential read / Flash->SRAM load / strided latency
    const auto* flashPtr = reinterpret_cast<const volatile uint32_t*>(kFlashTestAddr);
    const auto* flashBytes = reinterpret_cast<const void*>(kFlashTestAddr);
    {
        uint64_t totalCyc = 0;
        for (int it = 0; it < 3; ++it) {
            hx_InvalidateDCache_by_Addr(const_cast<void*>(flashBytes), static_cast<int32_t>(kFlash512KBytes));
            __DSB();
            const uint32_t t0 = experiment::Now();
            sink ^= SeqRead32(flashPtr, kFlash512KBytes);
            totalCyc += static_cast<uint32_t>(experiment::Now() - t0);
        }
        ReportMetric("flash_xip_cold_seq_read_512k", static_cast<uint32_t>(kFlash512KBytes * 3U), totalCyc, static_cast<uint32_t>((kFlash512KBytes / 4U) * 3U));
    }
    {
        uint64_t totalCyc = 0;
        for (int it = 0; it < 2; ++it) {
            hx_InvalidateDCache_by_Addr(const_cast<void*>(flashBytes), static_cast<int32_t>(kFlash1MBytes));
            __DSB();
            const uint32_t t0 = experiment::Now();
            sink ^= SeqRead32(flashPtr, kFlash1MBytes);
            totalCyc += static_cast<uint32_t>(experiment::Now() - t0);
        }
        ReportMetric("flash_xip_cold_seq_read_1m", static_cast<uint32_t>(kFlash1MBytes * 2U), totalCyc, static_cast<uint32_t>((kFlash1MBytes / 4U) * 2U));
    }
    {
        uint64_t totalCyc = 0;
        for (int it = 0; it < 3; ++it) {
            hx_InvalidateDCache_by_Addr(const_cast<void*>(flashBytes), static_cast<int32_t>(kFlash384KBytes));
            __DSB();
            const uint32_t t0 = experiment::Now();
            std::memcpy(sramA, flashBytes, kFlash384KBytes);
            hx_CleanDCache_by_Addr(sramA, static_cast<int32_t>(kFlash384KBytes));
            __DSB();
            totalCyc += static_cast<uint32_t>(experiment::Now() - t0);
        }
        ReportMetric("flash_to_sram_memcpy_384k", static_cast<uint32_t>(kFlash384KBytes * 3U), totalCyc, 3U);
    }
    {
        uint64_t totalCyc = 0;
        for (int it = 0; it < 3; ++it) {
            hx_InvalidateDCache_by_Addr(const_cast<void*>(flashBytes), static_cast<int32_t>(kFlash512KBytes));
            __DSB();
            const uint32_t t0 = experiment::Now();
            std::memcpy(sramA, flashBytes, kFlash512KBytes);
            hx_CleanDCache_by_Addr(sramA, static_cast<int32_t>(kFlash512KBytes));
            __DSB();
            totalCyc += static_cast<uint32_t>(experiment::Now() - t0);
        }
        ReportMetric("flash_to_sram_memcpy_512k", static_cast<uint32_t>(kFlash512KBytes * 3U), totalCyc, 3U);
    }
    {
        uint64_t totalCyc = 0;
        for (int it = 0; it < 3; ++it) {
            hx_InvalidateDCache_by_Addr(const_cast<void*>(flashBytes), static_cast<int32_t>(kFlash384KBytes));
            __DSB();
            const uint32_t t0 = experiment::Now();
            CopyWords32(reinterpret_cast<uint32_t*>(sramA), reinterpret_cast<const uint32_t*>(flashBytes), kFlash384KBytes);
            hx_CleanDCache_by_Addr(sramA, static_cast<int32_t>(kFlash384KBytes));
            __DSB();
            totalCyc += static_cast<uint32_t>(experiment::Now() - t0);
        }
        ReportMetric("flash_to_sram_copy32_384k", static_cast<uint32_t>(kFlash384KBytes * 3U), totalCyc, 3U);
    }
    {
        uint64_t totalCyc = 0;
        for (int it = 0; it < 3; ++it) {
            hx_InvalidateDCache_by_Addr(const_cast<void*>(flashBytes), static_cast<int32_t>(kFlash512KBytes));
            __DSB();
            const uint32_t t0 = experiment::Now();
            CopyWords32(reinterpret_cast<uint32_t*>(sramA), reinterpret_cast<const uint32_t*>(flashBytes), kFlash512KBytes);
            hx_CleanDCache_by_Addr(sramA, static_cast<int32_t>(kFlash512KBytes));
            __DSB();
            totalCyc += static_cast<uint32_t>(experiment::Now() - t0);
        }
        ReportMetric("flash_to_sram_copy32_512k", static_cast<uint32_t>(kFlash512KBytes * 3U), totalCyc, 3U);
    }
    {
        uint32_t ops = 0;
        hx_InvalidateDCache_by_Addr(const_cast<void*>(flashBytes), static_cast<int32_t>(kFlash512KBytes));
        __DSB();
        const uint32_t t0 = experiment::Now();
        sink ^= StridedRead32(flashPtr, kFlash512KBytes, 64, &ops);
        const uint32_t cyc = static_cast<uint32_t>(experiment::Now() - t0);
        ReportMetric("flash_xip_stride64_read_512k", ops * 4U, cyc, ops);
    }
    {
        uint32_t ops = 0;
        hx_InvalidateDCache_by_Addr(const_cast<void*>(flashBytes), static_cast<int32_t>(kFlash1MBytes));
        __DSB();
        const uint32_t t0 = experiment::Now();
        sink ^= StridedRead32(flashPtr, kFlash1MBytes, 4096, &ops);
        const uint32_t cyc = static_cast<uint32_t>(experiment::Now() - t0);
        ReportMetric("flash_xip_stride4k_read_1m", ops * 4U, cyc, ops);
    }

    xprintf("WE2_MEMBW_COMPLETE sink=%u\r\n", static_cast<unsigned>(sink));
    return 0;
}

int cv_yolov8_pose_deinit()
{
    return 0;
}
