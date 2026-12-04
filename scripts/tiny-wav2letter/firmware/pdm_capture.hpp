#pragma once

#include <cstdint>

namespace capture {
constexpr unsigned kSlots = 16;
constexpr unsigned kSlotBytes = 8000;
constexpr unsigned kSlotSamples = kSlotBytes / sizeof(int16_t);
bool Start();
void Stop();
bool Poll();
uint32_t Completed();
bool Snapshot(uint32_t end, int16_t* pcm);
}  // namespace capture
