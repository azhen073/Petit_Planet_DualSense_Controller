# PetitPad 多手柄动态 HUD 系统 — 详细实施计划

> 分支：`feature/controller-hud`（基于 `feature/dualsense-haptics` `d293b0e`）  
> 目标：在不修改游戏本体、不注入游戏进程、不读取游戏内存、不依赖云端 AI 的前提下，为《星布谷地》构建多手柄（PlayStation / Xbox / Switch）原生质感动态 HUD 系统。

---

## 阶段总览与交付映射

| 阶段 | 核心交付模块 | 验收标准 |
| --- | --- | --- |
| **Phase 0：审计与调研** | `docs/HUD_ARCHITECTURE_AUDIT.md`、`docs/HUD_THIRD_PARTY_RESEARCH.md`、`docs/HUD_IMPLEMENTATION_PLAN.md`、回归基线（287 tests） | 完成源码审查与第三方许可证核查，分支建立且不覆盖用户改动 |
| **Phase 1：统一抽象、图标库与共享核心** | `gamepad/event_bus.py`、`gamepad/context_manager.py`、`gamepad/controller_abstraction.py`、`gamepad/glyph_provider.py`、`gamepad/input_mode.py`、`assets/glyphs/*` | 物理按键三层映射、三套手柄 SVG（含 Switch/Xbox ABXY 物理区分）、虚拟设备不确定性检测、多手柄防抖切换、真假键鼠区分 |
| **Phase 2：非注入式透明覆盖层（C++20 原生）** | `native/hud_overlay.cpp`、`scripts/build_hud_native.ps1` → `build/hud/PetitHud.dll`、`gamepad/hud_overlay.py` | Win32 `WS_EX_LAYERED \| TRANSPARENT \| NOACTIVATE \| TOOLWINDOW \| TOPMOST` + `WDA_EXCLUDEFROMCAPTURE` + D3D11/D2D/DWrite/DirectComposition 60 FPS 渲染、DPI/多屏/窗口跟随/最小化隐藏、编辑态显式退出 |
| **Phase 3：HUD 配置、固定/情境/混合引擎** | `gamepad/hud_config.py`、`gamepad/hud_engine.py`、`gamepad/hud_service.py` | Mode A（固定布局）、Mode C（动态情境）、Hybrid 混合模式；实时绑定同步、按键高亮、长按进度环、组合键徽章、异常隔离、原子配置读写与导入导出 |
| **Phase 4：本地窗口捕获、模板识别与原位覆盖** | `gamepad/hud_capture.py`、`gamepad/hud_recognition.py`、`tools/screenshot_capture/`、`tools/template_editor/` | 窗口限定采集、多尺度 ZNCC 模板匹配（OpenCV/NumPy 双轨）、连续帧确认、目标生命周期与平滑、Mode B 不透明/半透明/动态背景原位覆盖 |
| **Phase 5：HUD 工作台与可视化布局编辑器** | `ui/hud.css`、`ui/hud.js`、`gamepad/ui.py` 新增 `/api/hud/*` 路由 | 融入白蓝工作台，提供全局设置、实时预览（明确区分真实运行态）、可视化拖拽布局编辑器（归一化坐标/锚点/撤销重做/多场景/导入导出）与实测调试页 |
| **Phase 6：触觉联动、全量测试与性能压测** | `gamepad/daemon.py` 集成、`tests/test_hud_*.py`、`scripts/benchmark_hud.py` | 共享 `ContextManager` 与事件总线；验证 HUD 故障不影响输入与触觉；执行单元测试、多分辨率/DPI/窗口测试与实测基准 |
| **Phase 7：EXE 打包与全套技术文档** | 更新 `scripts/build_exe.ps1`、`scripts/verify_windows_bundle.py` 及剩余 7 份 `docs/*.md` | 成功产出并通过归档校验的 `PetitPad.exe` 与 `PetitPad-Lite.exe`，诚实记录待实体手柄/实机游戏验证项 |

---

## 模块落地路径规划（渐进式重构）

遵循「不机械搬动全部旧文件」原则，在 `gamepad/` 与现有目录结构上平滑扩展：

