# PetitPad 多手柄动态 HUD 系统 — 现有项目架构审计报告

> 审计基准分支：`feature/dualsense-haptics` (`d293b0e`) → 新建功能分支 `feature/controller-hud`  
> 回归基线：`.\.venv\Scripts\python.exe -m unittest discover -s tests -q` → **287 项全部通过（14.799s）**  
> 仓库规范检查：未发现 `AGENTS.md`；已完整核对 `README.md`、构建脚本、`docs/HAPTICS_*.md`、全部核心 Python/C++/UI 源码。  
> 环境已加载的相关 Skills：`impeccable`、`emil-design-eng`、`design-taste-frontend`、`animate`、`animation-performance`、`managing-python-dependencies`（未虚构任何不存在的 Skill）。

---

## 1. Git 工作区与分支关系审计

- `main` (`54578e6`) 仅含基础多协议手柄映射与菜单导航；
- `feature/dualsense-haptics` (`d293b0e`) 领先 `main` 6 个提交，已完整交付 Windows DualSense USB 4 声道触觉音频引擎（`native/audio.cpp`、`native/dsp.cpp` → `PetitAudio.dll`、`gamepad/feedback_*.py`、`assets/haptics/*/*.json`、`ui/feedback.{css,js}`）；
- **分支策略**：从 `feature/dualsense-haptics` 切出独立分支 `feature/controller-hud`，直接复用已有触觉引擎与白蓝新版工作台，避免重复构建设备管理与状态发布链路。
- **未提交保护**：工作区存在用户原有的 `README.md`、`scripts/build_exe.ps1` 改动及未跟踪原型目录（`native-gamepad-prototype/`、`dist-native-v3/`、`dist-native-v4/`、`petitpad_*_entry.py`、`tools/extract_resource`、`tools/ilspycmd`）。开发过程中严格保留用户改动，绝不覆盖，且标准 HUD 构建不打包任何注入载荷。

---

## 2. 12 项核心架构审查结论（以实际源码为准）

### 2.1 当前手柄设备识别机制（`gamepad/devices.py`, `gamepad/profiles.py`, `gamepad/model.py`）
- **现状**：
  - `list_hid_pads()` 使用 `setupapi.dll` + `hid.dll` (`HidD_GetAttributes`, `HidD_GetProductString`, `HidD_GetManufacturerString`, `HidD_GetSerialNumberString`, `HidP_GetCaps`) 枚举 `UsagePage=0x01, Usage=0x04/0x05` 设备，并在产品名缺失时补充查询注册表 `SPDRP_FRIENDLYNAME` / `SPDRP_DEVICEDESC`。
  - `classify_detail(vid, pid, product_name)` 按「品牌关键词 → 官方 VID (`054C` / `057E` / `045E`) → 23 个国产/第三方 VID → 默认 Xbox」四级规则输出 `(Kind, name, vendor, domestic)`。
  - `Device.device_id` 对原生 HID 基于 `serial`/`path` 生成稳定哈希，对 XInput/WinMM 基于 `transport:index`。
- **缺口（HUD 需求）**：
  - 缺少独立的 **`ControllerDetector`** 封装来区分「真实物理设备类型」与「映射后/虚拟控制器类型」（Steam Input / DS4Windows / reWASD 等虚拟 XInput 槽位尚无显式 `confidence` / `uncertain` 标志）；
  - 缺少按**最近有效操作**在多手柄间自动切换 HUD 主题的死区、防抖与冷却机制（现有 `_maybe_switch_xinput_slot` 仅在当前 XInput 槽位 `activity == 0` 时切换，不支持双真机交替操作切换主题）；
  - 尚未区分 PlayStation 子型号图标族（DualSense vs DualShock 4）与 Nintendo Switch 子形态（Pro Controller vs 组合/横握 Joy-Con）。

