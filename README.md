# ACIR 小算算原生能力模块

本轮只实现 `src/capabilities`，不实现服务端、客户端、CLI 和 ROS2。导入不打开硬件、不初始化模型、不启动 GUI、不发运动命令。

## 安装

在本项目根目录、目标虚拟环境中执行：

```bash
python -m pip install --no-deps -e .
```

然后根据需要安装依赖，例如 `python -m pip install -e ".[camera,screen,motion]"`。
Voice 额外需要 PyTorch、FunASR、Silero VAD、sounddevice、Kokoro，及现用机器人环境中的
`easy_tts_server` 包。该包当前没有在公共 pip 源找到，不将其作为自动可安装依赖承诺。
各后端依赖均在启动/实际使用时加载，单独使用 Camera 不需要 ASR/TTS 或 ROS2。

安装名称为 acir-robot-xss-capabilities，正式导入命名空间为 acir_robot_xss。
源码按用户要求直接放在 src/capabilities，不增加 src/acir_robot_xss 层。

## 已实现功能

| 模块 | 功能 |
|---|---|
| Voice | 中文 Paraformer/FSMN、本地 Silero、完整句识别、共享订阅、ASR 开关、中文 TTS 适配、真实播放等待/取消、半双工屏蔽和状态清理 |
| Camera | 普通相机 BGR 采集、单次打开、多订阅、最新帧、采集状态、断线重连、分辨率校验的标定读取 |
| Screen | 表情视频循环、文字区域、到期清除、图标、分层合成、配置屏幕定位、实际呈现后返回 |
| Motion | 配置关节能力、绝对位置和速度、持续目标、任务、取消/停止、安装反向、限位、两次新鲜反馈到位、HOLD/RELEASE |

所有能力共享轻量结果/任务/事件契约和跨平台进程锁。多应用身份、优先级和租约留给未来 server；模块只做本地并发保护和硬件安全检查。

## 模型及资源

本 GitHub 源码仓库不保存 ASR、VAD、TTS 权重；`**/models/` 已由
`.gitignore` 排除。模型由离线安装包单独分发，部署时按下列目录恢复。
`src/models_manifest.json` 仅保留模型文件名、大小和哈希，用于安装校验，
不包含模型内容或访问凭据。

- `voice/asr/models/paraformer`：从现有机器人源码快照复制完整 Paraformer contextual。
- `voice/vad/models/fsmn`：从相同快照复制完整 FSMN-VAD。
- `voice/vad/models/silero`：从 silero-vad 6.2.3 wheel 提取本地 JIT 和许可；版本明确记录，不宣称与所有旧机器人版本相同。
- `src/models_manifest.json`：跨能力模块的模型分组及 SHA-256 清单，迁移打包时应随模型一起保留。
- `screen/assets`：现有 neutral、happy 表情视频及 SimHei 字体。
- `voice/tts/models/zh`：包含 Kokoro-82M-v1.1-zh 主模型，以及五个中文女声和五个中文男声音色权重，见该目录说明。

不保留 SenseVoice 和独立 Kokoro 分支，不生成伪权重。模型参数和词表保留原目录结构。
安装包必须包含 models、assets、YAML 和热词等非代码文件。运行缓存和协议日志放系统临时数据目录，配置及模型目录不写临时数据。

## 使用：相机

```python
from acir_robot_xss.capabilities import Camera, CameraConfig

camera = Camera(CameraConfig(device=0))
with camera:
    sub = camera.subscribe_frames(lambda frame: print(frame.sequence, frame.image.shape))
    # 应用运行循环；图像只读，需要修改时复制。
    # 不应在这里另开同一 VideoCapture。
```

相机 start 表示后台采集工作已启动，不保证首帧已到。用 get_status/get_latest_frame 判断。
OpenCV 不能可靠跨平台枚举完整 UVC 模式，get_capabilities 明确返回 UNSUPPORTED，不编造列表。
当前相机标定支持 ROS camera calibration YAML 格式。

## 使用：表情屏幕

```python
from acir_robot_xss.capabilities import Screen, ScreenConfig

screen = Screen(ScreenConfig.from_yaml("configs/screen/config.yaml"))
with screen:
    screen.set_expression("happy")
    screen.set_text("bottom", "欢迎体验", duration=5)
    # 图标必须先注册到 catalog.yaml 的 icons。
```

默认 monitor_index=0 只是普通电脑示例，机器人必须配置其表情屏，不能照抄。
Linux 可配置 output_name 精确匹配 X11 输出，缺失时失败，不落到另一块屏。
Windows 使用 monitor_index。默认后端支持 Windows/X11；原生 Wayland 未实现，明确失败。
OpenCV GUI 在独立线程运行，不能保证所有 GUI 平台后端均支持。嵌入 GUI 主线程的程序可注入 display_factory，后续实现主线程桥接。
表情切换不清除叠加层，旧文字到期不会清掉新文字；超长文字拒绝，不截断。

## 使用：运动

默认由 `configs/robot.yaml` 选择机器人配置。目前提供：

