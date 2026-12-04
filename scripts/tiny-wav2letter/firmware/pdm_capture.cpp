#include "asr_config.h"

#if ASR_LIVE_MODE
#include "pdm_capture.hpp"

#include <algorithm>
#include <atomic>
#include <cstring>
#include "WE2_device.h"
#include "WE2_device_addr.h"
extern "C" {
#include "hx_drv_pdm_rx.h"
}
#include "hx_drv_scu.h"
#include "frontend.hpp"
#include "telemetry.hpp"
#include "xprintf.h"

namespace capture {
namespace {
static_assert(kSlotBytes < 8192 && kSlotBytes % 32 == 0, "DMA LLI/cache-line geometry");
constexpr unsigned kWindowSlots = (asr::kWindow + kSlotSamples - 1) / kSlotSamples;
static_assert(kWindowSlots < kSlots, "DMA must have room to keep writing during a snapshot");

alignas(32) __attribute__((section(".asr_workspace"))) int16_t ring[kSlots][kSlotSamples];
static_assert(sizeof(ring) == 128000, "Four seconds of PCM16");
std::atomic<uint32_t> pdmError{0};
static_assert(std::atomic<uint32_t>::is_always_lock_free, "ISR error flag must be lock-free");
unsigned writer;
uint32_t completed, lastAdvance;
bool observedWriter;

// PL080 DMA2 channel 0 destination register from the SDK WE2_S.svd.
// Infinite LLI chains suppress completion callbacks. Read the current DMA
// destination to track completed slots while the hardware keeps the ring moving.
constexpr uintptr_t kDestination = DMAC2_BASE + 0x104;
constexpr uintptr_t kConfig = DMAC2_BASE + 0x110;

void OnError(uint32_t status)
{
    pdmError.store(status ? status : 1U, std::memory_order_relaxed);
}
}  // namespace

bool Start()
{
    hx_drv_scu_set_PB9_pinmux(SCU_PB9_PINMUX_PDM_CLK_13, 1);
    hx_drv_scu_set_PB10_pinmux(SCU_PB10_PINMUX_PDM_DATA0_13, 1);
    static PDM_DEV_INFO pdm{};
    pdm.pdm_cfg.reg_addr = HIMAX_PDM_BASE_ADDR;
    pdm.pdm_cfg.rx_fifo_threshold = 5;
    pdm.pdm_cfg.oversampling_ratio = 8;
    pdm.pdm_cfg.cic_stages = 0;
    pdm.pdm_cfg.cic_delay = 0;
    pdm.pdm_cfg.dc_removal = 6;
    pdm.pdm_cfg.bit_range_shift = 5;
    pdm.pdm_cfg.pdm_clk_src = PDM_CLKSRC_LSCREF;
    pdm.pdm_cfg.sample_rate = PDM_PCM_FREQ_16K;
    pdm.pdm_cfg.data_in_0_en = PDM_DATA_IN_ENABLE;
    pdm.pdm_cfg.data_in_1_en = PDM_DATA_IN_DISABLE;
    pdm.pdm_cfg.data_in_2_en = PDM_DATA_IN_DISABLE;
    pdm.pdm_cfg.data_in_3_en = PDM_DATA_IN_DISABLE;
    pdm.pdm_cfg.capture_channel = PDM_CAPTURE_CHANNEL_LEFT_ONLY;
    pdm.pdm_cfg.dma_ch = PDM_USE_DMA2_CH_0;
    pdm.pdm_err_cb = OnError;
    if (hx_drv_pdm_init(&pdm) != PDM_NO_ERROR) return false;
    SCB_CleanInvalidateDCache_by_Addr(reinterpret_cast<uint32_t*>(ring), sizeof(ring));
    lastAdvance = telemetry::Now();
    if (hx_drv_pdm_dma_lli_transfer(ring, kSlots, kSlotBytes, 1) == PDM_NO_ERROR) return true;
    hx_drv_pdm_deinit();
    return false;
}

void Stop()
{
    hx_drv_pdm_stop_transfer();
    hx_drv_pdm_deinit();
}

bool Poll()
{
    const uint32_t error = pdmError.load(std::memory_order_relaxed);
    if (error != 0) {
        xprintf("WE2_ERROR pdm_status=%u\r\n", error);
        return false;
    }
    const uint32_t now = telemetry::Now();
    if (telemetry::Us(now - lastAdvance) >= 1500000U) {
        xprintf("WE2_ERROR dma stalled or polling deadline missed\r\n");
        return false;
    }

    const uint32_t channel = *reinterpret_cast<volatile const uint32_t*>(kConfig);
    if ((channel & 1U) == 0) {
        xprintf("WE2_ERROR dma2_ch0 disabled\r\n");
        return false;
    }
    uintptr_t address = *reinterpret_cast<volatile const uint32_t*>(kDestination);
    const uintptr_t base = reinterpret_cast<uintptr_t>(ring);
    // Accept either WE2 system SRAM alias if the DMA driver normalized it.
    if (address >= BASE_ADDR_SRAM0 && address < BASE_ADDR_SRAM0 + 0x200000U) {
        address += BASE_ADDR_SRAM0_ALIAS - BASE_ADDR_SRAM0;
    }
    if (address < base || address > base + sizeof(ring)) return true;
    // At the tail transfer the destination can briefly equal the end of the
    // ring before the next LLI is loaded. Wait for the actual wrapped address.
    if (address == base + sizeof(ring)) return true;
    const unsigned slot = (address - base) / kSlotBytes;
    if (!observedWriter) {
        observedWriter = true;
        completed = slot;
    } else if (slot != writer) {
        completed += (slot + kSlots - writer) % kSlots;
    } else {
        return true;
    }
    writer = slot;
    lastAdvance = now;
    return true;
}

uint32_t Completed() { return completed; }

bool Snapshot(uint32_t end, int16_t* pcm)
{
    if (completed - end >= kSlots - kWindowSlots) return false;
    const uint32_t head = end - kWindowSlots;
    unsigned remaining = asr::kWindow;
    for (unsigned i = 0; i < kWindowSlots; ++i) {
        auto* slot = ring[(head + i) % kSlots];
        const unsigned skip = i == 0 ? kWindowSlots * kSlotSamples - asr::kWindow : 0;
        const unsigned samples = std::min(remaining, kSlotSamples - skip);
        SCB_InvalidateDCache_by_Addr(reinterpret_cast<uint32_t*>(slot), kSlotBytes);
        std::memcpy(pcm, slot + skip, samples * sizeof(*pcm));
        pcm += samples;
        remaining -= samples;
    }
    // Reject the snapshot if the active DMA slot reached its oldest samples.
    return Poll() && completed - end < kSlots - kWindowSlots;
}
}  // namespace capture
#endif
