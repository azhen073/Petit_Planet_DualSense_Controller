# PetitPad 触觉架构审计

基准为 main 的 54578e6。工作树另外有 README、打包脚本改动及原型、入口、工具、发布目录等未跟踪内容。保留原样，触觉构建仅用标准入口。未找到 AGENTS.md 或独立架构文档。依据 README 的目录和运行说明、CHANGELOG、发布记录、构建脚本、源码与测试核对。开发前运行 .venv/Scripts/python -m unittest discover -s tests -q，272 项通过，19.364 s。

## 可复用部分

- devices.py 的 SetupAPI/HidP_GetCaps 枚举、GamepadManager.scan 后台更新、同型号按路径区分、关闭失效 reader。XInput 槽和 WinMM 兜底保持输入与原诊断，不提供 USB 音频身份。
- hid_native.py 每个路径一个 NativeHidReader，重叠 ReadFile、状态快照、句柄借用计数与 CancelIoEx。0x01 可能是 USB 完整或蓝牙简化，0x31 为蓝牙完整。保留蓝牙恢复及零强度保活。USB 输出还需核实 VID/PID、传输、报告模式和 HID 输入输出长度。
- daemon.py 的 120 Hz 绝对截止时间、后台枚举和窗口监控、菜单线程。engine.py 的摇杆、扳机迟滞与边沿，bindings.py 的组合键、建造工具组，touchpad.py 的手势/鼠标，frame_input.py 的动作整合和 sink.py 的实际送达结果均可复用。菜单接管、录键、暂停或数据过期不能留下可重放的动作。
- 本地 ThreadingHTTPServer + Hub、Host/Origin 检查和共享 Android 的静态三栏工作台。Windows 专属入口由本机服务装入。保留 storage_paths、bindings.json、config.json 与 haptics.json。
- requirements-build.txt 锁定 Pillow 和 PyInstaller 等依赖。scripts/build_exe.ps1 只复制 gamepad 顶层 Python 源码，显式打包四个 UI 文件，标准版申请管理员权限，Lite 替换菜单模块。verify_windows_bundle.py 检查 PYZ 与静态资源。新增原生模块和素材需单独核验。

## 历史及问题

8c48699 同时包含 haptics.py 报文、haptic_config.py、haptic_runtime.py 与已注释的 _fire_haptics。旧运行时按移动、跳跃、收线、捕虫状态计算效果。README 及 Daemon.test_haptics 注释确认按用户要求停用，后者直接返回 False。未发现可证明单一停用根因的独立提交。/api/rumble 仍走原始手动脉冲。旧 events API 只存字典，不能作为真实识别结果。

1. rumble 和 feedback 可各自产生延时关断线程。句柄计数保护内存寿命，却无法阻止旧关断覆盖新效果。旧 build_usb_report 的零包没有设置扳机更新许可位，不能以写入了 05 推断已复位。
2. _clear_input_state_locked 在输入锁内调用设备清理，断开或暂停可能逐帧重复，单次异步写等待可达 80 ms。CHANGELOG 还记录过关断提前、切工具及失焦残留、配置浅拷贝污染。
3. 无音频端点、进程采集或波形输出。窗口标题匹配足以帮助输入定位，不能据此任意抓取音频。HID 路径与音频友好名称亦不能一一对应。

## 边界、风险和回退

只新增有界上下文发布、单一 USB 输出所有权、独立配置、工作台及原生音频模块。新引擎默认关闭。限制兼容震动与音频互斥，扳机状态合并。原生库故障需报告并保留 HID。拔线、驱动阻塞、强杀和物理通道必须实测，进程已被终止时无法保证清理。先停止反馈再退出，必要时断开 USB。回退可关闭新开关或切回 54578e6 的标准包，原配置未改格式。