- `N2601`：深度相机的 RGB 设备编号为 4，左右手臂各有前后摆动和水平指向两个自由度。
- `M2601`：普通高清摄像机编号为 0，左右手臂各只有前后摆动一个自由度。

切换型号时修改 `configs/robot.yaml` 中的 `profile`。部署到其他机器人前，仍须按实际硬件核对舵机 ID、方向、限位、串口路径和停止策略；不能只根据系列名称直接启动运动能力。
YAML 中的位置、逻辑零位、容差使用度（`*_deg`），速度使用度/秒（`*_deg_s`），便于现场维护；加载后统一转换为 rad/rad/s，原生 Python API 的 `JointTarget` 仍使用 rad/rad/s。`home_position_deg` 是软件逻辑初始位，不会写入舵机物理原点。默认启动不自动回零、不改变物理原点、不释放手臂。

```python
from acir_robot_xss.capabilities import Motion, MotionConfig, JointTarget

motion = Motion(MotionConfig.from_yaml("configs/motion/N2601.yaml"))
with motion:
    print(motion.get_capabilities())
    # 确认真实关节配置和现场安全后才执行：
    # result = motion.move([JointTarget("head_yaw", 0.087266, 0.174533)], timeout=5).wait(6)
```

set_positions 更新绝对目标，不是相对运动。move 返回原生 Task；Task.cancel 是取消请求，
Task.wait 才能等待实际清理完成。wait 超时不等于任务取消。
关节到位使用新鲜反馈连续两次确认。默认 `arrival_policy=strict` 时，超时返回错误；N2601 显式使用 `arrival_policy=warn`，未进入位置容差时执行配置的停止策略、记录目标和实际角度并返回成功，应用继续运行。限位、反馈失效、串口故障和停止命令故障仍返回错误。
120 实机的停止命令无 ACK，现场配置显式使用 require_stop_ack=false；结果会清楚标记停止/锁力策略未确认，不宣称释放或锁力已验证。
协议角度精度为 0.1 度，位置容差必须考虑量化；硬件最小速度约为 1 度/秒，小于该值明确拒绝，避免底层悄悄提速。
单圈限制在 [-pi,pi]；不启用多圈或原点写入。

## 使用：语音

```python
from acir_robot_xss.capabilities import Voice, VoiceConfig

config = VoiceConfig.from_yaml("configs/voice/config.yaml")
voice = Voice(config)
with voice:
    sub = voice.subscribe_asr(lambda result: print(result.text))
    print(voice.speak("今天十点二摄氏度").wait(30))
```

Voice、ASR、VAD、TTS 和热词配置统一位于 `configs/voice/`。模型通过 `@package/` 路径引用源码包内的离线权重，不依赖工作目录。
16k 采集、可配置输入通道选取，不暗中混合多麦克风；默认维持现有一声道输入。
VAD 窗口和前置补偿不重复拼接当前音频，最终 ASR 包含完整语音段。
TTS 权重已补齐，默认中文音色为 `zf_001`。`voices` 可配置 `zf_001` 至 `zf_005`、`zm_009` 至 `zm_013`，应用可通过 `Voice.get_capabilities()` 查询后传给 `Voice.speak()`。`local_chinese` 适配直接读取本地文件，不采用不透明 factory 默认下载。
120 已验证模型和音频输出；其他机器仍需安装匹配第三方依赖。可设置 enable_tts=false 只使用 ASR。
TTS speed 使用播放采样率倍率，类似旧 playback_speed，会同时改变音高，不宣称无变调合成语速控制。
取消不能强杀正在运行的第三方推理线程；在途推理结束前任务不终结、不释放冲突资源，结果随后丢弃，不能播放。
close 无法在限时内完成清理时明确抛错并保留设备锁，不能宣称已关闭。

## 资源独占与服务边界

相机、音频和屏幕锁是遵守本协议的进程间保护。不能阻止不使用锁的第三方程序。
Windows 相机因缺可靠的跨后端设备标识，暂采用保守全局相机锁：可共享一个相机给多个消费者，尚不支持两个物理相机同时打开；Linux 按规范化设备路径锁定。
音频默认设备别名较多，暂用保守的 host-audio 锁；屏幕用 desktop 锁防止别名绕过。
锁文件持久存在是正常的，以操作系统锁状态判断，不靠“文件存在/PID存在”。当前锁目录按同机同用户部署设计，不提供恶意程序/跨用户安全隔离。
Motion 复用原 FashionStar uservo.py 协议代码，由一个总线对象拥有串口；其他线程只能通过模块访问。

## 验证

```bash
python -m unittest discover -s tests -v
```

测试使用模拟设备，检查硬件独占、相机共享/重连、限位、反向、忙闲、取消、反馈超时、停止失败、文字到期、ASR 关闭抑制旧结果、TTS 失败清理等。
模拟测试不能代替实机验证。2026-11-20 已部署到 120 的 ~/acir_robot_xss，独立 .venv 不修改原 robot_sys 包。
相机、屏幕、GPU ASR/TTS、麦克风采集和小幅头部运动已测试，详见 doc/120部署与真机测试记录_20261120.md。
没有运行手臂位置测试；现场语句识别和主观听感仍需使用者确认。测试后已恢复原小算算应用。
