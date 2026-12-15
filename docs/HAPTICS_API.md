# PetitPad 本地接口

沿用本机 HTTP 服务的 Host 和 Origin 检查。仅接受 JSON 对象。一般请求上限 64 KiB，WAV 导入接口上限 1,600,000 字节。错误返回 error。成功入队不等于硬件确认。接口不接受任意 PID、文件路径、HID 字节、音频设备 ID 或进程名称。

|方法与路径|请求和用途|
|---|---|
|GET /api/feedback|完整配置、样本索引和状态|
|GET /api/feedback/state|usb、pid、foreground、capturing、endpoint、verified、output、voices、processingMs、gait、period、impulses、queue、dropped、hidErrors、errors、log、波形和频谱|
|POST /api/feedback/save|config 为部分或完整版本 1 配置，校验后原子替换|
|POST /api/feedback/reset|恢复触觉默认，保留样本与原键位|
|POST /api/feedback/import|data 为裸 Base64 WAV，返回 wav 哈希，用作效果的 wav 字段并将 wave 设为 wav|
|POST /api/feedback/wave 或 preview|id 为效果名。前者仅离线生成左右波形，后者预览已存效果|
|POST /api/feedback/rumble|可选 strength、duration（秒），按当前执行器模式转换|
|POST /api/feedback/l2 或 r2|按各侧设置测试两秒，需要总扳机开关及对应轨道|
|POST /api/feedback/ch3、ch4、verify|逐侧试播后人工确认当前校验键|
|POST /api/feedback/cut、stop、resume|清除当前效果、紧急停止并锁定、解除锁定|
|POST /api/feedback/record|延迟 6 秒录制 2 秒，未标注前只在进程内保留最近片段|
|POST /api/feedback/label|event 为素材 ID，positive 为布尔值|
|POST /api/feedback/remove、export|前者按 key 删除本地标注，后者写入本机 ZIP 并返回 path|

## 震动控制字段

`tuning` 为内置波形版本，当前值为 2。载入缺少此字段的设置时，匹配旧版默认波形的项目自动升级。自定义波形、动作开关、强度和扳机路由保留。客户端应读取当前配置后按需提交更改。上钩默认使用 Impact，旧的 Interaction 路由也可读取。旧程序可能拒绝包含新增字段的设置，回退前应退出程序并保留新版配置副本。

版本 1 继续使用部分更新。布尔值 `grips`、`triggers` 和 `jump` 分别控制握把、扳机和跳跃两阶段。覆盖总开关时保留子项。`outputs` 的 `left`、`right`、`l2`、`r2` 各有布尔值 `enabled` 和 0–1 的 `gain`。每个 `effects` 项新增 0–1 的 `gain`。缺省的通道均开启，新增增益均为 1。自动反馈和扳机仍默认关闭。

关闭脚步与跳跃、将 R2 调到 60% 的请求体如下。

```json
{"config":{"jump":false,"effects":{"Footstep":{"enabled":false}},"outputs":{"r2":{"gain":0.6}}}}
```

保存会清空播放队列。自动触发遵守动作、分组和轨道开关。手动素材预览绕过自动条件，保留通道控制。动作识别与播放状态分开，静音时仍可检测并进入下一阶段。

stats 数组依次为待取帧数、采集不足块数、采集溢出包数、最近实取帧数和渲染队列见空次数。full 是渲染空间不足次数。gait 的 0/1/2/3 表示未定、慢走、普通、奔跑。period 为毫秒估计值。impulses 是声音冲击计数，不是游戏步数。log 中 confidence 为相似度。

原 /api/rumble 保留。旧 /api/haptics 配置及 events 字典保留兼容，不作为新系统的真值来源。新配置位于 %LOCALAPPDATA%/PetitPad/feedback/settings.json，未写入时从 assets/haptics 初始化。支持旧文件缺少字段，拒绝未知版本和非法值。无法解析时恢复默认需显式操作并另存 settings.backup.json。
