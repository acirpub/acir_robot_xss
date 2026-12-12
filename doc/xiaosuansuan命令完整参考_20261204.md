# `xiaosuansuan` 命令完整参考

本文档对应当前 `acir_robot_xss` 源码中的 CLI 实现。命令的调用后端由 `configs/cli/config.yaml` 统一决定，执行命令时不需要指定 `direct` 或 `ros2`。

## 1. 使用前提

查看当前后端配置：

```yaml
cli:
  backend: ros2       # ros2 或 direct
  connect_timeout: 3.0
  command_timeout: 120.0
```

- `backend: direct`：命令直接创建原生能力模块并打开相应硬件，适合单模块调试。
- `backend: ros2`：命令调用常驻 ROS 2 节点。需要先启动桌面的“启动小算算 ROS 2”。
- 两种方式不要同时操作同一硬件。
- ROS 2 节点不可用时，命令会报 `SERVICE_UNAVAILABLE`，不会自动改用 direct。

命令中的引号应使用英文半角引号：

```bash
xiaosuansuan say "你好"
```

不要输入中文弯引号 `“你好”`。

## 2. 总体语法

```text
xiaosuansuan [--json] [--verbose] <命令> [参数]
```

全局选项应写在具体命令前面：

| 选项 | 含义 |
|---|---|
| `--json` | 将最终结果输出为单行 JSON，便于脚本解析。 |
| `--verbose` | 输出调试日志和异常堆栈。 |
| `-h`、`--help` | 显示帮助。也可用于子命令，例如 `xiaosuansuan move -h`。 |

示例：

```bash
xiaosuansuan --json status speech
xiaosuansuan --verbose say "测试语音"
```

## 3. 基础信息与状态

### 3.1 查看 CLI 版本

```bash
xiaosuansuan version
```

该命令不连接 ROS 2，也不打开任何硬件。

### 3.2 查看机器人能力

```bash
xiaosuansuan capabilities
```

- direct 模式读取当前硬件配置。
- ROS 2 模式分别查询 Speech、Camera、Screen、Motion、Input 节点公布的能力。
- 可用于确认可用音色、表情、关节和预设动作。

### 3.3 查看状态

```bash
xiaosuansuan status
xiaosuansuan status configured
xiaosuansuan status speech
xiaosuansuan status camera
xiaosuansuan status screen
xiaosuansuan status motion
xiaosuansuan status input
```

`status` 不指定模块时等同于 `status configured`，返回机器人能力配置。其余选项返回对应模块的实时状态。

## 4. 语音命令

### 4.1 播报文字

```text
xiaosuansuan say <文字> [--voice 音色] [--speed 倍速] [--timeout 秒]
```

示例：

```bash
xiaosuansuan say "你好，我是小算算"
xiaosuansuan say "欢迎参观" --voice zf_002
xiaosuansuan say "请看左侧屏幕" --voice zm_010 --speed 1.1
xiaosuansuan say "这是一段较长的播报" --timeout 180
```

参数：

| 参数 | 默认值 | 含义 |
|---|---:|---|
| `text` | 必填 | 要播报的文字。包含空格时必须加英文引号。 |
| `--voice` | 配置文件默认音色 | 指定 TTS 音色。 |
| `--speed` | `1.0` | 播报速度倍率，必须为正数。 |
| `--timeout` | `120` | 最长等待时间，单位为秒。 |

当前配置中的音色：

- 女声：`zf_001`、`zf_002`、`zf_003`、`zf_004`、`zf_005`
- 男声：`zm_009`、`zm_010`、`zm_011`、`zm_012`、`zm_013`

### 4.2 监听 ASR 结果

```text
xiaosuansuan listen [--once] [--timeout 秒]
```

示例：

```bash
xiaosuansuan listen
xiaosuansuan listen --once
xiaosuansuan listen --once --timeout 15
xiaosuansuan listen --timeout 60
```

- 不带参数：持续输出完整句 ASR 结果，按 `Ctrl+C` 退出。
- `--once`：获得一条识别结果后退出。
- `--timeout`：到达指定秒数后退出。
- ROS 2 模式订阅 `speech/asr`，不会重新加载 ASR 模型。

## 5. 摄像机命令

### 5.1 实时预览

```bash
xiaosuansuan see
xiaosuansuan see --timeout 10
```

打开图像预览窗口。按 `Q` 或 `Esc` 关闭。

`--timeout` 是等待首帧或后续图像的超时时间，默认 `5` 秒，不是预览总时长。

### 5.2 保存一帧图像

```bash
xiaosuansuan see --save ~/camera.jpg
xiaosuansuan see --save /tmp/robot.png --timeout 10
```

