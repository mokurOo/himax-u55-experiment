#include <cstdio>
#include <cstdlib>

#include "asr_config.h"
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"
#include "uart_stdout.h"

extern "C" void SystemCoreClockUpdate();

// The SDK driver links these WE2 hooks through the Ethos-U registration.
// The allocation probe never invokes the driver or the hooks.
extern "C" void hx_CleanDCache_by_Addr(volatile void*, int32_t) { std::abort(); }
extern "C" void hx_InvalidateDCache_by_Addr(volatile void*, int32_t) { std::abort(); }

int main()
{
    SystemCoreClockUpdate();
    UartStdOutInit();
    const auto* buffer = reinterpret_cast<const uint8_t*>(0x90000000);
    flatbuffers::Verifier verifier(buffer, ASR_MODEL_BYTES);
    if (!tflite::VerifyModelBuffer(verifier)) return 1;
    alignas(32) static uint8_t arena[ASR_ARENA_BYTES]
        __attribute__((section(".bss.NoInit.activation_buf_sram")));
    static tflite::MicroMutableOpResolver<1> resolver;
    if (resolver.AddEthosU() != kTfLiteOk) return 2;
    static tflite::MicroInterpreter interpreter(tflite::GetModel(buffer), resolver, arena, sizeof(arena));
    if (interpreter.AllocateTensors() != kTfLiteOk || interpreter.inputs_size() != 1 ||
        interpreter.outputs_size() != 1 || !interpreter.input(0) || !interpreter.output(0)) return 3;
    std::printf("WE2_ARENA used=%zu reserved=%zu\n", interpreter.arena_used_bytes(), sizeof(arena));
    std::puts("WE2_ARENA measured");
    std::fflush(stdout);
    return 0;
}
