// SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
// SPDX-License-Identifier: Apache-2.0
#include "experiment.hpp"
#include <cmath>
#include <cstdint>
#include <cstring>

#include "cvapp_yolov8_pose.h"
#include "ethosu_driver.h"
#include "WE2_device.h"
#include "WE2_core.h"
#include "WE2_device_addr.h"
#include "memory_manage.h"
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"
#include "tensorflow/lite/schema/schema_generated.h"
#include "xprintf.h"

namespace {
constexpr int kWidth = 192;
constexpr int kHeight = 160;
constexpr int kChannels = 41;
constexpr int kClasses = 9;
constexpr int kDflBins = 8;
constexpr size_t kArenaSize = 0x50000;
constexpr uint32_t kFlashModelAddress = BASE_ADDR_FLASH1_R_ALIAS + 0x3BB000;
constexpr size_t kModelBytes = SRAM_MODEL_BYTES;
constexpr float kScoreThreshold = 0.25F;
__attribute__((section(".qrcode_pruned_fixture"))) constexpr uint8_t kGrayImage[] = {
#include "qrcode_pruned_fixture.inc"
};
static_assert(sizeof(kGrayImage) == kWidth * kHeight, "Expected 192x160 grayscale fixture");

ethosu_driver npuDriver{};
tflite::MicroInterpreter* interpreter = nullptr;

void NpuIrq()
{
    ethosu_irq_handler(&npuDriver);
}

bool IsTensor(const TfLiteTensor* tensor, TfLiteType type, const int* shape, int rank)
{
    return tensor && tensor->type == type && tensor->dims && tensor->dims->size == rank &&
           std::memcmp(tensor->dims->data, shape, rank * sizeof(int)) == 0;
}

float Dequantize(int8_t q, float scale, int32_t zeroPoint)
{
    return (static_cast<int32_t>(q) - zeroPoint) * scale;
}

float Sigmoid(float value)
{
    return 1.0F / (1.0F + std::exp(-value));
}

void ReportTopDetection()
{
    float bestScore = 0.0F;
    float bestCx = 0.0F, bestCy = 0.0F, bestW = 0.0F, bestH = 0.0F, bestAngle = 0.0F;
    int bestClass = -1;
    size_t angleOffset = 0;
    const int featureHeights[] = {20, 10, 5};
    const int featureWidths[] = {24, 12, 6};
    const int strides[] = {8, 16, 32};
    const TfLiteTensor* angleTensor = interpreter->output(3);
    const int8_t* angles = angleTensor->data.int8;
    const float angleScale = angleTensor->params.scale;
    const int32_t angleZp = angleTensor->params.zero_point;

    for (int level = 0; level < 3; ++level) {
        const int h = featureHeights[level];
        const int w = featureWidths[level];
        const int stride = strides[level];
        const TfLiteTensor* headTensor = interpreter->output(level);
        const int8_t* head = headTensor->data.int8;
        const float headScale = headTensor->params.scale;
        const int32_t headZp = headTensor->params.zero_point;

        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < w; ++x) {
                const size_t cell = static_cast<size_t>(y * w + x);
                const int8_t* values = head + cell * kChannels;
                int classId = 0;
                int8_t bestQLogit = values[4 * kDflBins];
                for (int classIndex = 1; classIndex < kClasses; ++classIndex) {
                    const int8_t value = values[4 * kDflBins + classIndex];
                    if (value > bestQLogit) {
                        bestQLogit = value;
                        classId = classIndex;
                    }
                }
                const float score = Sigmoid(Dequantize(bestQLogit, headScale, headZp));
                if (score < kScoreThreshold || score <= bestScore) {
                    continue;
                }

                float distances[4]{};
                for (int edge = 0; edge < 4; ++edge) {
                    const int8_t* qDist = values + edge * kDflBins;
                    float distF[kDflBins];
                    float maximum = -1e30F;
                    for (int bin = 0; bin < kDflBins; ++bin) {
                        distF[bin] = Dequantize(qDist[bin], headScale, headZp);
                        if (distF[bin] > maximum) maximum = distF[bin];
                    }
                    float sum = 0.0F, weighted = 0.0F;
                    for (int bin = 0; bin < kDflBins; ++bin) {
                        const float probability = std::exp(distF[bin] - maximum);
                        sum += probability;
                        weighted += static_cast<float>(bin) * probability;
                    }
                    distances[edge] = sum > 0.0F ? weighted / sum : 0.0F;
                }

                const float angleLogit = Dequantize(angles[angleOffset + cell], angleScale, angleZp);
                const float angle = (Sigmoid(angleLogit) - 0.25F) * 3.14159265358979323846F;
                const float cosine = std::cos(angle), sine = std::sin(angle);
                const float offsetX = (distances[2] - distances[0]) * 0.5F;
                const float offsetY = (distances[3] - distances[1]) * 0.5F;
                const float cx = (static_cast<float>(x) + 0.5F + offsetX * cosine - offsetY * sine) * stride;
                const float cy = (static_cast<float>(y) + 0.5F + offsetX * sine + offsetY * cosine) * stride;
                const float width = (distances[0] + distances[2]) * stride;
                const float height = (distances[1] + distances[3]) * stride;
                bestScore = score;
                bestClass = classId;
                bestCx = cx;
                bestCy = cy;
                bestW = width;
                bestH = height;
                bestAngle = angle;
            }
        }
        angleOffset += static_cast<size_t>(h * w);
    }

    if (bestClass < 0) {
        xprintf("QRCODE_COMPLETE detections=0\r\n");
        return;
    }
    const auto milli = [](float value) { return static_cast<int>(std::round(value * 1000.0F)); };
    xprintf("QRCODE_TOP class_id=%d score_milli=%d cx_milli=%d cy_milli=%d w_milli=%d h_milli=%d angle_millideg=%d\r\n",
            bestClass, milli(bestScore), milli(bestCx), milli(bestCy), milli(bestW), milli(bestH),
            milli(bestAngle * 180.0F / 3.14159265358979323846F));
    xprintf("QRCODE_COMPLETE top_candidate=1\r\n");
}
}  // namespace

