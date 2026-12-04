// Host adapter for the unmodified Alif ASR reference sources.
#include <array>
#include <fstream>
#include <memory>
#include "mlek/use_case/asr/Wav2LetterPreprocess.hpp"

namespace {
using namespace arm::app::fwk::iface;

class Input final : public TensorIface {
public:
    static constexpr unsigned kFrames = 296;
    static constexpr unsigned kFeatures = 39;
    std::array<int8_t, kFrames * kFeatures> bytes{};
    QuantParams params{};

    void* GetData() override { return bytes.data(); }
    size_t Bytes() override { return bytes.size(); }
    size_t GetNumElements() override { return bytes.size(); }
    TensorType Type() override { return TensorType::INT8; }
    TensorLayout Layout() override { return TensorLayout::NHWC; }
    std::vector<size_t> Shape() override { return {1, kFrames, kFeatures}; }
    QuantParams GetQuantParams() override { return params; }
};
}  // namespace

int main(int argc, char** argv)
{
    if (argc != 5) return 2;
    constexpr unsigned kFrame = 512;
    constexpr unsigned kStride = 160;
    std::array<int16_t, (Input::kFrames - 1) * kStride + kFrame> pcm;
    std::ifstream audio(argv[1], std::ios::binary);
    if (!audio.read(reinterpret_cast<char*>(pcm.data()), sizeof(pcm)) || audio.peek() != EOF) return 2;
    auto input = std::make_shared<Input>();
    input->params = {std::stof(argv[2]), std::stoi(argv[3])};
    arm::app::AsrPreProcess frontend(input, 13, Input::kFrames, kFrame, kStride);
    if (!frontend.DoPreProcess(pcm.data(), pcm.size())) return 1;
    std::ofstream out(argv[4], std::ios::binary);
    return out.write(reinterpret_cast<const char*>(input->bytes.data()), input->bytes.size()) ? 0 : 1;
}
