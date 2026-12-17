# 基于在线大模型的对话机器人示例

## 功能

`direct_dialogue_robot.py` 和 `ros2_dialogue_robot.py` 串联以下能力：

1. Speech ASR 识别完整语句；
2. OpenAI-compatible 在线大模型生成回复；
3. 模型从当前机器人实际支持的表情和预定义动作中选择一项；
4. Display 显示表情和回复文本；
5. Motion 执行经过本地限位校验的固定动作；
6. Speech TTS 播报回复。

模型不能生成舵机编号、角度、速度、串口命令或任意函数名。程序只接受
`reply/expression/action` 三个字段，并对表情和动作进行白名单校验。

## 使用前提

- 直接能力版本运行前，应停止原小算算程序及ROS 2能力节点，避免资源冲突；
- ROS 2版本运行前，应先启动小算算ROS 2能力节点；
- 按机器人实际硬件确认 `src/capabilities` 下的 Speech、Display、Motion 配置；
- 主机能访问所配置的在线模型接口；
- 不要把 API Key 写进源码或 YAML。

默认配置使用通义千问 OpenAI-compatible 地址和 `qwen-plus`。也可以通过环境变量覆盖：

```bash
export LLM_API_KEY='填写实际密钥'
export LLM_BASE_URL='https://dashscope.aliyuncs.com/compatible-mode/v1'
export LLM_MODEL='qwen-plus'
```

该示例只读取当前进程的环境变量，不会自动加载任何 `runtime.env`，也不会兼容读取旧机器人的私密配置。
请在启动命令所在的同一终端先设置 `LLM_API_KEY`。

## 运行

### 直接能力版本

在安装目录执行：

```bash
cd ~/acir_robot_xss
./run_python.sh examples/dialogue_robot/direct_dialogue_robot.py
```

该版本直接打开麦克风、扬声器、屏幕和舵机串口，运行前必须先停止ROS 2能力节点。

### ROS 2持久客户端版本

Conda 安装目录、环境名和 ROS 发行版统一在 configs/runtime.yaml 设置。可以先运行以下检查，无需密钥，不会启动对话或机器人节点。

```bash
bash examples/dialogue_robot/run_ros2_dialogue.sh --check-env
```


先启动能力节点：

```bash
./tools/ros2/start_ros2.sh
```

然后运行：

```bash
./examples/dialogue_robot/run_ros2_dialogue.sh
```

ROS 2版本在应用整个生命周期内只创建一个客户端，不会每轮对话重新创建ROS节点，
也不会直接打开硬件资源。

ROS 2 版本不能通过 `run_python.sh` 启动：该脚本为直接能力调用刻意清空
`PYTHONPATH`，会同时移除 `rclpy` 和工作空间接口的路径。
`run_ros2_dialogue.sh` 会按 Conda、ROS 2、本地工作空间的顺序正确加载环境。

说“退出测试”“结束对话”或“退出对话”可结束；也可按 `Ctrl+C`。

仅测试在线模型和 TTS，不打开表情屏及舵机：

```bash
./run_python.sh examples/dialogue_robot/direct_dialogue_robot.py \
  --no-display --no-motion --once-text '你好，请介绍一下自己'
```

仅关闭某项能力：

```bash
./run_python.sh examples/dialogue_robot/direct_dialogue_robot.py --no-motion
./run_python.sh examples/dialogue_robot/direct_dialogue_robot.py --no-display
```

交互记录默认写入 `test_results/dialogue_robot.jsonl`，不记录 API Key。

## 当前动作白名单

- `none`：不运动；
- `nod`：点头；
- `shake_head`：摇头；
- `turn_head_left`、`turn_head_right`：头部左右转动；
- `head_up`、`head_down`：头部向上抬起、向下低头；
- `wave_left_hand`、`wave_right_hand`：左右手招手；
- `greet`：右手招手欢迎；
- `surprise`：双臂抬起后全身复位；
- `move_left_arm`、`move_right_arm`：左右手臂抬起，空闲5秒后回零；
- `point_left`、`point_right`：左右指向关节向外抬起，空闲5秒后回零；
- `reset`：所有已配置关节回到逻辑零位。

程序只把机器人配置中确实存在对应关节的动作提供给大模型。动作轨迹、角度、速度和
停顿时间由 `configs/capabilities/motion/gestures.yaml` 配置，并再次受到当前型号 Motion 软限位约束。
预设 gesture 与旧机器人代码一致，采用“下发目标角度＋按时间停顿”的节拍，不等待每一步
到位反馈；设备预检、软限位、串口写入结果和动作互斥仍然有效。程序启动时的 `zero_all()`
属于初始化流程，仍保留位置反馈核验。

用户明确说出角度时，对话程序直接从原始 ASR 文本提取数值，不让大模型猜测角度。例如
“左手抬到30度”和“左手抬到90度”会分别向 `move_left_arm` 传入30°和90°；支持阿拉伯数字、
全角数字以及“一百五十度”等中文数字。没有说角度时继续使用 `gestures.yaml` 中的默认值，
最终目标始终受当前型号的关节软限位约束。

`nod` 默认保留30秒冷却，用于抑制大模型在普通对话中频繁自动点头；用户明确说“点头”或
“点点头”时会标记为显式动作并绕过冷却，因此人工指令可以连续执行。动作互斥仍然有效，
如果上一动作尚未结束，新动作仍会返回忙碌提示。
# 键盘中断

默认加载 `configs/capabilities/input/N2601.yaml`。普通 Enter 和数字键盘 Enter 在当前对话应用中映射为
`interrupt_and_listen`：机器人播报过程中按下后会取消当前 TTS，并切换回“正在聆听”。如果
现场没有配置USB键盘或尚未安装 `evdev`，可通过 `--no-input` 临时禁用输入能力。

