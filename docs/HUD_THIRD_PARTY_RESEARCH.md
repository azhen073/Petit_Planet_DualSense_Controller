# PetitPad 多手柄动态 HUD — 开源项目与第三方素材研究报告

> 审计日期：2026-12-14  
> 适用分支：`feature/controller-hud`  
> 合规基线：仅采用本地离线运行、许可证兼容（CC0 / MIT / zlib / Apache-2.0 / Windows OS 原生 API）的方案，严禁引入闭源核心依赖、云端 AI、游戏进程注入或未授权游戏解包素材。

---

## 1. 第三方素材与组件总览

| 项目 / 技术 | 来源 | 维护状态 | 许可证 | 本项目采用策略 |
| --- | --- | --- | --- | --- |
| **Kenney Input Prompts** | https://kenney.nl/assets/input-prompts | 活跃维护（含 PS5 / Xbox Series / Switch / Switch 2 等 1,500+ 图标） | **CC0 1.0 Universal** | **参考规范 + 兼容自定义图标包加载**；项目内附自绘高一致度矢量 SVG 图标集，用户亦可直接放入 Kenney SVG/PNG 覆盖 |
| **Xelu's Free Controller Prompts** | https://thoseawesomeguys.com/prompts/ | 稳定发布（500+ 手柄与键鼠提示图标） | **CC0 1.0**（注：社区 Steam Deck 衍生子集可能含 *Cocogoose* 字体，仅限个人免费） | **仅作视觉对照参考**，不直接打包含字体授权风险的衍生子集 |
| **SDL3** | https://github.com/libsdl-org/SDL | 活跃维护（SDL 3.x 正式系列） | **zlib License** | **架构借鉴，暂不强制替换现有输入后端**；在 `controller_abstraction.py` 中吸收其物理按键/真实硬件类型/标签三层模型，保留 PetitPad 现有原生 HID 蓝牙恢复与国产手柄识别优势 |
| **OpenCV** | https://github.com/opencv/opencv | 活跃维护（4.x / 5.x） | **Apache 2.0**（v4.5.0+） | **可选加速后端 + 零膨胀双轨实现**：环境存在 `cv2` 时自动使用 `cv2.matchTemplate(TM_CCOEFF_NORMED)`；默认打包环境使用已安装的 `numpy` 实现等价向量化多尺度 ZNCC 模板匹配，避免单文件 EXE 暴涨 40–60 MB |
| **Windows Graphics Capture (WGC)** | Microsoft Windows SDK (`windows.graphics.capture.interop.h`) | Windows 10 1903+ / Windows 11 官方推荐 | Windows OS / SDK 原生 API | **目标窗口限定捕获**；结合 `SetWindowDisplayAffinity(overlayHwnd, WDA_EXCLUDEFROMCAPTURE)` 避免覆盖层自捕获死循环；并提供同属 Win32 非注入体系的 `PrintWindow(PW_RENDERFULLCONTENT)` 客户区捕获路径作为低开销同步后备 |
| **DirectComposition** | Microsoft Windows SDK (`dcomp.h`) | Windows 8+ / Windows 11 官方支持 | Windows OS / SDK 原生 API | **主选透明合成层**：与 `DXGI_ALPHA_MODE_PREMULTIPLIED` 交换链配合，实现真每像素透明与 GPU 合成（无 GDI 闪烁） |
| **Direct2D / DirectWrite / D3D11** | Microsoft Windows SDK (`d2d1_1.h`, `dwrite.h`, `d3d11.h`) | Windows 10/11 官方支持 | Windows OS / SDK 原生 API | **主选原生渲染引擎**：封装于 `native/hud_overlay.cpp` → `PetitHud.dll`，以 C ABI 通过 `ctypes` 由 Python 驱动；提供软件/WARP 退化保障 |
| **Dear ImGui** | https://github.com/ocornut/imgui | 活跃维护 | **MIT License** | **不作为主设置界面引入**；仅参考其即时调试面板指标布局，调试页直接集成于 PetitPad 现有白蓝本地工作台（`ui/hud.js`） |
| **PetitPlanetTool** | https://github.com/yamadafz/PetitPlanetTool | 公开检索不可达（仓库不存在 / 私有 / 已迁移） | 未确认（不可验证） | **严禁集成**；任何进程注入、DLL Hook 或游戏内部控制模式修改均违反本项目第 3 节硬性约束 |

