# 面部跟随示例

本示例是 ROS 2 应用层客户端。摄像机只由 `vision_node` 打开，舵机串口只由
`motion_node` 打开；本示例不直接实例化原生 `Vision` 或 `Motion`。

先启动 ROS 2 能力节点，再在机器人虚拟环境及项目根目录运行：

```bash
source /opt/ros/jazzy/setup.bash
source ~/acir_robot_xss/ros2_ws/install/setup.bash
python src/intelligence/behavior/face_follow/face_follow.py
```

程序订阅 `vision/image_raw` 和 `motion/joint_states`，通过
`motion/get_capabilities` 获取头部限位，再向 `motion/head/cmd_pos` 发布控制指令。
按 `Ctrl+C` 只释放客户端订阅和行为资源，不会关闭 ROS 2 能力节点。

算法参数分别位于：

- `configs/intelligence/perception/vision/face_detection.yaml`
- `configs/intelligence/behavior/face_follow.yaml`

`max_detection_hz` 控制每秒最多执行多少次检测；`detection_width` 和
`detection_height` 只控制检测前的缩放尺寸，不改变 ROS 原始图像。检测框会自动换算回
原图坐标。若按比例缩小检测图像，`min_face_size` 也应按相同比例缩小。

舵机 ID、安装方向和物理软限位仍由当前机器人型号对应的 Motion 配置管理。

