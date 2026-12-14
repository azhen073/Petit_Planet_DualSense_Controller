# PetitPad 多手柄动态 HUD 与交互修复 — 测试报告

> 测试日期：2026-12-14  
> 测试分支：`feature/controller-hud`  
> 测试环境：Windows 11 (`Windows-11-10.0.26300-SP0`)、AMD64、Python 3.12.2、MSVC 14.51.36231 C++20、Windows SDK 10.0.26100.0。

---

## 1. 自动化测试总览

执行命令：
```powershell
.\.venv\Scripts\python.exe -m compileall -q gamepad tests scripts
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
node --check ui\workbench.js ui\hud.js ui\feedback.js
```

| 测试套件 | 测试项数 | 结果 | 覆盖重点 |
| --- | --- | --- | --- |
| 既有回归测试（`test_gamepad.py`, `test_feedback_*.py`, `test_menu_navigation.py`） | 287 | **全部通过** | 原有 XInput/HID/WinMM 输入、组合键、触控板、DualSense 触觉、菜单导航零退化 |
| `tests/test_hud_abstraction.py` | 6 | **全部通过** | 统一物理键双向映射、Switch (`B/A/Y/X`) vs Xbox (`A/B/X/Y`) vs PlayStation (`×○□△`)、DualSense Edge / DS4 / Joy-Con 单双握识别、虚拟手柄不确定性标示、多手柄死区防抖切换、SVG 图标与自定义包 |
| `tests/test_hud_config_and_context.py` | 4 | **全部通过** | `HudConfigStore` 参数校验/原子读写/损坏备份恢复/布局导入导出、`EventBus` 异常隔离、`ContextManager` 双帧确认/权威模式冲突保护/音频事件联动、`InputModeDetector` 过滤 PetitPad 合成键鼠 |
| `tests/test_hud_recognition_and_capture.py` | 4 | **全部通过** | 多分辨率与 DPI（720p/1080p/1440p/4K/3440×1440 超宽屏 @ 100%–200% DPI）防溢出布局、长按进度环、C++20/NumPy ZNCC 模板匹配（2 帧确认/平滑/消失摘除）、不透明/半透明/动态背景遮罩策略、`template_editor` 裁剪闭环 |
| `tests/test_hud_service_and_api.py` | 3 | **全部通过** | `/api/hud/*` HTTP API 与跨站 403 防护、预览实时同步改键、HUD 异常不中断输入与触觉、原生 `PetitHud.dll` 创建/渲染/`WDA_EXCLUDEFROMCAPTURE`/最小化隐藏 |
| `tests/test_gameplay_fixes.py` | 5 | **全部通过** | `schema v2→v3` 清理 `close_ui=east` 冲突并保留自定义键、3D 锁光标 B 短按 Alt 解锁状态机、多比例右缘高度锚点（16:10 / 16:9 / 21:9）、按 `Y` 自动同步建筑模式与 `Esc` 退出、右摇杆径向死区 + 非线性曲线 + 平滑归零 |
| **总计** | **309** | **OK (29.390s)** | **0 失败、0 错误、0 跳过** |

---

## 2. 独立可执行包（EXE）打包与归档校验

已使用 `scripts/build_exe.ps1` 与 `scripts/build_clean.ps1` 完成两套独立单文件打包，并通过 `scripts/verify_windows_bundle.py` 自动检查：
- **`dist/PetitPad.exe`（完整版）**：验证通过 `menu_nav_available=true`，归档内完整包含 `PetitAudio.dll`、`PetitHud.dll`、`ui/hud.css`、`ui/hud.js`、`ui/feedback.{css,js}`、基础工作台 4 文件、`assets/haptics/*`、`assets/glyphs/*`（三平台 208 份 SVG）及 `assets/ui_templates/manifest.json`；
- **`dist/PetitPad-Lite.exe`（精简版）**：验证通过 `menu_nav_available=false` 且不含 `PIL.ImageGrab`，同时完整保留 `PetitHud.dll` 原生覆盖层、窗口捕获与三平台图标库。

---

## 3. 工作台界面实机截图核验

通过无头 Chromium（`1280×820`）对 `/ ?view=hud&page=0..3` 四页（全局设置、实时预览、可视化布局编辑器、开发者调试）逐页渲染并人工核对截图：
- 发现并修复了预览画布右侧胶囊在 1280px 缩放到 630px 视口时文字被截断的问题（改用右锚点自适应定位），二次截图核验全部 6 项提示文字与 SVG 图标完整锐利；
- 发现并修复了 64 位 Windows `GetProcessMemoryInfo` 缺少 `argtypes` 导致内存显示为空的问题，二次截图已正确显示实测进程工作集内存（43 MB）与实时运行中的 `PetitPlanet` 窗口信息（`1920×1200 · 125% DPI`）。

---

## 4. 明确待人工实机与实体硬件验证项（绝不虚构）

以下项目受限于自动化测试环境无法代替真实玩家手感与实体外设插拔，**尚未宣称通过实体硬件 / 实机游玩验收**，需要你在真实游戏场景中确认：

1. **实体手柄全矩阵实测**：DualSense（USB/蓝牙）、DualShock 4、Xbox One / Series、国产 XInput 手柄、Nintendo Switch Pro、Joy-Con 组合与单只横握的实机热插拔与多手柄交替切换手感；
2. **《星布谷地》实机场景覆盖体验**：
   - 窗口化 / 无边框全屏下原生覆盖层（Mode A / Mode C）在不同场景（探索、星海、拜访星球、建造模式道路/河流/山体、种植、钓鱼、背包、对话）中的视觉融入度与不挡角色表现；
   - 独占全屏兼容性（不宣称必然支持，以实测为准）；
   - 使用 `tools/screenshot_capture/capture_game.py` 在真实游戏界面采集真实键盘提示模板后，检验 Mode B 原位覆盖在 1080p / 2K / 4K / 超宽屏下的真实识别准确率与背景融合度；
3. **本次 4 项实机手感修复体验**：
   - 3D 探索/星海/拜访星球下短按 `B / ○` 的 Alt 自动解锁点击稳定性及「3 秒拾取点位」校准效果；
   - 按 `Y / △` 自动进入建造模式后的各项工具操作手感；
   - 右摇杆径向死区 + 曲线 `1.8` + 滤波 `35%` 的 3D 视角连贯度及 `R3` 鼠标光标速度手感；
4. **长时稳定性与多显示器跨屏拖拽**：连续运行 1–2 小时及多屏跨不同 DPI 显示器移动游戏窗口时的内存/GPU 长期表现。
