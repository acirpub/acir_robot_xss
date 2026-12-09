# Conda独立环境安装

安装原生 Vision、Display、Motion、Speech 能力及测试工具，不需要ROS2。使用新的 `acir_robot_xss` conda环境，Python 3.12；不克隆或继承 `robot_sys`，不修改base及其他应用的包，也不自动修改机器人启动入口。

2026-11-20已在120实际创建 `/home/acir/anaconda3/envs/acir_robot_xss` 并验证通过：torch/torchaudio2.7.1、CUDA12.6、GPU ASR、Silero VAD、中文TTS合成、29个模型文件哈希、40项自动测试及 `pip check`。TTS生成约3.87秒WAV，未播放；未驱动硬件。

## 基础条件

- Ubuntu 24.04、Linux x86_64，已安装Miniforge/Miniconda/Anaconda。
- NVIDIA驱动已可通过 `nvidia-smi` 使用。安装的torch/torchaudio为2.7.1、CUDA12.6运行库，不需另装完整CUDA Toolkit。
- X11桌面用于表情屏；SSH显示需要有效的 `DISPLAY` 和 `XAUTHORITY`。
- 完整工程含本地模型、视频、字体和 `install/wheels`。相机、串口、屏幕等配置必须按目标机器人调整。

系统依赖预先安装：

```bash
sudo apt install build-essential libportaudio2 libsndfile1 libgl1 libglib2.0-0t64 x11-xserver-utils mpv
```

安装脚本不执行sudo，不安装系统包。Conda提供Python，不需要系统的python3-venv包。

## 一键安装

```bash
cd ~/acir_robot_xss
bash install/install.sh cuda
```

脚本自动查找conda，依次支持当前conda可执行程序及用户目录中的miniforge3、miniconda3、anaconda3。默认创建 `<conda根目录>/envs/acir_robot_xss`，从conda-forge镜像安装Python和pip，再安装锁定的Python依赖、匹配的GPU版torch/torchaudio、TTS wheel及本项目。

环境创建和依赖安装需要联网。模型推理使用工程本地模型。默认清华镜像，可配置：

```bash
XSS_CONDA_EXE="$HOME/miniforge3/bin/conda" \
XSS_ENV_NAME=acir_robot_xss \
bash install/install.sh cuda
```

其他变量：

| 变量 | 含义 |
|---|---|
| `XSS_ENV_NAME` | 默认 `acir_robot_xss` |
| `XSS_ENV_DIR` | 指定环境绝对路径，覆盖名称对应路径 |
| `XSS_CONDA_CHANNEL` | Conda channel URL |
| `XSS_CONDA_OFFLINE=1` | 仅使用已有conda缓存，缓存齐全时可用；pip仍按其源安装 |
| `PIP_INDEX_URL` | Python包镜像 |
| `XSS_TORCH_INDEX_URL` | PyTorch源，CUDA模式默认同pip源；必须提供CUDA12.6的2.7.1包 |

拒绝修改base、`robot_sys`及已有的非本脚本管理的环境，避免误覆盖其他程序。新环境中使用 `.acir-xss-installer` 标记，后续可重复安装。同名环境已被其他程序使用时，请换一个新名称。

`environment.yml` 是Python启动环境说明；完整安装必须运行 `install.sh`，单独 `conda env create` 不会安装全部模型推理依赖。

## 使用

```bash
conda activate acir_robot_xss
cd ~/acir_robot_xss
python tools/commissioning/hardware_test.py
```

也可以不激活环境：

```bash
conda run --no-capture-output -n acir_robot_xss python ~/acir_robot_xss/tools/commissioning/hardware_test.py
```

硬件测试会播报、打开设备并驱动关节，请先停止旧机器人程序并做好现场准备。安装脚本的验证不播放声音、不打开相机、麦克风、屏幕或串口，不驱动舵机。

## 安装文件与验证

- `requirements.in`：直接依赖，含干净环境验证发现需显式补齐的 `click==8.1.8`。
- `requirements.lock.txt`：完整解析依赖锁；torch/torchaudio和本地TTS包由脚本单独安装。
- `conda-linux-64.explicit.txt`：Conda基础环境精确包URL锁，默认优先使用；显式指定 `XSS_CONDA_CHANNEL` 时改由该源解析Python3.12。
- `wheels/easy_tts_server-0.1.0-py3-none-any.whl`：120现有TTS源码的内部部署包。
- `vendor/easy_tts_server`：源码、打包元数据和来源说明。源码未变，仅移除Jupyter等非运行依赖声明。
- `verify_environment.py`：设备无动作验证：环境隔离、GPU、本地模型哈希、ASR、VAD、TTS合成WAV。
- `SHA256SUMS`：安装文件和TTS包校验值。

TTS wheel不包含Kokoro权重；权重位于 `src/intelligence/speech/tts/models/zh`。适配器只用本地中文核心，不需要额外下载spaCy语言模型，但仍需要spaCy包及Kokoro声明的前端依赖。此包是内部快照，非上游新版本；对外再分发前核对原包和模型授权。

验证结果保存在 `test_results/standalone_environment.json`、`standalone_tts.wav`，Conda安装日志为 `test_results/conda_install.log`。旧 `.venv-clean` 是上一阶段的venv验证环境，保留作对照，当前安装方案已采用conda。
