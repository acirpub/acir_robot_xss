# ACIR 小算算机器人开发系统

小算算是一款教学实验机器人，能力完整、架构开放、支持创新，支持各种人工智能教学实验。
项目按三个层级组织机器人代码。应用可以直接使用基础能力和智能行为，无需启动智能体。

| 目录 | 职责 | 示例 |
|---|---|---|
| [capabilities](src/capabilities/) | 硬件访问、资源独占和基础控制 | 采集音频、显示表情、控制关节 |
| [intelligence](src/intelligence/) | 语音处理、智能感知和实时行为 | ASR、TTS、面部跟随、听声转头、主动问好 |
| [agent](src/agent/) | 跨任务的上下文、推理、规划和执行管理 | 已建立包结构，具体功能待实现 |

业务应用放在 [apps](apps/README.md)，示例保留在 `examples/`。详见[代码目录和文件结构说明](doc/代码目录和文件结构说明_20261123.md)。

## Linux 运行环境

统一入口为 `configs/runtime.yaml`。安装脚本、原生运行脚本、CLI、ROS 2 节点和对话示例均使用同一解析器。Ubuntu 需要系统 Python 3 及 `python3-yaml`，解析时不依赖已激活的 Conda 环境。

```yaml
conda_home: auto
env_name: acir_robot_xss
env_prefix: auto
ros_distro: jazzy
```

自动模式先检查 `CONDA_EXE`，再依次检查 `~/miniconda3`、`~/anaconda3`、`~/miniforge3` 和 PATH。运行时会跳过缺少目标 Python 的安装。如果有多套同名环境，可将 `conda_home` 固定为 `~/anaconda3`。自定义环境路径用 `env_prefix`，显式指定的无效路径会报错。

临时覆盖可使用 `ACIR_ROBOT_XSS_CONDA_HOME`、`ACIR_ROBOT_XSS_ENV_NAME`、`ACIR_ROBOT_XSS_ENV_PREFIX`、`ACIR_ROBOT_XSS_PYTHON` 或 `ACIR_ROBOT_XSS_ROS_DISTRO`。设置 `ACIR_ROBOT_XSS_CONFIG_DIR` 时请将 runtime.yaml 一并放到指定目录。安装时仍支持 XSS_CONDA_EXE、XSS_ENV_NAME、XSS_ENV_DIR。

```bash
cd ~/acir_robot_xss
/usr/bin/python3 -I src/runtime/conda_env.py --python
bash examples/dialogue_robot/run_ros2_dialogue.sh --check-env
```

第二条检查需要已构建的 ROS 2 工作区，不需要密钥，不启动节点或对话。环境配置变更在下次启动时生效。

## 已实现功能

| 模块 | 功能 |
|---|---|
| Audio | 麦克风采集、时间戳 PCM 广播、扬声器播放和音频设备独占 |
| Speech | 中文 Paraformer/FSMN、本地 Silero、完整句识别、ASR 开关、离线中英文混合 TTS、播放等待/取消和半双工屏蔽 |
| Vision | 普通相机 BGR 采集、单次打开、多订阅、最新帧、采集状态、断线重连、分辨率校验的标定读取 |
| Display | 表情视频循环、文字区域、到期清除、图标、分层合成、配置屏幕定位、实际呈现后返回 |
| Motion | 配置关节能力、绝对位置和速度、持续目标、任务、取消/停止、安装反向、限位、两次新鲜反馈到位、HOLD/RELEASE |

## 安装

在本项目根目录、目标虚拟环境中执行：

```bash
python -m pip install --no-deps -e .
```

然后根据需要安装依赖，例如 `python -m pip install -e ".[vision,display,motion]"`。
Audio/Speech 额外需要 PyTorch、FunASR、Silero VAD、sounddevice、Kokoro，及现用机器人环境中的
`easy_tts_server` 包。该包当前没有在公共 pip 源找到，不将其作为自动可安装依赖承诺。
各后端依赖均在启动/实际使用时加载，单独使用 Vision 不需要 ASR/TTS 或 ROS2。

