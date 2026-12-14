# PetitPad 游戏原有键盘 UI 识别与原位视觉覆盖设计

> 实现模块：[gamepad/hud_capture.py](file:///D:/Agent_Project/miHOYO/PetitPad/gamepad/hud_capture.py)、[gamepad/hud_recognition.py](file:///D:/Agent_Project/miHOYO/PetitPad/gamepad/hud_recognition.py)、[native/hud_overlay.cpp](file:///D:/Agent_Project/miHOYO/PetitPad/native/hud_overlay.cpp) (`hud_capture_window_roi` / `hud_match_template_zncc`)  
> 开发者工具：[tools/screenshot_capture/capture_game.py](file:///D:/Agent_Project/miHOYO/PetitPad/tools/screenshot_capture/capture_game.py)、[tools/template_editor/build_templates.py](file:///D:/Agent_Project/miHOYO/PetitPad/tools/template_editor/build_templates.py)

---

## 1. 本地目标窗口画面捕获（严禁抓全屏与云端上传）

1. **窗口级强校验**：仅对 `find_game_window()` / `game_window_metrics()` 通过进程名（`PetitPlanet.exe`）或游戏标题强校验的窗口句柄执行采集；绝不默认抓取整块桌面，绝不采集其他应用。
2. **原生捕获管线**：
   - 主路径：`PetitHud.dll` 导出 `hud_capture_window_roi()`，调用 `PrintWindow(hwnd, dc, PW_CLIENTONLY | PW_RENDERFULLCONTENT)`（必要时回退客户区 `BitBlt`），在原生侧直接完成 ROI 裁剪与降采样缩放后写入固定 8 MB 复用缓冲区，避免高频大内存拷贝。
   - 覆盖层免疫：PetitPad 透明覆盖层已设置 `WDA_EXCLUDEFROMCAPTURE`，捕获画面中自动不包含 HUD 本身。
   - 隐私约束：默认**零磁盘落盘、零网络外发**；仅当用户主动运行 `tools/screenshot_capture/capture_game.py` 时才保存本地开发样本。

---

## 2. Phase 1 多尺度模板匹配管线

```text
Verified Game Window Client ROI
        │
        ▼ (灰度归一化 + 分辨率比例自适应缩放)
多尺度 ZNCC 模板匹配
  ├─ 优先：OpenCV cv2.matchTemplate(TM_CCOEFF_NORMED)（若环境已装 cv2）
  ├─ 默认（Windows 打包）：PetitHud.dll C++20 积分图 + 粗精两阶段 ZNCC（实测 1280×720 仅 22.34 ms，320×240 ROI 仅 8.24 ms）
  └─ 回退：纯 NumPy FFT ZNCC（跨平台无 DLL 兜底）
        │
        ▼
NMS 去重 (IoU < 0.35) ──► TargetTracker 稳定性滤波
        │                    ├─ 置信度阈值（默认 >= 0.85）
        │                    ├─ 连续帧确认（confirm_frames = 2）
        │                    ├─ 指数位置平滑（alpha = 0.45）
        │                    ├─ 消失自动摘除（max_miss_frames = 2）
        │                    └─ 场景切换即刻失效缓存（订阅 context.scene_changed）
        ▼
BindingResolver 反向查询（键盘 Token → 用户实时手柄绑定）
        │
        ▼
背景方差采样 + Mode B 原位覆盖渲染
```

### 候选识别对象清单
模板系统支持任意用户从真实《星布谷地》截图裁剪并标注的提示图标，内置规范映射涵盖：
- 单字母键：`F`、`E`、`M`、`C`、`Q`、`Z`、`R`、`T`、`K`、`X`、`G`、`L`、`J`
- 数字键：`1`、`2`、`3`、`4`
- 功能/控制键：`ESC`、`TAB`、`SPACE`、`SHIFT`、`LCTRL`、`ALT`、`ENTER`、`F2`、`F3`
- 键鼠与组合键：`MOUSE_LEFT`、`MOUSE_RIGHT`、`WHEEL_UP`、`WHEEL_DOWN`、`CTRL+Z`、`CTRL+SHIFT+Z`

> **诚实声明**：仓库内置 `assets/ui_templates/manifest.json` 初始 `templates` 为空列表，**严禁虚构游戏截图或捏造识别准确率**。玩家或开发者需通过下方工具从真实《星布谷地》画面采集并裁剪模板后，在工作台点击「重载本地 UI 模板」启用 Mode B。

---

## 3. 原位视觉覆盖策略（按真实背景复杂度自适应）

外部覆盖层无法修改游戏内部 UI 资源，因此针对每个识别框外围 2–5 px 环形采样背景像素，计算颜色中值与三通道标准差 $\sigma$：

| 背景类型 | 判定条件 | 渲染策略 (`CoverStrategy`) | 视觉目标 |
| --- | --- | --- | --- |
| **不透明固定底板** | $\sigma < 18$ | `opaque`：使用匹配采样底色的圆角遮罩覆盖原图标并绘制手柄图标 | 几乎无缝融入游戏原生面板 |
| **半透明面板** | $18 \le \sigma < 45$ | `translucent`：使用紧凑小范围半透明色板遮罩，紧贴图标尺寸 | 保留周围游戏文字、边框与动画 |
| **动态复杂游戏画面** | $\sigma \ge 45$ | `adjacent`：不强行糊块遮盖，改为在原图标紧邻右侧渲染带独立柔和底板的手柄徽章 | 避免动态背景上出现突兀矩形色块 |

用户亦可在工作台「本地键盘提示识别」面板中将遮罩策略手动固定为三者之一。

---

## 4. 开发者样本采集与模板制作工作流

```powershell
# 1. 进入《星布谷地》具体场景后，主动采集 5 帧客户区截图（仅本地保存）
.\.venv\Scripts\python.exe tools\screenshot_capture\capture_game.py --scene exploration --count 5 --interval 1.0 --output captured_frames

# 2. 裁剪键盘图标并自动注册到 %LOCALAPPDATA%\PetitPad\ui_templates\manifest.json
.\.venv\Scripts\python.exe tools\template_editor\build_templates.py add `
    --image captured_frames\exploration_xxx_001.png `
    --key F --bbox 1120,640,34,34 --id prompt_f_interact --scene EXPLORATION

# 3. 在工作台「游戏 HUD → 全局设置」点击「重载本地 UI 模板」并开启本地模板识别
```

---

## 5. Phase 9 高级视觉识别演进评估

在尚未收集足够多分辨率真实《星布谷地》UI 样本前，暂不引入 PaddleOCR、YOLO 或 ONNX Runtime，避免无依据地膨胀安装包体积（+60~150 MB）与 CPU 占用。当后续实机样本表明某些动态缩放文字提示或半透明变色图标无法靠多尺度 ZNCC 满足稳定率时，再按接口替换 `UiRecognizer.detect_frame()` 接入轻量本地 ONNX 推理后端。
