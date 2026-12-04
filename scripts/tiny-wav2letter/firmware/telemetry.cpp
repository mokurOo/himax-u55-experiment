// PMU event groups and SysTick sampling follow the local board-yolo experiment.
#include "telemetry.hpp"

#include "WE2_device.h"
#include "WE2_core.h"
#include "hx_drv_scu.h"
#include "hx_drv_spi.h"
#include "ethosu_driver.h"
#include "pmu_ethosu.h"
#include "xprintf.h"
#include "asr_config.h"

extern "C" volatile unsigned long g_time_loop;

namespace telemetry {
namespace {
constexpr ethosu_pmu_event_type kGroups[4][4] = {
    {ETHOSU_PMU_NPU_ACTIVE, ETHOSU_PMU_NPU_IDLE, ETHOSU_PMU_MAC_ACTIVE, ETHOSU_PMU_MAC_DPU_ACTIVE},
    {ETHOSU_PMU_MAC_STALLED_BY_WD, ETHOSU_PMU_MAC_STALLED_BY_IB,
     ETHOSU_PMU_MAC_STALLED_BY_ACC, ETHOSU_PMU_WD_STALLED_BY_WS},
    {ETHOSU_PMU_AXI0_RD_DATA_BEAT_RECEIVED, ETHOSU_PMU_AXI0_WR_DATA_BEAT_WRITTEN,
     ETHOSU_PMU_AXI0_RD_TRAN_REQ_STALLED, ETHOSU_PMU_AXI0_WR_TRAN_REQ_STALLED},
    {ETHOSU_PMU_AXI1_RD_DATA_BEAT_RECEIVED, ETHOSU_PMU_AXI1_RD_TRAN_REQ_STALLED,
     ETHOSU_PMU_AXI_LATENCY_64, ETHOSU_PMU_AXI_LATENCY_256},
};
constexpr uint32_t kCounters = ETHOSU_PMU_CCNT_Msk | ETHOSU_PMU_CNT1_Msk |
                                ETHOSU_PMU_CNT2_Msk | ETHOSU_PMU_CNT3_Msk | ETHOSU_PMU_CNT4_Msk;

uint32_t cpuHz, npuHz;
unsigned group, calls;
uint32_t firstStart, lastEnd, start, npuTicks;
uint64_t cycle, events[4];
uint64_t sum[6];
unsigned count;
uint32_t invokeMin = UINT32_MAX, invokeMax;

void NpuBegin(ethosu_driver* driver)
{
    start = Now();
    if (calls == 0) firstStart = start;
    ETHOSU_PMU_Enable(driver);
    ETHOSU_PMU_CYCCNT_Reset(driver);
    ETHOSU_PMU_EVCNTR_ALL_Reset(driver);
    for (unsigned i = 0; i < 4; ++i) ETHOSU_PMU_Set_EVTYPER(driver, i, kGroups[group][i]);
    ETHOSU_PMU_CNTR_Enable(driver, kCounters);
}

void NpuEnd(ethosu_driver* driver)
{
    lastEnd = Now();
    npuTicks += lastEnd - start;
    ++calls;
    ETHOSU_PMU_CNTR_Disable(driver, kCounters);
    cycle += ETHOSU_PMU_Get_CCNTR(driver);
    for (unsigned i = 0; i < 4; ++i) events[i] += ETHOSU_PMU_Get_EVCNTR(driver, i);
    ETHOSU_PMU_Disable(driver);
}
}  // namespace

uint32_t Now()
{
    const uint32_t mask = __get_PRIMASK();
    __disable_irq();
    uint32_t loops = g_time_loop;
    const uint32_t pending = SCB->ICSR & SCB_ICSR_PENDSTSET_Msk;
    uint32_t value = SysTick->VAL;
    if (SCB->ICSR & SCB_ICSR_PENDSTSET_Msk) {
        ++loops;
        if (!pending) value = SysTick->VAL;
    }
    const uint32_t ticks = loops * (SysTick->LOAD + 1U) + SysTick->LOAD - value;
    __set_PRIMASK(mask);
    return ticks;
}

uint32_t Us(uint64_t ticks)
{
    return static_cast<uint32_t>(ticks * 1000000ULL / cpuHz);
}

void Clock()
{
    uint32_t qspiHz = 0, qspiSck = 0, lscHz = 0, pdmHz = 0;
    hx_drv_scu_get_freq(SCU_CLK_FREQ_TYPE_HSC_QSPI_CLK, &qspiHz);
    hx_drv_scu_get_freq(SCU_CLK_FREQ_TYPE_LSC_REF_CLK, &lscHz);
    hx_drv_scu_get_freq(SCU_CLK_FREQ_TYPE_LSC_PDM_HOST, &pdmHz);
    if (DEV_SPI* qspi = hx_drv_spi_mst_get_dev(USE_DW_SPI_MST_Q)) {
        qspi->spi_control(SPI_CMD_MST_GET_CURRENT_FREQ, reinterpret_cast<SPI_CTRL_PARAM>(&qspiSck));
    }
    xprintf("WE2_CLOCK cpu_hz=%u npu_hz=%u qspi_hz=%u qspi_sck_hz=%u lsc_ref_hz=%u pdm_hz=%u uart_baud=921600 mode=%u\r\n",
            cpuHz, npuHz, qspiHz, qspiSck, lscHz, pdmHz, ASR_LIVE_MODE);
}

bool Init()
{
    hx_drv_scu_get_freq(SCU_CLK_FREQ_TYPE_HSC_CM55M, &cpuHz);
    hx_drv_scu_get_freq(SCU_CLK_FREQ_TYPE_HSC_U55, &npuHz);
    Clock();
    return cpuHz == 400000000U && npuHz == 400000000U && (SysTick->CTRL & 5U) == 5U;
}

void BeginInvoke(unsigned selected)
{
    group = selected % 4;
    calls = npuTicks = 0;
    cycle = 0;
    for (auto& event : events) event = 0;
}

void EndWindow(unsigned pass, unsigned window, uint32_t begin, uint32_t before_invoke,
               uint32_t after_invoke, uint32_t end)
{
    const uint32_t timings[] = {
        Us(before_invoke - begin), Us(after_invoke - before_invoke),
        calls ? Us(firstStart - before_invoke) : Us(after_invoke - before_invoke),
        Us(npuTicks), calls ? Us(after_invoke - lastEnd) : 0U, Us(end - after_invoke),
    };
    xprintf("WE2_SINGLE pass=%u window=%u pre_us=%u invoke_us=%u cpu_pre_us=%u npu_us=%u cpu_post_us=%u post_us=%u\r\n",
            pass, window, timings[0], timings[1], timings[2], timings[3], timings[4], timings[5]);
    xprintf("WE2_PMU group=%u pass=%u window=%u cycle=%u calls=%u c0=%u c1=%u c2=%u c3=%u",
            group, pass, window, static_cast<unsigned>(cycle), calls,
            static_cast<unsigned>(events[0]), static_cast<unsigned>(events[1]),
            static_cast<unsigned>(events[2]), static_cast<unsigned>(events[3]));
    if (group == 0) xprintf(" active=%u idle=%u", static_cast<unsigned>(events[0]), static_cast<unsigned>(events[1]));
    xprintf("\r\n");
    for (unsigned i = 0; i < 6; ++i) sum[i] += timings[i];
    ++count;
    if (timings[1] < invokeMin) invokeMin = timings[1];
    if (timings[1] > invokeMax) invokeMax = timings[1];
}

void Summary()
{
    if (count == 0) return;
    xprintf("WE2_PERF samples=%u pre_mean_us=%u invoke_mean_us=%u cpu_pre_mean_us=%u npu_mean_us=%u cpu_post_mean_us=%u post_mean_us=%u invoke_min_us=%u invoke_max_us=%u\r\n",
            count, static_cast<unsigned>(sum[0] / count), static_cast<unsigned>(sum[1] / count),
            static_cast<unsigned>(sum[2] / count), static_cast<unsigned>(sum[3] / count),
            static_cast<unsigned>(sum[4] / count), static_cast<unsigned>(sum[5] / count), invokeMin, invokeMax);
    for (auto& total : sum) total = 0;
    count = invokeMax = 0;
    invokeMin = UINT32_MAX;
}
}  // namespace telemetry

extern "C" void ethosu_inference_begin(ethosu_driver* driver, void*)
{
    telemetry::NpuBegin(driver);
}

extern "C" void ethosu_inference_end(ethosu_driver* driver, void*)
{
    telemetry::NpuEnd(driver);
}
