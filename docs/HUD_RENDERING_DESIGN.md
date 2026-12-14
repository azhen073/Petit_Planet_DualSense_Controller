# PetitPad 非注入式透明覆盖层与渲染引擎设计

> 实现模块：[native/hud_overlay.cpp](file:///D:/Agent_Project/miHOYO/PetitPad/native/hud_overlay.cpp) → `build/hud/PetitHud.dll`、[gamepad/hud_overlay.py](file:///D:/Agent_Project/miHOYO/PetitPad/gamepad/hud_overlay.py)、[gamepad/hud_engine.py](file:///D:/Agent_Project/miHOYO/PetitPad/gamepad/hud_engine.py)

---

## 1. 非注入式 Win32 透明窗口架构

覆盖层是 PetitPad 进程内部创建的独立顶层窗口，**不向 `PetitPlanet.exe` 注入任何 DLL，不挂钩 DirectX/Vulkan 渲染管线，不读取游戏进程内存**。

### 窗口样式与交互安全
- 基本样式：`WS_POPUP`（无标题栏、无边框）
- 扩展样式：
  - `WS_EX_NOREDIRECTIONBITMAP`：把每像素预乘透明直接交给 DirectComposition，消除传统 GDI 重定向闪烁
  - `WS_EX_LAYERED | WS_EX_TRANSPARENT`：实现完整鼠标点击穿透
  - `WS_EX_NOACTIVATE` + `WM_MOUSEACTIVATE -> MA_NOACTIVATE`：任何情况下不抢占游戏窗口焦点
  - `WS_EX_TOOLWINDOW`：不出现在任务栏与 Alt+Tab 列表
  - `WS_EX_TOPMOST`：稳定浮于窗口化与无边框全屏游戏客户区上方
- **编辑模式显式退出机制**：进入游戏内拖动编辑时，临时移除 `WS_EX_TRANSPARENT` 并在顶部绘制醒目提示条与虚线边框；按下 `ESC`（即使窗口未激活亦由编辑态轮询安全兜底）或点击工作台「退出覆盖层编辑」按钮立即恢复点击穿透，防止用户被锁在编辑态。
- **防自捕获免疫**：创建窗口后立即调用 `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)`（实测返回值 `True`），保证 `PrintWindow` / `BitBlt` / `WGC` / `ImageGrab` 均无法截到 PetitPad 自己的 HUD，彻底阻断“覆盖层遮住原键盘图标 → 识别器以为图标消失 → 隐藏覆盖层”的闪烁死循环。

---

## 2. 图形渲染管线（D3D11 + Direct2D 1.1 + DirectWrite + DirectComposition）

```text
HudService (Python) ──► C-ABI HudFrameDesc / HudItemDesc / HudCoverDesc
                                │
                                ▼
                   PetitHud.dll 独立原生渲染线程 (60 FPS)
                                │
             D3D11 Hardware Device (自动降级 WARP 软件光栅)
                                │
             IDXGISwapChain1 (DXGI_ALPHA_MODE_PREMULTIPLIED)
                                │
              Direct2D 1.1 矢量几何绘制 + DirectWrite 中英文字体
                                │
         IDCompositionDevice / Target / Visual ──► Windows DWM 合成
```

- **高精 60 FPS 节拍**：使用 Windows 高精度可等待定时器 `CreateWaitableTimerExW(..., CREATE_WAITABLE_TIMER_HIGH_RESOLUTION)` 驱动 16.667 ms 绝对截止周期；当游戏未运行、最小化、失焦隐藏或键鼠隐藏时自动 `ShowWindow(SW_HIDE)` 并退入 30 ms 空闲睡眠（零 GPU 绘制）。
- **高 DPI 矢量清晰度**：PlayStation `× ○ □ △`、方向键高亮臂、圆角肩键/扳机胶囊、组合键 `+` 连接符与长按圆弧进度环（`ID2D1PathGeometry` + `D2D1_ARC_SEGMENT`）全部以原生 Direct2D 矢量路径绘制，在 100% / 125% / 150% / 200% DPI 缩放下边缘始终锐利。
- **动画与低延迟解耦**：原生渲染线程独立以 60 FPS 驱动每项提示的淡入淡出、位置指数平滑、按下高亮缩放（1.045× + 钴蓝描边）与长按进度环插值；识别帧率（1–30 FPS）波动绝不拖慢 HUD 动画；关闭 `animation` 选项后所有状态瞬时贴合。

---

## 3. 窗口跟随、DPI 与多显示器适配

- `game_window_metrics()` 使用 `GetClientRect` + `ClientToScreen` + `GetDpiForWindow` + `MonitorFromWindow` / `GetMonitorInfoW` 精确获取客户区物理像素坐标（PetitPad 已声明 `PER_MONITOR_AWARE_V2`），排除标题栏与窗口阴影，只覆盖游戏客户区本身，绝不溢出遮挡相邻显示器或其他应用。
- 窗口移动或缩放时（~31 Hz 追踪，响应延迟 < 35 ms），原生线程调用 `SetWindowPos(..., SWP_NOACTIVATE)` 并按需 `SwapChain::ResizeBuffers` 同步重建 D2D 位图目标。
- 游戏最小化（`IsIconic`）、退出或失焦（当启用 `hideWhenInactive`）时立即隐藏覆盖层，重新聚焦后平滑恢复。

---

## 4. 显示模式支持边界

| 游戏显示模式 | 支持状态 | 说明 |
| --- | --- | --- |
| **窗口化（Windowed）** | **优先完整支持** | 经 `GetClientRect + ClientToScreen` 精确对齐客户区 |
| **无边框全屏（Borderless Fullscreen）** | **优先完整支持** | 标准 DWM 合成路径，DirectComposition 透明覆盖正常生效 |
| **独占全屏（Exclusive Fullscreen）** | **未宣称支持（待实测边界）** | DWM 外部非注入覆盖层受 Windows 硬件独立翻转（Direct Flip）机制限制，不采用进程注入或 DX Hook 突破 |
