# 听声转头 sound_turn

启用后，机器人根据说话时的声源方向水平转头。默认只匹配完整问候语，支持“你好”“小算算你好”“你好小算算”“你好算算”“算算你好”。普通对话和仅有杂音时不主动转头。120 的标定值仅供同一安装方向的阵列使用。

## 安装与启动

- 麦克风需为单个支持 DOA 和 VAD 的 ReSpeaker USB 四麦阵列（2886:0018）。在运行 intelligence_node 的环境安装 `python -m pip install pyusb`，并确保系统有 libusb、运行账户有该 USB 设备的访问权限。只读 USB 控制参数，不接管录音接口。
- 将录音输入设为该阵列。speech_node、intelligence_node 应在同一机器人主机上运行，方向采样和语音片段使用同一单调时钟。
- 本次新增消息，首次使用时需重新构建 ROS 2 工作区并重启节点。启动前请确认关节回零活动范围内没有障碍物。

```bash
cd ~/acir_robot_xss/ros2_ws
source /opt/ros/jazzy/setup.bash
colcon build --symlink-install --cmake-args -DPython3_EXECUTABLE=/usr/bin/python3
cd ..
bash tools/ros2/start_ros2.sh
```

当 CLI 使用 ros2 后端，节点就绪后执行以下命令。默认不自动开启。

```bash
xiaosuansuan intelligence list
xiaosuansuan intelligence enable sound_turn
xiaosuansuan intelligence status sound_turn
xiaosuansuan intelligence pause sound_turn
xiaosuansuan intelligence resume sound_turn
xiaosuansuan intelligence disable sound_turn
```

## 标定与观察

1. 关闭面部跟随，保持机器人头朝正前方。在镜头正前方连续说一段非问候语，用 status 查看稳定的 `last_doa_deg`。将它填入 `configs/intelligence/behavior/sound_turn.yaml` 的 `front_deg`。
2. 到机器人自身左前方继续说话。若 DOA 沿圆周增大则 `sign: 1`，沿圆周减小则 `sign: -1`。阵列随头部转动用 `mount: head`，固定在躯干用 `mount: body`。
3. 修改参数后 disable 再 enable。分别在左前、正前、右前说问候语，每次间隔至少 6 秒。查看 `last_decision`、`valid_samples` 和 `target_deg`。负角向左，正角向右。command_sent 只表示已提交目标，不能证明舵机已到位。
4. 可同时 enable face_follow。手动头部指令优先，声源指令提交后按预计转动时间加 `hold_seconds` 暂让面部跟随，随后继续使用新的人脸数据。显式暂停的行为不会被自动恢复。暂停和关闭只停止产生新指令。

## 参数和诊断

- `trigger: speech` 对每个非空 ASR 结果尝试定位，仍须具备有效语音区间和稳定方向。默认 `greeting` 按 `phrases` 精确匹配，忽略标点、空格和模型标签。
- 默认 10 Hz 读取 DOA。使用 `speech/asr_timed` 中的 Silero 有声区间筛选方向，排除静音、机器人播报和过期反馈。原有 `speech/asr` 消息与订阅方式不变。
- 有效样本至少 3 个，最大离散角 25°。方向不稳定时仅接受占比至少 70% 的主方向簇。过期、缺失或中断的片段不触发转头。
- 默认冷却 5 秒，8° 内不动。目标超出 ±130° 时丢弃，其余目标和速度仍受当前机型的 head_yaw 软限位、速度上限约束。默认 40°/秒，保持 1 秒。
- 缺少依赖、没有唯一阵列、权限不足或缺少新鲜关节反馈时，启用失败。若连续三次采样出错则行为进入 ERROR，修复后重新 enable 即可。不会停用正常的听说和视觉功能。