```text
PetitPad/
├── native/
│   ├── audio.cpp / dsp.cpp               # 既有 DualSense 音频与 DSP
│   └── hud_overlay.cpp                   # 新增：D3D11 + D2D + DWrite + DirectComposition 覆盖层 + 窗口捕获
├── gamepad/
│   ├── event_bus.py                      # 新增：轻量有界线程安全事件总线
│   ├── context_manager.py                # 新增：统一游戏场景状态机（共享给 Input/Haptic/HUD）
│   ├── controller_abstraction.py         # 新增：统一物理按键、设备能力、ControllerDetector、BindingResolver
│   ├── input_mode.py                     # 新增：手柄 vs 真实键鼠自动切换（过滤 PetitPad 合成输入）
│   ├── glyph_provider.py                 # 新增：SVG/PNG 图标提供器、主题/状态/自定义图标包
│   ├── hud_config.py                     # 新增：版本化 HUD 配置、验证、备份迁移与原子存储
│   ├── hud_overlay.py                    # 新增：PetitHud.dll ctypes 绑定、窗口跟踪与帧推送
│   ├── hud_capture.py                    # 新增：目标游戏窗口本地画面捕获（排除自身覆盖层）
│   ├── hud_recognition.py                # 新增：多尺度模板匹配、目标跟踪与背景采样原位覆盖策略
│   ├── hud_service.py                    # 新增：HUD 总控服务（固定/覆盖/情境/混合 + 线程隔离 + 指标采集）
│   ├── sink.py                           # 局部增强：dwExtraInfo 签名、窗口详细矩形/DPI/最小化状态查询
│   ├── daemon.py                         # 局部集成：接入 ContextManager、EventBus、HudService 与 FeedbackService 联动
│   └── ui.py                             # 局部集成：注入 ui/hud.css & ui/hud.js，暴露 /api/hud/* 本地 API
├── assets/
│   ├── glyphs/
│   │   ├── playstation/{dualsense,dualshock}/
│   │   ├── xbox/
│   │   ├── switch/{pro_controller,joycon}/
│   │   ├── keyboard/
│   │   ├── mouse/
│   │   └── common/
│   └── ui_templates/                     # 内置模板清单（含规范格式与示例元数据）
├── ui/
│   ├── hud.css                           # 新增：白蓝工作台 HUD 页面样式（Windows 专属注入）
│   └── hud.js                            # 新增：设置面板、实时预览、可视化布局编辑器、调试页
├── tools/
│   ├── screenshot_capture/               # 新增：用户主动启用的游戏窗口截图采样工具
│   └── template_editor/                  # 新增：键盘提示模板裁剪、标注与校验工具
├── scripts/
│   ├── build_hud_native.ps1              # 新增：MSVC C++20 编译 PetitHud.dll
│   ├── benchmark_hud.py                  # 新增：HUD 渲染、绑定解析、识别与切换实测压测脚本
│   ├── build_exe.ps1                     # 局部更新：打包 PetitHud.dll、glyphs、hud UI（保留用户 NativeVariant）
│   └── verify_windows_bundle.py          # 局部更新：校验 HUD 资源完整性
└── tests/
    ├── test_hud_abstraction.py
    ├── test_hud_config_and_context.py
    ├── test_hud_recognition_and_capture.py
    └── test_hud_service_and_api.py
```

---

## 风险控制与明确限制

1. **无实机《星布谷地》与无实体手柄环境边界**：所有自动化测试均采用确定性模拟输入、合成帧与离线截图夹具；**绝不虚构游戏内截图、真实游戏识别准确率或实体硬件实测数据**，所有需实机确认项将在 `docs/HUD_TEST_REPORT.md` 与最终交付清单中单独列出。
2. **独占全屏兼容性**：第一阶段明确定位支持**窗口化**与**无边框全屏**；DWM 外部覆盖层无法突破真正独占全屏的硬件 flip model，不宣称必然支持。
3. **热路径零阻塞**：120 Hz 输入主循环不等待渲染或识别锁；HUD 线程任何异常仅降级自身并记录诊断日志，绝不影响按键映射和触觉反馈。
