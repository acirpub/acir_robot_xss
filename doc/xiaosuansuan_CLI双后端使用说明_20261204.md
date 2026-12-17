# xiaosuansuan CLI 双后端使用说明

## 后端配置

`xiaosuansuan` 的调用方式由 `configs/cli/config.yaml` 统一决定。命令行中不需要、也不提供重复的后端参数。

使用常驻 ROS 2 能力节点：

```yaml
cli:
  backend: ros2
  connect_timeout: 3.0
  command_timeout: 120.0
```

临时加载原生能力并直接打开硬件：

```yaml
cli:
  backend: direct
  connect_timeout: 3.0
  command_timeout: 120.0
```

配置值只能是 `direct` 或 `ros2`。配置错误时 CLI 会拒绝运行，不会自动切换后端。

### 智能行为管理（仅 ros2）

先启动 ROS 2。默认启动常驻 `intelligence_node`，面部跟随默认关闭。

```bash
xiaosuansuan intelligence list                 # 列出注册配置
xiaosuansuan intelligence status               # 所有行为的当前状态
xiaosuansuan intelligence enable face_follow   # 开始跟随，命令返回后继续运行
xiaosuansuan intelligence status face_follow   # 查询当前状态、目标和错误
xiaosuansuan intelligence pause face_follow    # 暂停，保留实例
xiaosuansuan intelligence resume face_follow   # 解除显式暂停
xiaosuansuan intelligence disable face_follow  # 关闭，不触发回零
xiaosuansuan intelligence enable sound_turn    # 听到问候向声源转头
xiaosuansuan intelligence status sound_turn    # 原始 DOA、有效样本数、目标与判定原因
xiaosuansuan intelligence pause sound_turn
xiaosuansuan intelligence resume sound_turn
xiaosuansuan intelligence disable sound_turn
xiaosuansuan intelligence enable auto_greet --greeting "欢迎来到实验室！" --set motion.enabled=false
xiaosuansuan intelligence configure auto_greet --config ~/visit.yaml --set policy.cooldown_seconds=60
xiaosuansuan intelligence config auto_greet    # 查看生效配置
xiaosuansuan intelligence configure auto_greet --reset
xiaosuansuan intelligence disable auto_greet
```

### 本机人员档案

在运行视觉节点的机器人上执行，使用相同的用户和配置目录。人员管理命令直接读写本机文件，无需启动 ROS 2。照片路径支持绝对路径和相对路径。

```bash
xiaosuansuan person add tian --name "田老师" --salutation "田老师" --photo ~/photos/tian.jpg
xiaosuansuan person add-photo tian ~/photos/tian2.jpg
xiaosuansuan person list
xiaosuansuan person reload
# 仅在需要删除登记档案、照片副本和缓存时执行
# xiaosuansuan person remove tian
```

按称呼问好仍需启用 `auto_greet`，配置与排查见[人员登记和称呼](../src/intelligence/behavior/auto_greet/README.md)。

`enable` 和 `configure` 支持 `--config`、可重复的 `--set`。详见[主动问好与动态配置](../src/intelligence/behavior/auto_greet/README.md)。运行时开关不会写回 YAML。默认启动策略和动作优先规则见[面部跟随说明](../src/intelligence/behavior/face_follow/README.md)。
听声转头需支持方向检测的麦克风阵列，安装和标定见[听声转头说明](../src/intelligence/behavior/sound_turn/README.md)。
服务为当前命名空间下的 `intelligence/get_capabilities`、`intelligence/get_status`、
`intelligence/get_config`、`intelligence/control`。心跳话题为 `intelligence/status`。

## 命令保持不变

```bash
xiaosuansuan say "你好"
xiaosuansuan listen --once
xiaosuansuan see
xiaosuansuan expression happy
xiaosuansuan move gesture greet
xiaosuansuan move head left 20
```

## 两种后端的区别

- `direct`：每条命令按需创建原生 Speech、Camera、Screen、Motion 或 Input 实例，适合硬件调试和没有 ROS 2 的环境。
- `ros2`：命令通过 Service、Action 和 Topic 调用常驻节点，不重复加载语音模型、不重复打开硬件，适合机器人正常运行。

ROS 2 模式必须先启动节点。可以双击桌面的“启动小算算 ROS 2”，也可以执行：

```bash
source /opt/ros/jazzy/setup.bash
source ~/acir_robot_xss/ros2_ws/install/setup.bash
ros2 launch acir_robot_xss_ros2 robot.launch.py
```

如果节点没有启动，CLI 会明确提示对应 Service 或 Action 不可用，不会自动回退到 `direct`，避免重复执行动作或争用硬件。

## Linux 启动包装器

`tools/xiaosuansuan` 会自动加载系统 ROS 2 和当前项目工作区，然后使用机器人专用 Conda Python 运行 CLI。因此正常使用无需在每个终端里手工执行多条 `source`。

Windows 或没有 ROS 2 的环境应将后端配置为 `direct`，并使用 Python 安装生成的 `xiaosuansuan` 命令。
