# PetitPad 多手柄统一按键抽象与设备识别设计

> 实现模块：[gamepad/controller_abstraction.py](file:///D:/Agent_Project/miHOYO/PetitPad/gamepad/controller_abstraction.py)、[gamepad/glyph_provider.py](file:///D:/Agent_Project/miHOYO/PetitPad/gamepad/glyph_provider.py)、[assets/glyphs/](file:///D:/Agent_Project/miHOYO/PetitPad/assets/glyphs/)

---

## 1. 统一物理按键标识（`PhysicalButton`）

内部逻辑严格按**物理位置与硬件功能**定义按键，严禁将 Xbox 的 A/B/X/Y 名称硬编码为跨平台统一键名：

| 统一物理标识 (`PhysicalButton`) | 既有 `model.Button` | PlayStation | Xbox | Nintendo Switch |
| --- | --- | --- | --- | --- |
| `FACE_SOUTH` | `south` | Cross (`×`) | `A` | **`B`** |
| `FACE_EAST` | `east` | Circle (`○`) | `B` | **`A`** |
| `FACE_WEST` | `west` | Square (`□`) | `X` | **`Y`** |
| `FACE_NORTH` | `north` | Triangle (`△`) | `Y` | **`X`** |
| `LEFT_BUMPER` | `l1` | `L1` | `LB` | `L` |
| `RIGHT_BUMPER` | `r1` | `R1` | `RB` | `R` |
| `LEFT_TRIGGER` | `l2` | `L2` | `LT` | `ZL` |
| `RIGHT_TRIGGER` | `r2` | `R2` | `RT` | `ZR` |
| `LEFT_STICK` / `RIGHT_STICK` | — | 左 / 右摇杆 | `LS` / `RS` | 左 / 右摇杆 |
| `LEFT_STICK_PRESS` | `l3` | `L3` | `LS` 按下 | 左摇杆按下 |
| `RIGHT_STICK_PRESS` | `r3` | `R3` | `RS` 按下 | 右摇杆按下 |
| `DPAD_UP/DOWN/LEFT/RIGHT` | `dpad_*` | 方向键 | 方向键 | 方向键（Joy-Con 独立四圆键） |
| `MENU` | `start` | `Options` | `Menu` | `+` (Plus) |
| `VIEW` | `back` | `Create` / `Share` | `View` | `−` (Minus) |
| `HOME` | `guide` | `PS` | `Xbox` | `Home` |

### 可选设备专属能力（`DeviceCapability`）
- `TOUCHPAD` / `TOUCHPAD_PRESS`（DualSense / DualShock 4）
- `MICROPHONE_MUTE`（DualSense / DualSense Edge）
- `PADDLE`（DualSense Edge 背键）
- `ADAPTIVE_TRIGGERS` / `HD_AUDIO_HAPTICS`（DualSense USB 专属，不强求 Xbox / Switch 支持）
- `CAPTURE`（Switch Pro / Joy-Con / Xbox Series）
- `GYROSCOPE` / `ACCELEROMETER`
- `SINGLE_JOYCON_HORIZONTAL`（单只 Joy-Con 横握模式单独标记，提供 `SL`/`SR` 与独立方向键图标，不强行套用标准双摇杆布局）

---

## 2. 三层动态映射关系（`BindingResolver`）

```text
PhysicalButton  ──►  GameAction (实时读取 BindingStore.effective_bindings)  ──►  ControllerGlyph
```

- **零硬编码动作绑定**：跳跃、交互、确认、取消、工具环、建造工具组等全部从用户当前 `bindings.json`（含 `build_overrides` 与当前 `build_tool_group`）动态解析。
- **Switch 东侧确认习惯适配**：当用户在手柄设置中开启 `nintendo_confirm_east` 时，`BindingResolver` 自动反转 `FACE_SOUTH ↔ FACE_EAST` 显示映射，确保 HUD 显示的按钮始终是玩家物理上需要按下的真实按钮。
- **反向键盘提示解析**：`resolve_keyboard_token(key_token, ...)` 支持从原位识别到的键盘图标（如 `F`、`E`、`TAB`、`1`、`2`、`3`、`LCTRL+Z`、`MOUSE_LEFT`）实时反查当前模式下的真实手柄组合键。
- **旧配置完全兼容**：`bindings.json` 本身已采用 `south/east/west/north/l1/...` 物理键名，无需破坏性迁移；同时提供 `migrate_chord_to_physical()` / `migrate_physical_chord_to_legacy()` 双向无损转换函数并通过自动化单测验证。

---

## 3. 多手柄识别与虚拟手柄不确定性处理（`ControllerDetector`）

识别综合使用 **USB VID/PID、HID 设备路径、产品名、传输方式（USB/BT/XInput/WinMM）及在线物理设备集合**：
- **PlayStation**：精确区分 DualSense (`054C:0CE6/0CDA`)、DualSense Edge (`054C:0DF2`) 与 DualShock 4 (`054C:05C4/09CC/0BA0`)，DualShock 自动加载经典四色图标与 `Share` 标签。
- **Xbox**：精确区分 Xbox Series (`045E:0Bxx`)、Xbox One (`045E:02xx`) 及飞智/北通/盖世小鸡/八位堂/墨将/谷粒等国产品牌（归属 Xbox 布局并保留真实型号名）。
- **Switch**：区分 Switch Pro (`057E:2009`)、Joy-Con 左右组合 (`2006 + 2007`) 与单只 Joy-Con 横握模式。
- **虚拟手柄保护（Steam Input / DS4Windows / ViGEm / reWASD）**：
  - 命中虚拟路径关键词、缺失物理 VID/PID 的 XInput 槽位、或与 PlayStation/Switch 物理 HID 共存的 Xbox 360 槽位时，自动标记 `is_virtual_suspected = True`、`confidence = "uncertain"`；
  - 若同机仅有一台非 Xbox 物理手柄，尝试关联其物理主题并在界面给出黄色提醒；
  - 始终保留用户手动主题覆盖（`Auto` / `PlayStation` / `Xbox` / `Switch`），绝不绕过第三方软件。
- **多手柄防抖切换**：摇杆死区 `0.28`、扳机死区 `0.22`、防抖 `80 ms`、主题切换冷却 `450 ms`，杜绝摇杆轻微漂移导致图标主题反复跳变。

---

## 4. 独立图标资源体系（`GlyphProvider`）

- 208 份原创高一致度矢量 SVG 存放于：
  - `assets/glyphs/playstation/{dualsense,dualshock}/`
  - `assets/glyphs/xbox/`
  - `assets/glyphs/switch/{pro_controller,joycon}/`
  - `assets/glyphs/keyboard/`、`assets/glyphs/mouse/`、`assets/glyphs/common/`
- 支持 `color`（经典彩色）、`mono`（极简黑白）、`light`（暗背景浅瓷白）、`dark`（亮背景深磨砂）四种主题风格，以及 `normal` / `pressed` / `disabled` / `selected` 四种交互态。
- 支持自定义图标包：在 `%LOCALAPPDATA%\PetitPad\hud_packs\<包名>\` 放置同名 `.svg` 或 `.png`（兼容 Kenney Input Prompts CC0）即可热加载覆盖，缺失项自动回退内置矢量图标。