安装名称为 acir-robot-xss-capabilities，正式导入命名空间为 acir_robot_xss。
`src/` 直接映射到 `acir_robot_xss` 包。安装后可分别导入 `acir_robot_xss.capabilities`、`acir_robot_xss.intelligence` 和 `acir_robot_xss.agent`。

## 模型及资源

本 GitHub 源码仓库不保存 ASR、VAD、TTS 权重；`**/models/` 已由
`.gitignore` 排除。模型由离线安装包单独分发，部署时按下列目录恢复。
`src/models_manifest.json` 仅保留模型文件名、大小和哈希，用于安装校验，
不包含模型内容或访问凭据。

- `src/intelligence/speech/asr/models/paraformer`。
- `src/intelligence/speech/vad/models/fsmn`
- `src/intelligence/speech/vad/models/silero`
- `src/intelligence/speech/tts/models/zh`

安装包包含 models、assets、YAML 和热词等非代码文件。

## 使用：相机

```python
from acir_robot_xss.capabilities import Vision, VisionConfig

vision = Vision(VisionConfig(device=0))
with vision:
    sub = vision.subscribe_frames(lambda frame: print(frame.sequence, frame.image.shape))
    # 应用运行循环；图像只读，需要修改时复制。
    # 不应在这里另开同一 VideoCapture。
```

相机 start 表示后台采集工作已启动，不保证首帧已到。用 get_status/get_latest_frame 判断。
OpenCV 不能可靠跨平台枚举完整 UVC 模式，get_capabilities 明确返回 UNSUPPORTED，不编造列表。
当前相机标定支持 ROS camera calibration YAML 格式。

## 使用：表情屏幕

```python
from acir_robot_xss.capabilities import Display, DisplayConfig

display = Display(DisplayConfig.from_yaml("configs/capabilities/display/config.yaml"))
with display:
    display.set_expression("happy")
    display.set_text("bottom", "欢迎体验", duration=5)
    # 图标必须先注册到 catalog.yaml 的 icons。
```

默认 `monitor_index=0` 只是普通电脑示例，机器人须配置其表情屏。Linux 可配置
`output_name` 精确匹配 X11 输出，缺失时失败，不落到另一块屏。

`configs/capabilities/display/config.yaml` 默认使用 `backend: mpv`：由 mpv 直接循环播放表情视频，
Python 仅在表情或文字变化时通过 JSON IPC 更新播放器；顶部、底部文字使用 ASS OSD
显示，不再逐帧执行 OpenCV 缩放和 PIL 合成。该模式要求系统安装 `mpv`。可设置
`backend: auto` 在找不到 mpv 时记录警告并回退到 OpenCV，或设置 `backend: opencv`
固定使用旧的逐帧合成后端；位图图标目前仍需 OpenCV 后端。

## 使用：运动

默认由 `configs/robot.yaml` 选择机器人配置。目前提供：

- `N2601`：标准的小算算机器人，配备深度相机，左右手臂各有前后摆动和水平指向两个自由度。
- `M2601`：是小算算机器人的简配版本，名称为微算算机器人，配备普通高清摄像机，左右手臂各只有前后摆动一个自由度。

切换型号时修改 `configs/robot.yaml` 中的 `profile`。

```python
from acir_robot_xss.capabilities import Motion, MotionConfig, JointTarget

motion = Motion(MotionConfig.from_yaml("configs/capabilities/motion/N2601.yaml"))
with motion:
    print(motion.get_capabilities())
    # 确认真实关节配置和现场安全后才执行：
    # result = motion.move([JointTarget("head_yaw", 0.087266, 0.174533)], timeout=5).wait(6)
```

## 使用：音频与语音

```python
from acir_robot_xss.capabilities import Audio, AudioConfig
from acir_robot_xss.intelligence import Speech, SpeechConfig

audio = Audio(AudioConfig.from_yaml("configs/capabilities/audio/N2601.yaml"))
speech = Speech(audio, SpeechConfig.from_yaml("configs/intelligence/speech/config.yaml"))
with audio, speech:
    pcm = audio.subscribe_capture(lambda frame: print(frame.sequence, frame.samples.shape))
    asr = speech.subscribe_asr(lambda result: print(result.text))
    print(speech.speak("今天十点二摄氏度").wait(30))
```

