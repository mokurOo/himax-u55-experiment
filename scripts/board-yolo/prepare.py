# SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
# SPDX-License-Identifier: Apache-2.0
"""Create an SDK overlay for fixed validation, camera performance, preview, or membw."""
from pathlib import Path
import shutil
import sys
import os
import re

root, destination, model, mode = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
model_dir = Path(os.environ.get('WE2_MODEL_DIR', root / 'models/compiled'))
fixture_dir = Path(os.environ.get('WE2_FIXTURE_DIR', root / 'baselines/fixtures'))
app = root / 'Seeed_Grove_Vision_AI_Module_V2/EPII_CM55M_APP_S'
scenario = destination / 'app/scenario_app/tflm_yolov8_pose'
scenario.mkdir(parents=True, exist_ok=True)
for parent, target, skip in (
    (app, destination, 'app'),
    (app / 'app', destination / 'app', 'scenario_app'),
    (app / 'app/scenario_app', destination / 'app/scenario_app', 'tflm_yolov8_pose'),
):
    for entry in parent.iterdir():
        if entry.name != skip:
            link = target / entry.name
            if not link.exists():
                link.symlink_to(entry, target_is_directory=entry.is_dir())
shutil.copytree(app / 'app/scenario_app/tflm_yolov8_pose', scenario, dirs_exist_ok=True)

mode_map = dict(fixed=0, perf=1, preview=2)
mode_id = 3 if model == 'membw' else mode_map[mode]
extra_defs = ''
if model == 'qrcode-pruned-sram':
    sram_model = model_dir / 'qrcode-pruned-sram.tflite'
    extra_defs = f'#define SRAM_MODEL_BYTES {sram_model.stat().st_size}U\n'
(scenario / 'experiment_mode.h').write_text(f'#define EXPERIMENT_MODE {mode_id}\n{extra_defs}')
shutil.copy2(root / 'scripts/board-yolo/experiment.hpp', scenario / 'experiment.hpp')

p = scenario / 'tflm_yolov8_pose.c'
s = p.read_text()