### 2.2 输入后端现状（XInput / WinMM / 原生 HID）
- **XInput**（`XInputBackend`）：`xinput1_4.dll`（回退 `1_3` / `9_1_0`），4 槽轮询、`dwPacketNumber` 活动度计数、标准电量与双马达震动。
- **原生 HID**（`NativeHidReader`）：非阻塞重叠 `ReadFile` 读线程 + `HidD_GetFeature` / `WriteFile`，直连 Sony DualSense (`0CE6`/`0DF2`/`0CDA`)、DualShock 4 (`05C4`/`09CC`/`0BA0`)、Switch Pro (`2009`)；具备 DualSense 蓝牙简化报告 (`bt-simple`) 检测与自动恢复、8s 零强度保活、触控板双指解析。
- **WinMM**（`WinMMBackend`）：`joyGetNumDevs` / `joyGetDevCapsW` / `joyGetPosEx` 独立探测，带身份去重，不局限于 4 槽。
- **评估**：现有输入链路已在真实《星布谷地》与多款国产/索尼/任天堂手柄上高度打磨，**不应被替换**，HUD 系统应作为只读观察者与抽象消费者挂载其上。

### 2.3 PlayStation / Xbox / Switch 支持现状
- **PlayStation**：DualSense / DualSense Edge / DualShock 4 已有原生 HID 读取与触控板支持；但图标当前仅是 `Profile.glyphs` 中的文字标签（`× ○ □ △`），无 SVG 矢量图标集与 DualSense/DualShock 分型素材。
- **Xbox**：Xbox One / Series 及 20+ 国产品牌全部通过 XInput + 品牌表归入 `Kind.XBOX`。
- **Switch**：Switch Pro (`057E:2009`) 具备原生 HID 读取，且 `EngineConfig.nintendo_confirm_east` 支持东侧确认互换；但 Joy-Con (`057E:2006`/`2007`) 仅有名称表项、缺少组合/单只横握抽象及对应能力模型。

### 2.4 当前按键标识体系（`gamepad/model.py`）
- **积极发现**：`gamepad/model.py` **已经采用物理位置枚举** `Button`（`SOUTH`, `EAST`, `WEST`, `NORTH`, `L1`, `R1`, `L2`, `R2`, `L3`, `R3`, `DPAD_UP/DOWN/LEFT/RIGHT`, `START`, `BACK`, `GUIDE`, `SHARE`, `TOUCHPAD`），而非直接硬编码 A/B/X/Y！
- **缺口**：
  - 尚未提供规范化的跨引擎物理按键 ID 表（`FACE_SOUTH`, `FACE_EAST`, `FACE_WEST`, `FACE_NORTH`, `LEFT_BUMPER`, `RIGHT_BUMPER`, `LEFT_TRIGGER`, `RIGHT_TRIGGER`, `LEFT_STICK`, `RIGHT_STICK`, `LEFT_STICK_PRESS`, `RIGHT_STICK_PRESS`, `DPAD_*`, `MENU`, `VIEW`, `HOME`）及设备专属扩展能力集（`TOUCHPAD`, `TOUCHPAD_PRESS`, `MICROPHONE_MUTE`, `CAPTURE`, `GYROSCOPE`, `ACCELEROMETER`, `PADDLE`）；
  - 缺少统一的 `BindingResolver` 反向索引服务（既能从 `Action -> PhysicalButton[] -> Glyph`，也能从游戏原键鼠输出如 `"F"` / `"TAB"` / `"E"` / `"LCTRL+Z"` 反查当前用户真实绑定的手柄按键及模式 `tap`/`hold`/`long`）。

### 2.5 用户自定义键位配置（`gamepad/bindings.py`, `gamepad/storage_paths.py`）
- `BindingStore` 采用 schema v2（`bindings.json`），支持原子写入（临时文件 + `fsync` + `os.replace`）、打包后自动迁移到 `%LOCALAPPDATA%\PetitPad` 并保留原文件备份、以及 `migrate_legacy_bindings()` v1→v2 迁移。
- **重要约束**：现有 `bindings.json` 已使用 `south/east/l1/...` 物理键名，**无需破坏性重写旧配置**；只需在统一抽象层提供 `Button ↔ PhysicalButton` 无损双向映射，并新增独立版本化 `hud_config.json`（保留备份、自动校验与坏配置恢复）。

