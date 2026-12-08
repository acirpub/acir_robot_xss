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
