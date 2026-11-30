#!/usr/bin/env bash
set -euo pipefail

workspace=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
dependencies="$workspace/.himax-deps"
himax="$workspace/ML_FVP_EVALUATION"
mlek="$dependencies/mlek-22.02"
output="$workspace/artifacts/person-detection"
fvp_dir=${HIMAX_FVP:-"$HOME/FVP_Corstone_SSE-300"}
gcc_bin=${HIMAX_GCC:-"$HOME/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin"}
vela="$dependencies/venv-vela/bin/vela"
fvp="$fvp_dir/models/Linux64_GCC-9.3/FVP_Corstone_SSE-300_Ethos-U55"

unset LD_LIBRARY_PATH PYTHONHOME
export PATH="$dependencies/venv-mlek/bin:$gcc_bin:$PATH"
mkdir -p "$output/vela"
samples="$himax/resources/img_person_detect/samples"
labels="$himax/resources/img_person_detect/labels/labels_person_detect_96.txt"
original_model="$himax/vela/img_person_detect/person_int8_model.tflite"

lcd=false
if [[ ${1:-} == --lcd ]]; then
  lcd=true
  shift
fi
variants=("$@")
if $lcd && (( $# > 1 )); then
  printf 'Usage: %s --lcd [official-npu|rebuilt-npu|cpu]\n' "$0" >&2
  exit 2
elif $lcd && (( $# == 0 )); then
  variants=(rebuilt-npu)
elif (( $# == 0 )); then
  variants=(official-npu rebuilt-npu cpu)
fi

"$vela" --accelerator-config ethos-u55-64 \
  --config "$himax/vela/himax_vela.ini" --system-config My_Sys_Cfg \
  --memory-mode My_Mem_Mode_Parent --output-dir "$output/vela" \
  "$original_model" > "$output/vela/compile.log" 2>&1

# LCD mode shows the first image. Batch mode runs the entire sample set.
if $lcd; then
  menu_option=1
  build_suffix=lcd
else
  menu_option=3
  build_suffix=batch
fi
cat > "$output/menu-input.c" <<'EOF'
#include <stdio.h>

unsigned int __wrap_GetLine(char *input, unsigned int size)
{
    static int command_sent;
    if (!command_sent && size >= 2) {
        input[0] = FVP_MENU_OPTION;
        input[1] = '\0';
        command_sent = 1;
        return 1;
    }

    puts("HIMAX_FVP_BATCH_COMPLETE");
    fflush(stdout);
    for (;;) {
        __asm__ volatile("wfi");
    }
}
EOF
menu_object="$output/menu-input-$build_suffix.o"
arm-none-eabi-gcc -mcpu=cortex-m55 -mthumb -mfloat-abi=hard -Os \
  "-DFVP_MENU_OPTION='$menu_option'" -c "$output/menu-input.c" -o "$menu_object"

for variant in "${variants[@]}"; do
  npu_options=(-DETHOS_U_NPU_ENABLED=ON -DETHOS_U_NPU_CONFIG_ID=H64)
  case "$variant" in
    official-npu) model="$himax/vela/img_person_detect/person_int8_model_vela_mac64.tflite" ;;
    rebuilt-npu) model="$output/vela/person_int8_model_vela.tflite" ;;
    cpu)
      model="$original_model"
      npu_options=(-DETHOS_U_NPU_ENABLED=OFF)
      ;;
    *) printf 'Unknown build variant: %s\n' "$variant" >&2; exit 2 ;;
  esac

  build="$output/build-$variant-$build_suffix"
  mkdir -p "$build"
  if [[ ! -e "$build/pyenv" ]]; then
    ln -s "$dependencies/venv-mlek" "$build/pyenv"
  fi
  cmake -S "$mlek" -B "$build" -DUSE_CASE_BUILD=img_person_detect \
    "${npu_options[@]}" -DTENSORFLOW_LITE_MICRO_CLEAN_BUILD=OFF \
    "-DCMAKE_EXE_LINKER_FLAGS=-Wl,--wrap=GetLine \"$menu_object\"" \
    "-DUSE_CASES_SEARCH_DIR_LIST=$himax/source/use_case" \
    "-Dimg_person_detect_FILE_PATH=$samples" \
    "-Dimg_person_detect_LABELS_TXT_FILE=$labels" \
    "-Dimg_person_detect_MODEL_TFLITE_PATH=$model" \
    > "$build/configure.log" 2>&1 || { tail -40 "$build/configure.log"; exit 1; }
  cmake --build "$build" --parallel 6 > "$build/build.log" 2>&1 || {
    tail -60 "$build/build.log"
    exit 1
  }

  if $lcd; then
    # Leave the LCD running after inference. Keep UART output in a file.
    set +eu
    source "$fvp_dir/scripts/runtime.sh"
    set -eu
    exec "$fvp" -a "$build/bin/ethos-u-img_person_detect.axf" \
      -C ethosu.num_macs=64 -C mps3_board.visualisation.disable-visualisation=0 \
      -C mps3_board.telnetterminal0.start_telnet=0 \
      -C mps3_board.telnetterminal1.start_telnet=0 \
      -C mps3_board.telnetterminal2.start_telnet=0 \
      -C mps3_board.telnetterminal5.start_telnet=0 \
      -C "mps3_board.uart0.out_file=$output/$variant.lcd.uart.log" \
      -C mps3_board.uart0.unbuffered_output=1
  fi

  uart="$output/$variant.uart.log"
  (
    # The vendor setup script expects unset variables and a non-matching grep.
    set +eu
    source "$fvp_dir/scripts/runtime.sh"
    set -eu
    timeout 100s "$fvp" -a "$build/bin/ethos-u-img_person_detect.axf" \
      -C ethosu.num_macs=64 -C mps3_board.visualisation.disable-visualisation=1 \
      -C mps3_board.telnetterminal0.start_telnet=0 \
      -C mps3_board.telnetterminal1.start_telnet=0 \
      -C mps3_board.telnetterminal2.start_telnet=0 \
      -C mps3_board.telnetterminal5.start_telnet=0 \
      -C "mps3_board.uart0.out_file=$uart" \
      -C mps3_board.uart0.unbuffered_output=1 \
      -C mps3_board.uart0.shutdown_tag=HIMAX_FVP_BATCH_COMPLETE --simlimit 5
  ) > "$output/$variant.fvp.log" 2>&1 || { tail -40 "$output/$variant.fvp.log"; exit 1; }

  expected=$(find "$samples" -maxdepth 1 -type f -name '*.bmp' | wc -l)
  if ! awk -v expected="$expected" '
    /person_score:/ { ++inferences }
    END { exit inferences != expected }
  ' "$uart"; then
    printf '%s did not finish all %s inferences. See %s\n' "$variant" "$expected" "$uart" >&2
    exit 1
  fi
  if [[ "$variant" != cpu ]]; then
    awk -v expected="$expected" '
      /NPU ACTIVE cycles:/ && $NF > 0 { ++accelerated }
      END { exit accelerated != expected }
    ' "$uart" || { printf 'Missing NPU cycles in %s\n' "$uart" >&2; exit 1; }
  fi
  printf '%s passed (%s images)\n' "$variant" "$expected"
done