### 2.6 场景模式及组合键逻辑（`gamepad/bindings.py`, `gamepad/daemon.py`）
- `ACTION_CATALOG` 定义了 46 项《星布谷地》动作（`core`、`menu`、`build` 三组），涵盖单键、双键组合（`l1+dpad_up`）、等价别名（`west|r1+west`）、短按/长按同键复用（`LONG_PRESS_SECONDS = 0.35`）、建造模式覆盖层（`build_overrides`）及三组建造工具（道路/印花、河流、山体）。
- 现有场景状态散落在 `Daemon._build_mode`、`Daemon._build_tool_group`、`Daemon._mouse_mode`、`Daemon._menu_consuming`、`MenuCapture.latest.layout.kind`（`bag`/`bag_item`/`dialog`/`dialog_continue`）及 `FeedbackService.detector.context` 中，**缺少统一的 `ContextManager` 与事件总线**。

### 2.7 游戏窗口检测机制（`gamepad/sink.py`）
- 已有完善的非注入 Win32 检测：`find_game_window()`、`is_game_foreground()`、`game_audio_pid()`、`game_status()`、`foreground_game_client()`，支持 `PER_MONITOR_AWARE_V2` DPI 感知、强判据（进程名/标题）+ 反作弊间歇拒绝缓存保护、管理员权限与 UIPI 检测。
- **缺口**：
  - `game_status()` 尚未导出 `game_hwnd`、窗口客户区屏幕矩形 `(left, top, right, bottom)`、窗口 DPI (`GetDpiForWindow`)、最小化状态 (`IsIconic`) 与所属显示器索引；
  - `game_status()` 在未找到游戏窗口时漏了 `"game_pid": 0` 字段；
  - `InputSink._key` / `_mouse_button` / `_move` / `_wheel` 的 `dwExtraInfo` 当前均为 `0`，需要打入 PetitPad 专属非零签名（如 `PETITPAD_EXTRA_INFO = 0x50504144`），以便 `InputModeDetector` 精确区分「玩家真实键鼠输入」与「PetitPad 模拟键鼠输入」。

### 2.8 触觉反馈系统的实际开发进度（`gamepad/feedback_*.py`, `native/`）
- **已完成度极高**：`FeedbackService` 独立双线程运行（`petitpad-feedback` + `Writer`），通过 `PetitAudio.dll`（WASAPI 进程树环回采集 + 64 频段 FFT / 步态检测 + 4 声道 DualSense USB 音频触觉输出 + 锁内串行 HID 自适应扳机输出）实现无注入触觉反馈；`Daemon.step()` 通过非阻塞 `feedback.publish(...)` 向其推送当前动作与上下文。
- **复用策略**：新建 `CoreEventBus` + `ContextManager` 作为单一事实源，同时服务于 Input Engine、Haptic Engine（`FeedbackService`）与 HUD Engine（`HudService`）；三者严格异常隔离，HUD 崩溃或停止时输入与触觉不受任何影响。

### 2.9 可复用的游戏感知模块（`gamepad/menu_detection.py`, `gamepad/menu_navigation.py`）
- `MenuCapture` 已在独立后台线程 `petitpad-menu` 中按 ~8 Hz 采集前景游戏窗口并识别 `dialog` / `dialog_continue` / `bag` / `bag_item`（双帧一致防抖）。
- **问题与演进**：
  - `MenuCapture` 使用 `PIL.ImageGrab.grab(bbox=bounds, all_screens=True)`（读取整屏桌面帧缓冲后裁剪），一旦开启透明覆盖层，若覆盖层未设置 `WDA_EXCLUDEFROMCAPTURE`，`ImageGrab` 会把 HUD 一并截进来！
  - 因此必须对覆盖层强制启用 `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)`，同时为 HUD 识别建立独立的窗口定向捕获器（优先 `PrintWindow(PW_CLIENTONLY | PW_RENDERFULLCONTENT)`，仅抓取经校验的游戏 `HWND`，不默认抓整屏、不落盘）。

