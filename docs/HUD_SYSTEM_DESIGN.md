# PetitPad 多手柄动态 HUD — 总体系统设计文档

> 对应分支：`feature/controller-hud`  
> 适用范围：Windows 11 / Windows 10 桌面端《星布谷地》（*Petit Planet*）非注入式手柄适配工作台。

---

## 1. 四大协作核心引擎架构

PetitPad 在原有输入映射与 DualSense 触觉反馈基础上，扩展形成了四个独立但协同的核心引擎，由共享 `Application Core` 统一维护状态事实源：

```text
PetitPad Application
│
├── Application Core
│   ├── EventBus              (gamepad/event_bus.py — 线程安全、异常隔离、有界历史)
│   ├── ContextManager        (gamepad/context_manager.py — 统一游戏场景状态机)
│   ├── Device Manager        (gamepad/devices.py + gamepad/controller_abstraction.py)
│   └── Config Managers       (bindings.json / config.json / haptics.json / feedback / hud_config.json)
│
├── Input Engine
│   ├── Controller Detection  (XInput + Native HID + WinMM + ControllerDetector)
│   ├── Input Normalization   (gamepad/engine.py + gamepad/touchpad.py)
│   ├── Binding Resolver      (gamepad/bindings.py + BindingResolver)
│   └── Game Input Mapping    (gamepad/sink.py — Win32 SendInput + PETITPAD_EXTRA_INFO 打标)
│
├── Perception Engine
│   ├── Game Process & Window (gamepad/sink.py: find_game_window / game_window_metrics)
│   ├── Audio Capture & DSP   (native/audio.cpp + dsp.cpp → PetitAudio.dll)
│   ├── Screen Capture        (native/hud_overlay.cpp: hud_capture_window_roi + hud_capture.py)
│   ├── UI & Menu Detection   (gamepad/menu_detection.py + gamepad/hud_recognition.py)
│   └── Input Mode Detector   (gamepad/input_mode.py — Win32 Raw Input 区分真假键鼠)
│
├── Haptic Engine
│   ├── Rumble & Adaptive     (gamepad/feedback_device.py + feedback_mixer.py)
│   └── Audio Haptics Service (gamepad/feedback_service.py — 确认游戏事件回传 ContextManager)
│
└── HUD Engine
    ├── Glyph Provider        (gamepad/glyph_provider.py + assets/glyphs/)
    ├── Layout & Context HUD  (gamepad/hud_engine.py — 固定/情境/混合排版 + 长按环)
    ├── Native Overlay        (native/hud_overlay.cpp → PetitHud.dll, D3D11+D2D+DWrite+DComp)
    ├── Service Coordinator   (gamepad/hud_service.py — 独立线程 + 故障隔离)
    └── HUD Workbench UI      (ui/hud.css + ui/hud.js + /api/hud/*)
```

---

## 2. 单一事实源与触觉联动机制

- **严禁冲突状态机**：`ContextManager` 汇总五类输入源：
  1. `manual_override`（工作台调试手动钉住）
  2. `menu_detection`（`MenuCapture` 双帧确认的 `bag` / `bag_item` / `dialog` / `dialog_continue`）
  3. `input_event` / `manual_mode`（用户长按 `←` 切换的 `BUILDING` 建造模式、按住工具环 `TOOL_SELECTION`、种植操作 `FARMING`、地图 `MAP`）
  4. `audio_event`（`FeedbackService.detector.match()` 确认的真实音频事件如 `FishingBite` / `FishingPull` / `Watering` / `Planting`）
  5. `visual_detection`（模板识别提示，须连续确认 `>= 2` 帧且设 TTL 超时）
- **输入安全红线**：视觉识别提案**绝不允许静默修改用户的实际键位映射**。当视觉识别与用户主动进入的操作模式（例如 `BUILDING`）冲突时，`ContextManager` 保留权威模式并将冲突写入 `conflicts` 日志供调试页审查。
- **跨引擎联动**：
  - `Daemon`（Input Engine）负责驱动权威输入状态与 `BindingStore`；
  - `FeedbackService`（Haptic Engine）通过 `on_game_event` 回调向 `ContextManager` 上报已确认的游戏音频事件；
  - `HudService`（HUD Engine）订阅 `context.scene_changed` 自动失效旧识别缓存，并同步切换情境提示与建造工具组。
  - Xbox / Switch 用户无需 DualSense 硬件，同样完整享受动态 HUD，硬件触觉能力由 `DeviceCapability` 独立判定。

