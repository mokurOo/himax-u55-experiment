#include <cmath>
#include <cstdint>
#include <cstring>

#include "cvapp_yolov8_pose.h"
#include "ethosu_driver.h"
#include "WE2_device.h"
#include "WE2_core.h"
#include "xprintf.h"
#include "memory_manage.h"
#include "WE2_device_addr.h"
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"
#include "tensorflow/lite/schema/schema_generated.h"

namespace {
constexpr int kEdge = 224;
constexpr int kPlane = kEdge * kEdge;
constexpr int kCandidates = 1029;
constexpr int kPoints = 21;
constexpr size_t kArenaSize = 0x140000;
constexpr uint32_t kExpectedModel = BASE_ADDR_FLASH1_R_ALIAS + 0x3BB000;
__attribute__((section(".hand_pose_fixture"))) constexpr uint8_t kImageRgb[] = {
#include "hand_pose_fixture.inc"
};
static_assert(sizeof(kImageRgb) == 3 * kPlane, "Expected a 224x224 RGB fixture");

ethosu_driver npuDriver{};
tflite::MicroInterpreter* interpreter = nullptr;

void NpuIrq()
{
    ethosu_irq_handler(&npuDriver);
}

bool IsFloatTensor(const TfLiteTensor* tensor, const int* shape, int rank)
{
    return tensor && tensor->type == kTfLiteFloat32 && tensor->dims &&
           tensor->dims->size == rank &&
           std::memcmp(tensor->dims->data, shape, rank * sizeof(int)) == 0;
}
}  // namespace

int cv_yolov8_pose_init(bool secure, bool privileged, uint32_t address)
{
    if (address != kExpectedModel ||
        std::memcmp(reinterpret_cast<const char*>(address) + 4, "TFL3", 4) != 0) {
        xprintf("HAND_POSE_ERROR missing TFLite at 0x%x\r\n", address);
        return -1;
    }

    const auto* model = tflite::GetModel(reinterpret_cast<const void*>(address));
    if (model->version() != TFLITE_SCHEMA_VERSION) {
        xprintf("HAND_POSE_ERROR incompatible TFLite schema\r\n");
        return -1;
    }

    const auto arena = mm_reserve_align(kArenaSize, 32);
    if (arena == 0) {
        xprintf("HAND_POSE_ERROR cannot reserve 0x%x bytes of SRAM\r\n",
                static_cast<unsigned>(kArenaSize));
        return -1;
    }

    EPII_NVIC_SetVector(U55_IRQn, reinterpret_cast<uint32_t>(NpuIrq));
    NVIC_ClearPendingIRQ(U55_IRQn);
    NVIC_EnableIRQ(U55_IRQn);
    if (ethosu_init(&npuDriver, reinterpret_cast<void*>(BASE_ADDR_APB_U55_CTRL_ALIAS),
                    nullptr, 0, secure, privileged) != 0) {
        xprintf("HAND_POSE_ERROR Ethos-U init\r\n");
        return -1;
    }

    static tflite::MicroMutableOpResolver<3> resolver;
    if (resolver.AddEthosU() != kTfLiteOk || resolver.AddQuantize() != kTfLiteOk ||
        resolver.AddDequantize() != kTfLiteOk) {
        xprintf("HAND_POSE_ERROR operator registration\r\n");
        return -1;
    }
    static tflite::MicroInterpreter modelInterpreter(
        model, resolver, reinterpret_cast<uint8_t*>(arena), kArenaSize);
    if (modelInterpreter.AllocateTensors() != kTfLiteOk) {
        xprintf("HAND_POSE_ERROR AllocateTensors\r\n");
        return -1;
    }

    const int inputShape[] = {1, 3, kEdge, kEdge};
    const int outputChannels[] = {4, 1, 2 * kPoints, kPoints};
    if (modelInterpreter.inputs_size() != 1 || modelInterpreter.outputs_size() != 4 ||
        !IsFloatTensor(modelInterpreter.input(0), inputShape, 4)) {
        xprintf("HAND_POSE_ERROR input or output count mismatch\r\n");
        return -1;
    }
    for (int i = 0; i < 4; ++i) {
        const int shape[] = {1, outputChannels[i], kCandidates};
        if (!IsFloatTensor(modelInterpreter.output(i), shape, 3)) {
            xprintf("HAND_POSE_ERROR output %d shape or dtype mismatch\r\n", i);
            return -1;
        }
    }
    xprintf("HAND_POSE_READY model=0x%x arena=%u\r\n", address,
            static_cast<unsigned>(modelInterpreter.arena_used_bytes()));
    interpreter = &modelInterpreter;
    return 0;
}

int cv_yolov8_pose_run(struct_yolov8_pose_algoResult*)
{
    if (!interpreter) {
        return -1;
    }
    auto* input = interpreter->input(0)->data.f;
    for (int channel = 0; channel < 3; ++channel) {
        for (int pixel = 0; pixel < kPlane; ++pixel) {
            input[channel * kPlane + pixel] = kImageRgb[3 * pixel + channel] / 255.0f;
        }
    }
    if (interpreter->Invoke() != kTfLiteOk) {
        xprintf("HAND_POSE_ERROR Invoke\r\n");
        return -1;
    }

    const auto* boxes = interpreter->output(0)->data.f;
    const auto* scores = interpreter->output(1)->data.f;
    const auto* coordinates = interpreter->output(2)->data.f;
    const auto* confidence = interpreter->output(3)->data.f;
    int best = 0;
    for (int i = 1; i < kCandidates; ++i) {
        if (scores[i] > scores[best]) {
            best = i;
        }
    }
    if (scores[best] >= 0.25f) {
        // Print thousandths via the SDK logger, which has no float formatter.
        auto milli = [](float value) { return static_cast<int>(std::round(value * 1000)); };
        xprintf("HAND_POSE_BOX index=%d score_milli=%d cx_milli=%d cy_milli=%d w_milli=%d h_milli=%d\r\n",
                best, milli(scores[best]), milli(boxes[best]), milli(boxes[kCandidates + best]),
                milli(boxes[2 * kCandidates + best]), milli(boxes[3 * kCandidates + best]));
        for (int point = 0; point < kPoints; ++point) {
            xprintf("HAND_POSE_POINT %d x_milli=%d y_milli=%d score_milli=%d\r\n", point,
                    milli(coordinates[(2 * point) * kCandidates + best]),
                    milli(coordinates[(2 * point + 1) * kCandidates + best]),
                    milli(confidence[point * kCandidates + best]));
        }
        xprintf("HAND_POSE_COMPLETE points=%d\r\n", kPoints);
    } else {
        xprintf("HAND_POSE_COMPLETE points=0\r\n");
    }
    return 0;
}

int cv_yolov8_pose_deinit()
{
    return 0;
}