### 2.10 当前线程模型与性能瓶颈
- 现有线程：
  1. 主线程（`Daemon.run`，120 Hz 绝对截止节拍 + `timeBeginPeriod(1)`）；
  2. `petitpad-ui`（本地 HTTP 工作台）；
  3. `petitpad-monitor`（每 1.2s HID 枚举 + 每 0.35s `game_status`）；
  4. `petitpad-menu`（菜单截屏识别）；
  5. `petitpad-feedback` + `petitpad-hid-writer`（DualSense 触觉渲染与写入）；
  6. 每个原生 HID 设备的 `NativeHidReader` 读线程 + 托盘线程。
- **瓶颈风险**：
  - 绝不能在 120 Hz 主循环内执行任何图像捕获、模板匹配、GDI/D2D 绘制或磁盘 I/O；
  - HUD 必须拥有独立的渲染线程（C++20 60 FPS D2D/DComp 消息与渲染线程）及独立的窗口捕获/识别工作线程（15–30 FPS 动态可调，有界最新帧队列，丢弃过期帧）；
  - `Daemon.step()` 仅需做 O(1) 无锁/微秒级状态投递到 `ContextManager` 与 `HudService`。

### 2.11 UI 框架与透明覆盖层适配性
- **设置工作台**：现有 `ui/index.html` + `workbench.{css,js}` + Windows 专属注入的 `feedback.{css,js}` 运行在 Edge/Chrome `--app` 窗口，风格已升级为白蓝精密工作台，**非常适合新增 `ui/hud.css` + `ui/hud.js` 作为「游戏 HUD」标签页**，同时保持 Android APK 共享的 4 个文件零污染。
- **游戏画面覆盖层**：HTML/浏览器窗口**不适合**做 60 FPS 游戏内点击穿透透明覆盖层（边框、焦点抢占、透明区域命中测试及内存开销均不理想）。因此覆盖层采用 **C++20 原生 Win32 + Direct3D 11 + Direct2D 1.1 + DirectWrite + DirectComposition DLL（`PetitHud.dll`）**，由本地已确认可用的 MSVC `14.51` + Windows SDK `10.0.26100.0` 编译，经 Python `ctypes` 通信。

### 2.12 当前 EXE 打包方式（`scripts/build_exe.ps1`, `scripts/verify_windows_bundle.py`）
- `scripts/build_exe.ps1` 仅复制 `gamepad/*.py` 顶层文件，并显式打包 `PetitAudio.dll`、`assets/haptics` 与 6 个 UI 文件，随后由 `verify_windows_bundle.py` 检查 PyInstaller 归档内容。
- **重构注意事项**：
  - 新增 HUD Python 模块放在 `gamepad/`（或同步扩展 `build_exe.ps1` 复制子包），新增 `scripts/build_hud_native.ps1` 编译 `build/hud/PetitHud.dll`；
  - 更新 `scripts/build_exe.ps1` 打包 `PetitHud.dll`、`assets/glyphs`、`assets/ui_templates`、`ui/hud.css`、`ui/hud.js`，同时**完整保留用户已有的 `-NativeVariant` 参数逻辑**；
  - 更新 `scripts/verify_windows_bundle.py` 校验 HUD 资源与 DLL 完整性。

---

## 3. 架构演进与局部重构边界

1. **只增不破**：不删除任何已有模块、API 路由或配置项；保留全部 287 项回归测试全绿。
2. **共享核心**：在 `gamepad/` 引入 `event_bus.py`、`context_manager.py`、`controller_abstraction.py`，让 Input Engine、Haptic Engine、HUD Engine 共享同一套游戏窗口、场景上下文、活动按键、长按进度与设备识别事实源。
3. **默认安全**：HUD 引擎支持开关与一键停用；窗口捕获仅对已确认的《星布谷地》窗口生效；视觉识别结果**绝不在未经确认的情况下修改用户键位映射**；任何 HUD 模块异常自动捕获隔离，确保输入映射与触觉反馈零中断。
4. **顺带修复已知边界缺陷**：在 `sink.py` 中补齐 `game_status()` 未运行时的 `"game_pid": 0`、补全 `release_all()` 清理 `_context_click_target` / `_enter_alt_suppress_until`，以及加入 `dwExtraInfo` 合成输入签名供 `InputModeDetector` 使用。