if model == 'membw':
    shutil.copy2(root / 'scripts/board-yolo/we2_membw.cpp', scenario / 'cvapp_yolov8_pose.cpp')
    a = s.index('\tif(g_use_case == 0) {', s.index('int tflm_yolov8_pose_app'))
    s = s[:a] + '''    if (cv_yolov8_pose_init(true, true, YOLOV8_POSE_FLASH_ADDR) != 0) return -1;
    if (cv_yolov8_pose_run(NULL) != 0) return -1;
    return 0;
}
'''
else:
    configs = {
        'pose': {
            'source': 'scripts/hand-pose/we2_fixed_pose.cpp',
            'inc': 'artifacts/hand-pose/hand_pose_fixture.inc',
            'inc_name': 'hand_pose_fixture.inc',
            'section': '.hand_pose_fixture',
            'in_w': 'kEdge',
            'in_h': 'kEdge',
            'gray': 'false',
        },
        'qrcode': {
            'source': 'scripts/qrcode/we2_fixed_qrcode.cpp',
            'inc': 'artifacts/qrcode/qrcode_fixture.inc',
            'inc_name': 'qrcode_fixture.inc',
            'section': '.qrcode_fixture',
            'in_w': 'kWidth',
            'in_h': 'kHeight',
            'gray': 'true',
        },
        'qrcode-pruned': {
            'source': 'scripts/qrcode-pruned/we2_fixed_qrcode_pruned.cpp',
            'inc': 'artifacts/qrcode-pruned/qrcode_pruned_fixture.inc',
            'inc_name': 'qrcode_pruned_fixture.inc',
            'section': '.qrcode_pruned_fixture',
            'in_w': 'kWidth',
            'in_h': 'kHeight',
            'gray': 'true',
        },
        'qrcode-pruned-sram': {
            'source': 'scripts/qrcode-pruned-sram/we2_fixed_qrcode_pruned_sram.cpp',
            'inc': 'artifacts/qrcode-pruned/qrcode_pruned_fixture.inc',
            'inc_name': 'qrcode_pruned_fixture.inc',
            'section': '.qrcode_pruned_fixture',
            'in_w': 'kWidth',
            'in_h': 'kHeight',
            'gray': 'true',
        },
    }
    cfg = configs[model]
    source = (root / cfg['source']).read_text()
    if model.startswith('qrcode-pruned'):
        arena_kib = int(os.environ.get('WE2_QR_ARENA_KIB', '192'))
        if arena_kib not in (192, 320):
            raise ValueError('WE2_QR_ARENA_KIB must be 192 (new) or 320 (historical)')
        source = re.sub(r'constexpr size_t kArenaSize = 0x[0-9a-fA-F]+;',
                        f'constexpr size_t kArenaSize = {arena_kib * 1024};', source)
    if '#include "experiment.hpp"' not in source:
        source = '#include "experiment.hpp"\n' + source
    first = source.index('__attribute__((section(')
    end = source.index('\n\nethosu_driver', first)
    source = source[:first] + '#if EXPERIMENT_MODE == 0\n' + source[first:end] + '\n#endif\n' + source[end:]
    if 'experiment::Init()' not in source:
        source = source.replace(
            '    interpreter = &modelInterpreter;',
            '    if (!experiment::Init()) return -1;\n    interpreter = &modelInterpreter;',
        )
    run = source.index('int cv_yolov8_pose_run(')
    pre = source.index('    auto* input =', run)
    invoke = source.index('    if (interpreter->Invoke()', pre)
    original = source[pre:invoke]
    in_w, in_h, gray = cfg['in_w'], cfg['in_h'], cfg['gray']
    source = source[:pre] + f'''    const uint32_t start = experiment::Now();
#if EXPERIMENT_MODE == 0
{original}#else
    if (!experiment::FillCamera(interpreter->input(0)->data.raw, {in_w}, {in_h}, {gray})) return -1;
#endif
    experiment::SnapshotInput(interpreter->input(0)->data.raw, MODEL_IN_W, MODEL_IN_H, MODEL_GRAY);
    const uint32_t afterPre = experiment::Now();
    experiment::BeginInvoke();
''' + source[invoke:]
    post = (
        source.index('\n\n    const auto* boxes', run)
        if model == 'pose'
        else source.index('    ReportTopDetection();', run)
    )
    source = (
        source[:post]
        + f'\n    const uint32_t afterInvoke = experiment::Now();\n    experiment::BeginFrame("{model}", MODEL_IN_W, MODEL_IN_H);\n'
        + source[post:]
    )
    if model == 'pose':
        source = source.replace(
            '    if (scores[best] >= 0.25f) {',
            '    if (experiment::ShouldReportDetection() && scores[best] >= 0.25f) {',
        ).replace(
            '    } else {\n        xprintf("HAND_POSE_COMPLETE',
            '    } else if (experiment::ShouldReportDetection()) {\n        xprintf("HAND_POSE_COMPLETE',
        )
    else:
        source = source.replace(
            '    if (bestClass < 0) {',
            '    if (!experiment::ShouldReportDetection()) return;\n    if (bestClass < 0) {',
        )
    endrun = source.index('    return 0;', source.index('experiment::BeginFrame', run))
    source = source[:endrun] + '''    const uint32_t afterPost = experiment::Now();
    experiment::FinishFrame(start, afterPre, afterInvoke, afterPost, interpreter->input(0)->data.raw, MODEL_IN_W, MODEL_IN_H, MODEL_GRAY);
''' + source[endrun:]
    source = (
        source.replace('MODEL_IN_W', in_w)
        .replace('MODEL_IN_H', in_h)
        .replace('MODEL_GRAY', gray)
    )
    (scenario / 'cvapp_yolov8_pose.cpp').write_text(source)

    if mode == 'fixed':
        shutil.copy2(fixture_dir / str(cfg['inc']).removeprefix('artifacts/'), scenario / cfg['inc_name'])
        linker = scenario / 'TFLM_yolov8_pose_S_only.ld'
        linker.write_text(
            linker.read_text().replace(
                '* (.rodata.g_person_detect_model_data)',
                f"* (.rodata.g_person_detect_model_data)\n        *({cfg['section']})",
            )
        )

    s = s.replace(
        'void pinmux_init();',
        'void pinmux_init();\nvoid experiment_set_pmu_group(uint32_t group);\nvoid experiment_set_axi_mode(uint32_t mode);\nvoid experiment_mark_frame_ready(void);\nvoid experiment_mark_retrigger(void);',
        1,
    )
    a = s.index('\tif(g_use_case == 0) {', s.index('int tflm_yolov8_pose_app'))
    if mode == 'fixed':
        if model == 'qrcode-pruned-sram':
            s = s[:a] + '''    if (cv_yolov8_pose_init(true, true, YOLOV8_POSE_FLASH_ADDR) != 0) return -1;
    for (int sweep = 0; sweep < 2; ++sweep) {
        experiment_set_axi_mode(sweep == 0 ? 1U : 0U);
        for (uint32_t pmu_group = 0; pmu_group < 4; ++pmu_group) {
            experiment_set_pmu_group(pmu_group);
            if (cv_yolov8_pose_run(NULL) != 0) return -1;
        }
    }
    return 0;
}
'''
        else:
            s = s[:a] + '''    if (cv_yolov8_pose_init(true, true, YOLOV8_POSE_FLASH_ADDR) != 0) return -1;
    for (uint32_t pmu_group = 0; pmu_group < 4; ++pmu_group) {
        experiment_set_pmu_group(pmu_group);
        if (cv_yolov8_pose_run(NULL) != 0) return -1;
    }
    return 0;
}
'''
    else:
        s = s[:a] + '''    if (cv_yolov8_pose_init(true, true, YOLOV8_POSE_FLASH_ADDR) != 0) return -1;
    app_start_state(APP_STATE_YOLOV8_POSE);
    return 0;
}
'''
        a = s.index('\t\thx_drv_swreg_aon_get_appused1(&judge_case_data);', s.index('if(g_frame_ready == 1)'))
        b = s.index('\n\t}\n', s.index('//recapture image', a))
        s = s[:a] + '''        experiment_mark_frame_ready();
        cisdp_get_jpginfo(&jpeg_sz, &jpeg_addr);
        if (cv_yolov8_pose_run(&algoresult_yolov8_pose) != 0) {
            xprintf("WE2_ERROR frame inference stopped\\r\\n");
            return;
        }
        experiment_mark_retrigger();
        sensordplib_retrigger_capture();''' + s[b:]
        # Force the same QVGA pipeline in both modes, independent of retained selector state.
        a = s.index('#ifdef UART_SEND_ALOGO_RESEULT', s.index('void app_start_state(APP_STATE_E state)\n{'))
        b = s.index('\tevent_handler_init();', a)
        s = s[:a] + '''    if(cisdp_dp_init(true, SENSORDPLIB_PATH_INT_INP_HW5X5_JPEG,
        dp_app_cv_yolov8_pose_eventhdl_cb, 4, APP_DP_RES_RGB640x480_INP_SUBSAMPLE_2X) < 0) {
        xprintf("DATAPATH Init fail\\r\\n");
        return;
    }
''' + s[b:]

s = '\n'.join(line for line in s.split('\n') if 'SENSORDPLIB_STATUS_XDMA_FRAME_READY %d' not in line)
p.write_text(s)
# Quiet per-frame SDK instrumentation. Preview and performance share capture settings.
p = scenario / 'common_config.h'
p.write_text(p.read_text().replace('#define FRAME_CHECK_DEBUG\t1', '#define FRAME_CHECK_DEBUG\t0'))