---

## 2. 逐项评估与选型说明

### 2.1 手柄图标素材：Kenney Input Prompts 与 Xelu's Free Controller Prompts

- **Kenney Input Prompts（CC0 1.0）**：
  - 完整覆盖 PlayStation（DualSense / DualShock）、Xbox（One / Series）、Nintendo Switch（Pro / Joy-Con）及键盘/鼠标，原生提供 SVG 与高分 PNG。
  - CC0 协议允许商用、修改、再分发，无需强制署名（我们在用户文档中仍建议鸣谢）。
- **Xelu's Free Controller Prompts（CC0 1.0，附带字体注意项）**：
  - 按钮布局与深浅色对比度参考价值极高，但部分社区打包版本中的 Steam Deck 子集包含 *Cocogoose* 字体（仅限非商用个人使用），打包分发存在隐性授权风险，因此**不直接引入其二进制素材**。
- **PetitPad 落地方案**：
  - 在 `assets/glyphs/` 下构建完整、风格统一、与《星布谷地》柔和清新视觉协调的**原创矢量 SVG 图标库**（涵盖 `playstation/dualsense`、`playstation/dualshock`、`xbox`、`switch/pro_controller`、`switch/joycon`、`keyboard`、`mouse` 以及组合连接符、长按进度环、连按提示）。
  - `GlyphProvider` 同步支持 **自定义图标包目录**（`%LOCALAPPDATA%\PetitPad\hud_packs\<pack>\`），玩家可直接放入 Kenney CC0 SVG/PNG 或个人风格图标包并即时生效，无需重新编译。

### 2.2 手柄识别参考：SDL3

- SDL3（zlib 许可）在多手柄 UI 适配中最有价值的三个接口设计：
  1. `SDL_GetGamepadType`：获取映射后类型（可能受 Steam Input / 映射覆写影响）。
  2. `SDL_GetRealGamepadType`：穿透映射获取底层物理硬件类型。
  3. `SDL_GetGamepadButtonLabel`：按物理位置（`SOUTH/EAST/WEST/NORTH`）返回该控制器上真实印制的符号标签（Cross / A / B 等）。
- **为什么不直接用 SDL3 替换现有输入后端**：
  - PetitPad 现有 `gamepad/devices.py` + `gamepad/hid_native.py` 已针对 Windows 环境沉淀了大量实机修复：DualSense 蓝牙简化报告 (`0x01` 78B 尾部补零) 启发式识别与 `Feature Report 0x05` 恢复、零强度保活包、DualSense 触控板双模式手势/分半鼠标、4 声道 USB 触觉音频端点匹配、以及 20+ 国产品牌（飞智 / 北通 / 盖世小鸡 / 八位堂 / 墨将 / 谷粒等）VID/关键词识别。
  - 引入 `SDL3.dll` 会增加外部二进制体积并可能与原生 HID 句柄产生抢占冲突。
  - **结论**：在 `gamepad/controller_abstraction.py` 中完整落地 SDL3 的三层抽象（`PhysicalButton` → `GameAction` → `ControllerGlyph`）与「报告类型 vs 物理设备置信度」模型，同时保持可插拔接口，未来若需补充冷门蓝牙手柄可按需引入 SDL3。

### 2.3 画面捕获与自捕获免疫：WGC + `WDA_EXCLUDEFROMCAPTURE`

- `Windows.Graphics.Capture`（`IGraphicsCaptureItemInterop::CreateForWindow`）是 Windows 10/11 官方桌面窗口捕获接口，可直接绑定特定 `HWND`，不依赖整个桌面。
- 关键风险：**如果捕获画面中包含了 PetitPad 自己的 HUD 覆盖层，会导致原位覆盖后识别器看到“自己画的手柄图标”从而丢失原键盘图标并陷入闪烁死循环。**
- 解决方案：对 PetitPad 透明覆盖层窗口在创建时立即调用 Win32 API：
  ```cpp
  SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE);
  ```
  在 Windows 10 2004+ / Windows 11 上，该标志使覆盖层在物理屏幕上对玩家完全可见，但在 WGC、`PrintWindow`、`BitBlt`、`PIL.ImageGrab` 等所有系统级截屏流中彻底透明消失，从根源上杜绝识别自激循环。
- 针对《星布谷地》窗口捕获，`PetitHud.dll` 提供目标 `HWND` 专属客户区捕获接口（`PrintWindow(..., PW_CLIENTONLY | PW_RENDERFULLCONTENT)`，失败时自动退化为客户区 `BitBlt`），仅抓取经校验的《星布谷地》窗口，**默认绝不抓取整块桌面，也不落盘保存任何截图**。同时在设计文档与代码中保留 WGC 异步 D3D11 纹理采集扩展位（本地 Windows SDK `10.0.26100.0` 已验证包含 `windows.graphics.capture.interop.h`）。

### 2.4 透明覆盖层渲染：Direct3D 11 + Direct2D 1.1 + DirectWrite + DirectComposition

- 本地编译环境已实测确认：
  - MSVC x64 C++20：`Visual Studio 18 BuildTools` (`MSVC 14.51.36231`)
  - Windows SDK `10.0.26100.0`（位于 `build/haptics-sdk/c`）：完整具备 `d3d11.h`、`d2d1_1.h`、`dwrite.h`、`dcomp.h`、`dwmapi.h`、`shellscalingapi.h`、`wincodec.h` 及对应 `x64` 导入库。
- 复用 `PetitAudio.dll` 已经验证过的 **C++20 原生 DLL + C ABI + Python `ctypes`** 路线（新增 `native/hud_overlay.cpp` → `build/hud/PetitHud.dll`）：
  - **零额外 Python C 扩展编译依赖**（无需 pybind11 / CMake 外部工具链）。
  - 覆盖层独立拥有专属 Win32 消息循环与 60 FPS GPU 合成线程，与 Python 120 Hz 输入主循环、触觉线程完全解耦。
  - 支持 `WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST`（配合 `WS_EX_NOREDIRECTIONBITMAP` 用于 DirectComposition），无标题栏、无任务栏图标、鼠标穿透、不抢焦点，且支持按需切换交互布局编辑态（带明确退出按钮与 `Esc` 快捷键）。

### 2.5 计算机视觉识别：OpenCV / NumPy 双轨模板匹配

- 审计发现 `.venv` 已包含 **`numpy 2.5.5`** 与 **`pillow 13.0.0`**，尚未安装 `opencv-python`（约 45 MB+）。
- 为兼顾**零额外重依赖打包体积**与**OpenCV 原生加速兼容性**：
  - 在 `gamepad/hud_recognition.py` 中封装统一 `TemplateMatcher`：
    - 当运行环境安装了 `cv2`（Apache 2.0）时，自动走 `cv2.matchTemplate(..., cv2.TM_CCOEFF_NORMED)` + 多尺度金字塔；
    - 当未安装 `cv2` 时，自动走纯 `numpy` 向量化零均值归一化互相关（ZNCC，基于积分图/FFT 加速）+ 梯度边缘加权匹配，输出同构置信度 `[0, 1]` 与精确像素坐标。
  - Phase 1 不引入 PaddleOCR、YOLO 或 ONNX Runtime，避免在缺少真实《星布谷地》多分辨率 UI 样本前引入体积膨胀与不可验证的模型推理。

---

## 3. 许可证合规检查清单

| 检查项 | 结论 |
| --- | --- |
| 是否包含任何 GPL / AGPL 传染性依赖 | 否 |
| 是否包含任何付费 / 商业限制核心依赖 | 否 |
| 是否包含任何云端 AI / 网络上传接口 | 否（全链路 100% 本地离线） |
| 是否从游戏安装目录解包图标或文字资源 | 否（全部使用原创矢量 SVG 与用户自主提供的模板） |
| 是否包含进程注入 / 内存读写 / DX Hook 代码 | 否（与用户工作区未跟踪原型完全隔离，不打包任何注入载荷） |