设备、采样率和通道配置位于 `configs/capabilities/audio/`；ASR、VAD、TTS、音色和轮次参数位于
`configs/intelligence/speech/`。`Audio` 是唯一打开麦克风和扬声器的对象，采集帧会广播给 Speech、录音或其他订阅者。
`Speech` 只管理 VAD、ASR 和 TTS 算法，并通过注入的 `Audio` 实例采集和播放音频。
ASR/VAD/TTS 适配器和权重统一存储在 `intelligence/speech/`；它们不直接打开音频硬件。
16k 采集、可配置输入通道选取，不暗中混合多麦克风；默认维持现有一声道输入。
VAD 窗口和前置补偿不重复拼接当前音频，最终 ASR 包含完整语音段。
TTS 权重已补齐，默认中文音色为 `zf_001`。`voices` 可配置 `zf_001` 至 `zf_005`、`zm_009` 至 `zm_013`，应用可通过 `Speech.get_capabilities()` 查询后传给 `Speech.speak()`。`local_chinese` 适配直接读取本地文件。

### 中英文混合播报

`Speech.speak()`、ROS 2 和 CLI 共用本地 Kokoro v1.1 中文模型和当前音色，无需下载英文权重或切换音色。

```bash
xiaosuansuan say "Hello, welcome to our laboratory."
xiaosuansuan say "欢迎来到 ACIR 实验室，今天我们学习 Python 和 ROS2。"
xiaosuansuan say "今天气温10.2度。It is 10.2 degrees today."
```

- `configs/intelligence/speech/tts.yaml` 中，`english.enabled` 默认开启，`accent` 可选 `us` 或 `gb`。英文发音使用 Misaki 和本地 eSpeak NG。
- `language: auto` 按数字两侧的文字判断读法，靠近汉字或没有语言线索时按中文读。可用 `zh` 或 `en` 固定数字和单位读法。
- `pronunciation.yaml` 定义缩写读音。例如 `ACIR: "A C I R"` 会逐字母朗读。词条区分大小写，`ROS2` 也匹配 `ROS 2`。修改后重启常驻语音节点。
- `Speech.get_capabilities()` 的 `tts_languages` 表示已启动的合成后端支持的语言，`asr_languages` 独立表示识别语言。

## 对话应用示例

`examples/dialogue_robot/` 提供两种实现：

- `direct_dialogue_robot.py`：直接调用 Python 能力 API，适合单进程真机测试；
- `ros2_dialogue_robot.py`：通过一个持久 ROS 2 客户端调用能力节点，不重复打开硬件。
- `run_ros2_dialogue.sh`：加载 Conda、ROS 2 和工作空间环境后启动 ROS 2 对话示例。

详细启动方式、环境变量、资源独占要求和动作白名单见
`examples/dialogue_robot/README.md`。

## 面部跟随示例

面部跟随分为视觉感知和行为控制两层：

- `intelligence/perception/vision` 检测人脸、保持稳定 `track_id` 并选择目标；
- `intelligence/behavior/face_follow` 负责迟滞死区、命令平滑、丢失保持和五秒无人回正；
- 摄像机和舵机分别由 ROS 2 `vision_node`、`motion_node` 唯一持有；
- 示例订阅 `perception/face_target`、`motion/joint_states`，向 `motion/head/cmd_stream` 发布头部目标。

常驻行为由 `intelligence_node` 管理。[主动问好与运行时配置](src/intelligence/behavior/auto_greet/README.md)介绍了临时参数、配置查询和恢复默认值。参见[面部跟随](src/intelligence/behavior/face_follow/README.md)和[听声转头](src/intelligence/behavior/sound_turn/README.md)。单独运行下方示例前，请先关闭常驻面部跟随和听声转头，让出头部控制权。

先启动 ROS 2 能力节点，再运行示例：

```bash
source /opt/ros/jazzy/setup.bash
source ~/acir_robot_xss/ros2_ws/install/setup.bash
python src/intelligence/behavior/face_follow/face_follow.py
```

算法参数位于 `configs/intelligence/perception/vision/face_detection.yaml` 和
`configs/intelligence/behavior/face_follow.yaml`。舵机方向和软限位仍以当前型号的 Motion 配置为准。

