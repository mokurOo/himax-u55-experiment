# Himax Grove Vision AI V2 固件复现

在 Ubuntu 24.04 x86-64 上，使用 `Seeed_Grove_Vision_AI_Module_V2` 的 `d3265e2` 和 Arm GNU 13.3.1，构建并打包默认的 `allon_sensor_tflm`。该应用内置 Person Detection 模型。Corstone-300 的运行方法见 [FVP_REPRO.md](FVP_REPRO.md)。

## 构建并打包

先用 `git -C Seeed_Grove_Vision_AI_Module_V2 submodule status --recursive` 确认 CMSIS-CV 已初始化。若状态行以 `-` 开头，在工作区运行 `git -C Seeed_Grove_Vision_AI_Module_V2 submodule update --init --recursive`。

在 WSL Bash 中执行整段。SDK 的 Make 规则会回写预置库，所以先把这些库复制到产物目录，并通过 `PREBUILT_LIB` 指向该副本。镜像也在临时目录中打包。

```bash
(
  set -euo pipefail
  cd "$HOME/documents/himax_test"
  unset LD_LIBRARY_PATH PYTHONHOME
  export PATH="$HOME/arm-gnu-toolchain-13.3.rel1-x86_64-arm-none-eabi/bin:$PATH"
  arm-none-eabi-gcc -dumpfullversion

  sdk="$PWD/Seeed_Grove_Vision_AI_Module_V2"
  out="${HIMAX_FIRMWARE_OUT:-$PWD/artifacts/himax-firmware/allon_sensor_tflm}"
  elf="obj_epii_evb_icv30_bdv10/gnu_epii_evb_WLCSP65/EPII_CM55M_gnu_epii_evb_WLCSP65_s.elf"
  mkdir -p "$out/prebuilt"
  out=$(realpath "$out")
  cp -a "$sdk/EPII_CM55M_APP_S/prebuilt_libs/gnu/." "$out/prebuilt/"

  if ! make -C "$sdk/EPII_CM55M_APP_S" -j8 APP_TYPE=allon_sensor_tflm \
    OUT_DIR_ROOT="$out" PREBUILT_LIB="$out/prebuilt/" > "$out/build.log" 2>&1; then
    tail -n 40 "$out/build.log"
    exit 1
  fi

  stage=$(mktemp -d)
  trap 'rm -rf -- "$stage"' EXIT
  cp -a "$sdk/we2_image_gen_local/." "$stage/"
  install -m 0644 "$out/$elf" "$stage/input_case1_secboot/${elf##*/}"
  if ! (cd "$stage" && ./we2_local_image_gen project_case1_blp_wlcsp.json) \
    > "$out/package.log" 2>&1; then
    tail -n 40 "$out/package.log"
    exit 1
  fi
  test -s "$stage/output_case1_sec_wlcsp/output.img"
  install -m 0644 "$stage/output_case1_sec_wlcsp/output.img" "$out/output.img"

  cd "$out"
  arm-none-eabi-readelf -A "$elf" | grep 'Tag_CPU_name'
  grep -F 'IMAGE GEN DONE' package.log
  ls -lh output.img
  sha256sum "$elf" output.img > SHA256SUMS
  sha256sum -c SHA256SUMS
)
```

## 产物

默认写入 [`artifacts/himax-firmware/allon_sensor_tflm/`](artifacts/himax-firmware/allon_sensor_tflm/)，可用 `HIMAX_FIRMWARE_OUT` 指定新的产物目录。`build.log` 记录构建和链接布局，`package.log` 记录镜像打包。已验证的 `output.img` 为 **569,344 字节（556 KiB）**。默认模型随固件打包，实板首次验证可直接用 `output.img`。本笔记覆盖主机侧构建和打包，实板启动仍待验证。

[Himax 官方 Linux 构建流程](https://github.com/HimaxWiseEyePlus/Seeed_Grove_Vision_AI_Module_V2#build-the-firmware-at-linux-environment)
