# 面部跟随

## 通过 CLI 控制常驻行为

使用 ROS 2 后端，首次更新需重新构建 ros2_ws。启动 `tools/ros2/start_ros2.sh` 后，
`intelligence_node` 默认待命，`motion_node` 的启动回零与跟随开关相互独立。

```bash
xiaosuansuan intelligence list
xiaosuansuan intelligence enable face_follow
xiaosuansuan intelligence status face_follow
xiaosuansuan intelligence pause face_follow
xiaosuansuan intelligence resume face_follow
xiaosuansuan intelligence disable face_follow
```

命令退出后跟随继续运行。暂停保留实例，关闭则释放实例，两者都不额外下发回零。
重复启用不会创建第二个跟随任务，也不会解除显式暂停。需要恢复时使用 resume。
重启后的默认值由 `configs/intelligence/config.yaml` 中的 `available` 和 `auto_start` 决定。
手动控制头部时优先执行手动动作，完成后再等待 3 秒。单独挥手不打断跟随。

正常无人时按 `return_home_seconds` 回中一次。人脸观测或头部反馈中断超过 1 秒时
进入 WAITING_DATA，停止产生跟随指令，数据恢复后重新计时。若启用时依赖未就绪，
检查 vision 和 motion 窗口，恢复后重新 enable。关闭跟随不会关闭共享人脸检测。

## 单独调试

本示例是 ROS 2 应用层客户端。摄像机只由 `vision_node` 打开，舵机串口只由
`motion_node` 打开；本示例不直接实例化原生 `Vision` 或 `Motion`。

先启动 ROS 2 能力节点，再在机器人虚拟环境及项目根目录运行：

```bash
source /opt/ros/jazzy/setup.bash
source ~/acir_robot_xss/ros2_ws/install/setup.bash
python src/intelligence/behavior/face_follow/face_follow.py
```

请先关闭同机同命名空间的托管跟随。两种方式共用进程锁，均订阅
`perception/face_target` 和 `motion/joint_states`，通过
`motion/get_capabilities` 获取头部限位，再向 `motion/head/cmd_stream` 发布控制指令。
按 `Ctrl+C` 只释放客户端订阅和行为资源，不会关闭 ROS 2 能力节点。

算法参数分别位于：

- `configs/intelligence/perception/vision/face_detection.yaml`
- `configs/intelligence/behavior/face_follow.yaml`

`max_detection_hz` 控制每秒最多执行多少次检测；`detection_width` 和
`detection_height` 只控制检测前的缩放尺寸，不改变 ROS 原始图像。检测框会自动换算回
原图坐标。若按比例缩小检测图像，`min_face_size` 也应按相同比例缩小。

舵机 ID、安装方向和物理软限位仍由当前机器人型号对应的 Motion 配置管理。