保存当前摄像机图像到指定路径。文件格式由扩展名决定。

## 6. 屏幕与表情命令

### 6.1 显示表情

完整形式：

```bash
xiaosuansuan display expression happy
xiaosuansuan display expression surprise
```

兼容简写：

```bash
xiaosuansuan expression happy
xiaosuansuan expression sad
```

当前表情资源：

```text
neutral  happy  angry  dizzy  disgust  sad
fear     surprise  sleep  silent  sympathy
```

命令设置成功后立即返回，不进行固定时长等待，也不会自动恢复表情。需要恢复默认表情时，应显式执行：

```bash
xiaosuansuan expression neutral
```

### 6.2 显示文字

```text
xiaosuansuan display text <top|bottom> <文字>
    [--alignment left|center|right]
```

示例：

```bash
xiaosuansuan display text top "正在聆听"
xiaosuansuan display text bottom "您好，欢迎参观"
xiaosuansuan display text bottom "请看左侧屏幕" --alignment left
```

参数：

| 参数 | 默认值 | 含义 |
|---|---:|---|
| `region` | 必填 | `top` 顶部或 `bottom` 底部。 |
| `text` | 必填 | 显示文字。 |
| `--alignment` | `center` | `left`、`center` 或 `right`。 |

CLI 设置的文字会持续显示，不会自动清除。清除文字必须显式执行：

```bash
# 清除全部文字
xiaosuansuan display clear

# 只清除顶部或底部文字
xiaosuansuan display clear top
xiaosuansuan display clear bottom
```

## 7. 运动命令

运动命令使用逻辑角度，单位为度；速度单位为度/秒。实际可用关节和限位由硬件型号配置决定，可通过下面的命令查询：

```bash
xiaosuansuan capabilities
xiaosuansuan move status
```

### 7.1 查看关节状态

```bash
xiaosuansuan move status
```

返回各关节的名称、当前位置、目标位置、状态及位置有效性。

### 7.2 全部关节复位

```bash
xiaosuansuan move reset
```

将当前型号已配置的头部和手臂关节恢复到各自的 `home_position`。

### 7.3 执行预设动作

```text
xiaosuansuan move gesture <动作名> [角度]
```

示例：

```bash
xiaosuansuan move gesture greet
xiaosuansuan move gesture nod
xiaosuansuan move gesture shake_head
xiaosuansuan move gesture turn_head_left 20
xiaosuansuan move gesture head_down 10
xiaosuansuan move gesture point_left 60
xiaosuansuan move gesture reset
```

当前预设动作：

| 动作名 | 含义 | 硬件要求 |
|---|---|---|
| `none` | 不执行动作 | 无 |
| `nod` | 点头 | 俯仰关节 |
| `shake_head` | 摇头 | 旋转关节 |
| `turn_head_left` | 向左转头 | 旋转关节 |
| `turn_head_right` | 向右转头 | 旋转关节 |
| `head_up` | 抬头 | 俯仰关节 |
| `head_down` | 低头 | 俯仰关节 |
| `wave_left_hand` | 左手挥手 | 左臂前后摆动关节 |
| `wave_right_hand` | 右手挥手 | 右臂前后摆动关节 |
| `greet` | 右手打招呼 | 右臂前后摆动关节 |
| `surprise` | 双臂惊讶动作 | 左右臂前后摆动关节 |
| `move_left_arm` | 左臂普通抬起后回位 | 左臂前后摆动关节 |
| `move_right_arm` | 右臂普通抬起后回位 | 右臂前后摆动关节 |
| `point_left` | 左臂水平指向后回位 | 左臂指向关节 |
| `point_right` | 右臂水平指向后回位 | 右臂指向关节 |
| `reset` | 所有关节回零位 | 至少配置一个关节 |

动作是否可用取决于机器人型号。例如 M2601 没有手臂指向关节，因此不支持 `point_left` 和 `point_right`。

可选角度对转头、抬头、低头、普通抬臂和指向动作有效。点头、摇头、挥手和惊讶动作使用 `configs/motion/gestures.yaml` 中的完整轨迹参数。

兼容动作别名：

| 别名 | 实际动作 |
|---|---|
| `head_nod` | `nod` |
| `head_shake` | `shake_head` |
| `head_left` | `turn_head_left` |
| `head_right` | `turn_head_right` |
| `arm_left` | `move_left_arm` |
| `arm_right` | `move_right_arm` |

### 7.4 头部方向简写

```text
xiaosuansuan move head <left|right|up|down> [角度]
```

示例：