---

## 3. 线程模型与故障隔离

| 线程名 | 职责 | 节拍 | 阻塞与故障边界 |
| --- | --- | --- | --- |
| 主线程 (`Daemon.run`) | 读手柄、组合键解析、`SendInput` | 120 Hz (`timeBeginPeriod(1)`) | 仅向 `ContextManager` / `HudService` 做 O(1) 状态投递，异常全捕获 |
| `petitpad-monitor` | SetupAPI HID 枚举、`game_status()` | 1.2s / 0.35s | 锁外枚举，不卡 120 Hz 主循环 |
| `petitpad-menu` | 对话/背包导航截屏 | ~8 Hz | 独立异常隔离 |
| `petitpad-feedback` & `Writer` | DualSense WASAPI 音频触觉与 HID 写入 | 100 Hz | 独立线程，与 HUD 互不依赖 |
| `petitpad-hud-sync` | 追踪游戏窗口矩形/DPI、计算布局、推送帧 | ~60 Hz（窗口轮询 ~31 Hz） | 异常写入 `errors` 队列，绝不影响输入与触觉 |
| `petitpad-hud-vision` | 目标窗口采集 + C++20 ZNCC 模板识别 | 1–30 FPS 动态可调 | 仅在开启识别且存在模板时活跃 |
| `PetitHud.dll` 原生线程 | Win32 消息循环 + D3D11/D2D/DComp 60 FPS 渲染 | 60 Hz（高精可等待定时器） | 隐藏态 30 ms 低功耗睡眠（零 GPU 绘制） |
| `petitpad-raw-input` | Win32 `WM_INPUT` (`RIDEV_INPUTSINK`) 硬件键鼠监测 | 事件驱动 | 仅读 `RAWINPUTHEADER.hDevice != NULL`，无全局钩子 |
| `petitpad-ui` | `127.0.0.1` 本地工作台 HTTP API | 按请求 | Host / Origin / Sec-Fetch-Site 同源保护 |

---

## 4. 真假键鼠输入切换设计（`gamepad/input_mode.py`）

- PetitPad 的核心工作方式是通过 `SendInput` 将手柄转换为键鼠事件；若直接用 `GetLastInputInfo()` 或常规键盘轮询判断玩家是否在用键鼠，会把手柄映射出的 WASD / 视角移动误判为键鼠输入，导致 HUD 闪烁消失。
- 本系统采用**双重硬隔离**：
  1. `InputSink` 为所有模拟 `KEYBDINPUT` / `MOUSEINPUT` 写入 `dwExtraInfo = PETITPAD_EXTRA_INFO (0x50504144)`；
  2. 后台非注入消息窗口注册标准 Win32 Raw Input（`WM_INPUT` + `RIDEV_INPUTSINK`），Windows 内核对全部 `SendInput` 合成事件恒置 `RAWINPUTHEADER.hDevice == NULL`，仅对真实物理键鼠填入非空设备句柄。
  3. 叠加物理鼠标 24 px/250 ms 防抖窗口与 350 ms 切换冷却，以及用户手动锁定模式（`auto` / `controller` / `kbm`）。

---

## 5. 配置文件与版本兼容（`hud_config.json`）

- 配置文件与 `bindings.json` / `config.json` 共用 `storage_paths.persistent_path("hud_config.json")`：源码运行存于项目根目录，打包 EXE 存于 `%LOCALAPPDATA%\PetitPad\hud_config.json`。
- 采用 schema `version: 1`、逐字段边界钳制、原子写入（临时文件 + `fsync` + `os.replace`）；遇到损坏 JSON 时自动备份为 `.corrupt-<ts>.bak` 并回退默认值，绝不阻断启动。
- 布局坐标采用 `[0, 1]` 归一化坐标与窗口锚点，完整支持跨分辨率、跨 DPI、分场景保存与 JSON 导入/导出。
