#pragma once

#include <cstdint>

namespace telemetry {
bool Init();
void Clock();
uint32_t Now();
uint32_t Us(uint64_t ticks);
void BeginInvoke(unsigned group);
void EndWindow(unsigned pass, unsigned window, uint32_t begin, uint32_t before_invoke,
               uint32_t after_invoke, uint32_t end);
void Summary();
}  // namespace telemetry