int cv_yolov8_pose_init(bool secure, bool privileged, uint32_t address)
{
    if (address != kFlashModelAddress ||
        std::memcmp(reinterpret_cast<const char*>(address) + 4, "TFL3", 4) != 0) {
        xprintf("QRCODE_ERROR missing TFLite at 0x%x\r\n", address);
        return -1;
    }
    if (!experiment::Init()) {
        return -1;
    }

    const size_t alignedBytes = (kModelBytes + 31U) & ~31U;
    const uint32_t sramModelAddr = mm_reserve_align(alignedBytes, 32);
    if (sramModelAddr == 0) {
        xprintf("QRCODE_ERROR cannot reserve %u bytes SRAM for model\r\n", static_cast<unsigned>(alignedBytes));
        return -1;
    }
    auto* sramModel = reinterpret_cast<void*>(sramModelAddr);
    const uint32_t t0 = experiment::Now();
    experiment::CopyWords32(sramModel, reinterpret_cast<const void*>(address), kModelBytes);
    hx_CleanDCache_by_Addr(sramModel, static_cast<int32_t>(alignedBytes));
    __DSB();
    const uint32_t loadUs = experiment::Microseconds(static_cast<uint32_t>(experiment::Now() - t0));
    xprintf("WE2_SRAM_LOAD src=0x%x dst=0x%x bytes=%u us=%u\r\n",
            static_cast<unsigned>(address), static_cast<unsigned>(sramModelAddr),
            static_cast<unsigned>(kModelBytes), loadUs);

    const auto* model = tflite::GetModel(sramModel);
    if (model->version() != TFLITE_SCHEMA_VERSION) {
        xprintf("QRCODE_ERROR incompatible TFLite schema\r\n");
        return -1;
    }

    const auto arena = mm_reserve_align(kArenaSize, 32);
    if (arena == 0) {
        xprintf("QRCODE_ERROR cannot reserve 0x%x bytes of SRAM\r\n", static_cast<unsigned>(kArenaSize));
        return -1;
    }
    EPII_NVIC_SetVector(U55_IRQn, reinterpret_cast<uint32_t>(NpuIrq));
    NVIC_ClearPendingIRQ(U55_IRQn);
    NVIC_EnableIRQ(U55_IRQn);
    if (ethosu_init(&npuDriver, reinterpret_cast<void*>(BASE_ADDR_APB_U55_CTRL_ALIAS),
                    nullptr, 0, secure, privileged) != 0) {
        xprintf("QRCODE_ERROR Ethos-U init\r\n");
        return -1;
    }

    static tflite::MicroMutableOpResolver<1> resolver;
    if (resolver.AddEthosU() != kTfLiteOk) {
        xprintf("QRCODE_ERROR operator registration\r\n");
        return -1;
    }
    static tflite::MicroInterpreter modelInterpreter(
        model, resolver, reinterpret_cast<uint8_t*>(arena), kArenaSize);
    if (modelInterpreter.AllocateTensors() != kTfLiteOk) {
        xprintf("QRCODE_ERROR AllocateTensors\r\n");
        return -1;
    }

    const int inputShape[] = {1, kHeight, kWidth, 1};
    const int headShapes[][4] = {{1, 20, 24, kChannels}, {1, 10, 12, kChannels}, {1, 5, 6, kChannels}};
    const int angleShape[] = {1, 1, 630};
    if (modelInterpreter.inputs_size() != 1 || modelInterpreter.outputs_size() != 4 ||
        !IsTensor(modelInterpreter.input(0), kTfLiteInt8, inputShape, 4)) {
        xprintf("QRCODE_ERROR input contract mismatch\r\n");
        return -1;
    }
    for (int i = 0; i < 3; ++i) {
        if (!IsTensor(modelInterpreter.output(i), kTfLiteInt8, headShapes[i], 4)) {
            xprintf("QRCODE_ERROR detection head %d contract mismatch\r\n", i);
            return -1;
        }
    }
    if (!IsTensor(modelInterpreter.output(3), kTfLiteInt8, angleShape, 3)) {
        xprintf("QRCODE_ERROR angle output contract mismatch\r\n");
        return -1;
    }
    experiment::SetAxiMode(1);
    xprintf("QRCODE_READY model=0x%x arena_used=%u\r\n", static_cast<unsigned>(sramModelAddr),
            static_cast<unsigned>(modelInterpreter.arena_used_bytes()));
    interpreter = &modelInterpreter;
    return 0;
}

int cv_yolov8_pose_run(struct_yolov8_pose_algoResult*)
{
    if (!interpreter) return -1;
    auto* input = interpreter->input(0)->data.int8;
    for (int pixel = 0; pixel < kWidth * kHeight; ++pixel) {
        input[pixel] = static_cast<int8_t>(static_cast<int>(kGrayImage[pixel]) - 128);
    }
    if (interpreter->Invoke() != kTfLiteOk) {
        xprintf("QRCODE_ERROR Invoke\r\n");
        return -1;
    }
    ReportTopDetection();
    return 0;
}

int cv_yolov8_pose_deinit()
{
    return 0;
}
