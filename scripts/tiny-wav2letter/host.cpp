#include "frontend.hpp"

#include <array>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
template <typename T>
std::vector<T> Read(const char* path)
{
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    if (!in || in.tellg() < 0 || in.tellg() % sizeof(T) != 0) throw std::runtime_error(path);
    std::vector<T> data(static_cast<size_t>(in.tellg()) / sizeof(T));
    in.seekg(0);
    if (!in.read(reinterpret_cast<char*>(data.data()), data.size() * sizeof(T))) throw std::runtime_error(path);
    return data;
}
}  // namespace

int main(int argc, char** argv)
try {
    const std::string mode = argc > 1 ? argv[1] : "";
    if (mode == "measure" && argc == 2) {
        const int16_t boundary[] = {-328, -32768, -32700, 32700, 32699, -32699};
        const auto level = asr::Measure(boundary, std::size(boundary));
        const int16_t biased[] = {-13, -12, -12, -12};
        const auto bias = asr::Measure(biased, std::size(biased));
        const auto empty = asr::Measure(nullptr, 0);
        if (level.rms != 29863 || level.peak != 32768 || level.dc != -5516 || level.clip != 3 ||
            bias.rms != 12 || bias.peak != 13 || bias.dc != -12 || bias.clip != 0 ||
            empty.rms != 0 || empty.peak != 0 || empty.dc != 0 || empty.clip != 0) {
            throw std::runtime_error("PCM level measurement mismatch");
        }
        std::cout << "{\"boundary\":{\"rms\":" << level.rms << ",\"peak\":" << level.peak
                  << ",\"dc\":" << level.dc << ",\"clip\":" << level.clip
                  << "},\"bias\":{\"rms\":" << bias.rms << ",\"peak\":" << bias.peak
                  << ",\"dc\":" << bias.dc << ",\"clip\":" << bias.clip
                  << "},\"empty\":{\"rms\":" << empty.rms << ",\"peak\":" << empty.peak
                  << ",\"dc\":" << empty.dc << ",\"clip\":" << empty.clip << "}}\n";
        return 0;
    }
    if (mode == "frontend" && argc == 6) {
        static asr::Frontend frontend;
        const auto pcm = Read<int16_t>(argv[2]);
        std::array<int8_t, asr::kInputBytes> features;
        if (!frontend.Init() ||
            !frontend.Compute(pcm.data(), pcm.size(), std::stof(argv[3]), std::stoi(argv[4]), features.data())) {
            throw std::runtime_error("Frontend failed");
        }
        std::ofstream out(argv[5], std::ios::binary);
        if (!out.write(reinterpret_cast<const char*>(features.data()), features.size())) {
            throw std::runtime_error(argv[5]);
        }
        return 0;
    }
    if ((mode == "decode" && argc == 3) || (mode == "stitch" && argc >= 3)) {
        asr::Ctc decoder;
        for (int i = 2; i < argc; ++i) {
            const auto logits = Read<int8_t>(argv[i]);
            if (logits.size() != asr::kOutputBytes) throw std::runtime_error("Invalid logits size");
            char text[asr::kRows + 1];
            decoder.Append(logits.data(), i == 2 ? 0 : asr::kContext,
                           i + 1 == argc ? asr::kRows : asr::kRows - asr::kContext,
                           text, sizeof(text));
            std::cout << text;
        }
        return 0;
    }
    std::cerr << "Usage: asr-host frontend PCM SCALE ZERO OUTPUT | decode LOGITS | stitch LOGITS... | measure\n";
    return 2;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
