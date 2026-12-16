# 第三方技术核对

GitHub 项目树、README、源文件、样例和构建入口静态检查。缩写为本次查询 HEAD。以下是可构建性审阅，未逐个安装依赖、编译或运行上游项目。PetitPad 不分发这些源码、模型、可执行文件或依赖。MIT 和 zlib 实现若将来引入需按各仓库声明保留许可与署名，未明确授权的内容不引入。

|项目与修订|检查点、构建前提及取舍|许可|
|---|---|---|
|[DualSense-Windows](https://github.com/Ohjurot/DualSense-Windows) a78fbab|VS19_Solution、DS5W_Test/wWinMain、IO 和 DS5_Output。Windows HID 初始化、马达与旧扳机实现可参考，不采用其校准及其他模式|实现 MIT，协议另有说明|
|[DualSense-C-SDK](https://github.com/herbertyeung/DualSense-C-SDK) 63b6a28|Windows CMake ≥3.24、C++17、c_api_sample/usb_events。src/output_report.cpp 与 audio_wasapi_win.cpp 说明区域编码、容器匹配和四声道检查|MIT|
|[Haptic Designer](https://github.com/Jellybit/DualSense-Haptic-Designer) e4653e8|Electron/Vite，npm run build 或 dist。mixer.ts、triggerEffects.ts、设计器及测试展示分轨、曲线、WAV 试听与导出|MIT，手柄 GLB 另为 CC BY 4.0，未使用|
|[SDL](https://github.com/libsdl-org/SDL) 3262a13|CMake 或 VS，testcontroller.c 与 SDL_hidapi_ps5.c。传统左右马达、输出串行、退出仿真时释放低两位。不引入整库|zlib|
|[PetitPlanetTool](https://github.com/yamadafz/PetitPlanetTool) 117c15a|net10.0-windows、WinForms 入口、GamepadService、build_exe.bat。仅核对游戏定向与控制器操作，排除依赖游戏内部状态的路径，不构建、不运行|MIT 仓库声明，外部二进制未采纳|
|[NAudio](https://github.com/naudio/NAudio) 0776b81|.NET SDK、WasapiLoopbackCapture 和同名测试、Directory.Build.props。默认设备回环不满足限定进程要求，保留缓冲与格式处理思路|MIT|
|[DSXLite](https://github.com/jeffcai8888/dsxlite) 4e5d5f7|dotnet build，CLI 触觉探针、StereoRingBuffer、DualSenseHapticsOutput。模式互斥值得核对，系统回环不可用。TriggerEffects 枚举与另两库有冲突，不采用|项目树未见独立 LICENSE，按未授权处理|
|[ApplicationLoopback](https://github.com/microsoft/Windows-classic-samples/tree/main/Samples/ApplicationLoopback) 434f600|VS C++ 示例 ApplicationLoopback.cpp、LoopbackCapture.cpp。异步激活、包含 PID 树和共享格式转换。[平台要求](https://learn.microsoft.com/en-us/samples/microsoft/windows-classic-samples/applicationloopbackaudio-sample/) 为 build 20348 以上|MIT|
|[python-sounddevice](https://github.com/spatialaudio/python-sounddevice) 30f7307|pyproject、PortAudio/CFFI、play_sine.py、check_output_settings 和 WasapiSettings。设备索引不能单独证明 HID 归属，改用原生 WASAPI|MIT，未分发 PortAudio|

[SDK 编码](https://github.com/herbertyeung/DualSense-C-SDK/blob/63b6a28/src/output_report.cpp)和[设计器编码](https://github.com/Jellybit/DualSense-Haptic-Designer/blob/e4653e8/src/renderer/src/device/triggerEffects.ts)共同支持 0x05 释放、0x21 区域阻力、0x26 区域振动。后两者十区掩码、三位档值减一、振动频率在块内偏移 9。仅开放这个子集。软件交叉核对不证明用户设备的物理响应。