```bash
xiaosuansuan move head left 20
xiaosuansuan move head right 20
xiaosuansuan move head up 10
xiaosuansuan move head down 10
```

不指定角度时使用 `gestures.yaml` 中的默认头部动作角度。

### 7.5 指定关节绝对位置

```text
xiaosuansuan move joint <关节名> <绝对角度> [--speed 度/秒]
```

示例：

```bash
xiaosuansuan move joint head_yaw 20
xiaosuansuan move joint head_pitch 10 --speed 30
xiaosuansuan move joint left_arm_swing 45 --speed 80
xiaosuansuan move joint right_arm_point 60 --speed 80
```

默认速度为 `50` 度/秒。目标角度和速度仍会受到当前硬件配置中的软限位和最大速度限制。

可能的关节名：

```text
head_yaw
head_pitch
left_arm_swing
right_arm_swing
left_arm_point
right_arm_point
```

其中 `left_arm_point`、`right_arm_point` 只存在于双自由度手臂型号。

### 7.6 手臂相对运动

标准语法：

```text
xiaosuansuan move arm <left|right> <swing|point>
    <forward|backward|up|down> [角度] [--speed 度/秒]
```

推荐用法：

```bash
# 前后摆动关节
xiaosuansuan move arm left swing forward 30
xiaosuansuan move arm left swing backward 30
xiaosuansuan move arm right swing forward 30 --speed 80
xiaosuansuan move arm right swing backward 30 --speed 80

# 水平指向关节
xiaosuansuan move arm left point up 30
xiaosuansuan move arm left point down 30
xiaosuansuan move arm right point up 30
xiaosuansuan move arm right point down 30
```

兼容旧式简写，省略 `swing` 时默认控制前后摆动关节：

```bash
xiaosuansuan move arm left up 5
xiaosuansuan move arm left down 5
xiaosuansuan move arm right up 5
xiaosuansuan move arm right down 5
```

- 相对角度默认为 `5` 度。
- 速度默认为 `80` 度/秒。
- `forward` 和 `up` 增加逻辑角度。
- `backward` 和 `down` 减少逻辑角度。
- 命令会先读取当前反馈位置，再计算绝对目标；没有有效位置反馈时会拒绝执行。
- `point` 只适用于配置了水平指向关节的机器人型号。

## 8. 物理输入命令

```text
xiaosuansuan input [--key 键名] [--once] [--timeout 秒]
```

示例：

```bash
xiaosuansuan input
xiaosuansuan input --once
xiaosuansuan input --key ENTER --once
xiaosuansuan input --key SPACE --timeout 30
```

- 不带参数：持续输出键盘或其他输入设备事件，按 `Ctrl+C` 退出。
- `--key`：只接收指定的 `input_id` 或 `key_code`。
- `--once`：收到一条符合条件的事件后退出。
- `--timeout`：到达指定时间后退出。
- 不同场景可以自行解释同一个键的业务含义，Input 模块只输出原始标准化事件。

## 9. 常用组合示例

```bash
# 确认 ROS 2 Speech 节点是否正常
xiaosuansuan --json status speech

# 播报并显示表情
xiaosuansuan expression happy
xiaosuansuan say "您好，欢迎参观"

# 打招呼
xiaosuansuan move gesture greet

# 保存当前相机图像
xiaosuansuan see --save ~/robot_camera.jpg

# 所有关节回零
xiaosuansuan move reset
```

## 10. 退出码

| 退出码 | 标识 | 含义 |
|---:|---|---|
| `0` | `OK` | 执行成功。 |
| `2` | `INVALID_ARGUMENT` | 参数或配置错误。 |
| `3` | `UNSUPPORTED` | 当前型号不支持该能力或动作。 |
| `4` | `NOT_READY` / `BUSY` | 模块未就绪或资源被占用。 |
| `5` | `SERVICE_UNAVAILABLE` | ROS 2 服务、Action 或 Topic 发布者不可用。 |
| `6` | `DEVICE_ERROR` / `EXECUTION_FAILED` / `OUT_OF_RANGE` | 设备、执行或限位错误。 |
| `7` | `TIMEOUT` | 等待结果超时。 |
| `8` | `CANCELLED` | 任务被取消。 |
| `130` | `INTERRUPTED` | 用户通过 `Ctrl+C` 中断。 |

脚本可以根据退出码判断结果：

```bash
xiaosuansuan say "测试"
echo $?
```

也可以使用 JSON 输出：

```bash
xiaosuansuan --json status screen
```

返回格式：

```json
{
  "ok": true,
  "code": "OK",
  "message": "screen 状态",
  "data": {}
}
```
