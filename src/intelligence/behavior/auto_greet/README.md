# 主动问好与运行时配置

`auto_greet` 默认关闭。它共享 `vision_node` 的 `perception/face_target`，通过 ROS 2 调用已有语音、表情和挥手接口。无需面部跟随，也可以同时开启 `face_follow` 和 `sound_turn`。问好行为不控制头部。

升级后按 [ROS 2 构建步骤](../../../../doc/ROS2接口与节点使用说明_20261204.md#构建) 更新 Python 包并重建工作区，重新加载环境，重启相关节点。CLI 使用 ros2 后端。建议首次验证时关闭挥手，确认手臂活动范围后再启用。

```bash
xiaosuansuan intelligence config auto_greet
xiaosuansuan intelligence enable auto_greet --greeting "您好，欢迎来到实验室！" --set motion.enabled=false
xiaosuansuan intelligence status auto_greet
xiaosuansuan intelligence configure auto_greet --expression happy --gesture greet --set motion.enabled=true
xiaosuansuan intelligence pause auto_greet
xiaosuansuan intelligence resume auto_greet
xiaosuansuan intelligence configure auto_greet --reset
xiaosuansuan intelligence disable auto_greet
```

## 让小算算称呼您为“田老师”

首次升级需要重建 ROS 2 工作区并重启视觉和智能行为节点，确保发布者和订阅者都用新版 `FaceObservation`。在机器人本机、与视觉节点相同的用户和配置环境下运行下列命令。登记不依赖摄像头、串口或 ROS 2。

1. 准备一至三张清楚的单人 JPG 或 PNG 近照，建议先用正面照。合照、未检出人脸、脸太小或多张照片相似度不足时登记会失败。
2. 确认 [检测配置](../../../../configs/intelligence/perception/vision/face_detection.yaml) 使用 `buffalo_s`，且 `~/.insightface/models/buffalo_s/` 下有 `det_500m.onnx` 和 `w600k_mbf.onnx`。不自动下载模型。
3. 将下方照片路径换成真实路径。登记时可多次指定 `--photo`。先关闭挥手验证播报。

```bash
xiaosuansuan person add tian --name "田老师" --salutation "田老师" --photo ~/photos/tian.jpg
xiaosuansuan person list
xiaosuansuan intelligence enable auto_greet --set motion.enabled=false --set speech.random=false
```

观察者进入画面后保持正对镜头。连续识别成功时，第一条固定问候为“田老师，您好！”。若识别失败，默认使用通用欢迎语。再次验证要先离开视野至少 5 秒，并满足全局和个人冷却时间。以下指令可按需单独执行。

```bash
# 增加同一人的第二张照片
xiaosuansuan person add-photo tian ~/photos/tian2.jpg
# 手动修改 profile.yaml 或替换照片后，校验并通知重新加载
xiaosuansuan person reload
# 只问候已识别的登记人员
xiaosuansuan intelligence configure auto_greet --set identity.greet_unknown=false
# 临时关闭称呼，所有人都用通用问候语
xiaosuansuan intelligence configure auto_greet --set identity.enabled=false
```

[识别配置](../../../../configs/intelligence/perception/vision/face_recognition.yaml) 的 `persons_dir` 默认指向 `~/acir_robot_xss/data/persons`。每人一个目录，下例为 `tian/profile.yaml`，照片与档案同级。CLI 会自动生成，称呼也可手动编辑。

```yaml
id: tian
name: 田老师
salutation: 田老师
photos: [01.jpg]
enabled: true
```

- `person add`、`add-photo`、`remove` 自动写入重载通知。视觉节点在处理新画面时检查通知。命令成功仅表示本机文件已更新。手工修改模型路径、识别阈值等节点配置后要重启视觉节点。
- 仅登记获得本人许可的照片。档案、照片副本和特征缓存默认不进 Git，入口照片也请放在仓库外。删除使用 `xiaosuansuan person remove tian`，仅删除登记副本、档案和缓存。ROS 2 目标消息携带人员编号，建议使用无姓名的编号。语音内容和状态可能包含称呼。
- 检测器提取五个关键点，后台对齐并计算归一化特征。目标人脸在原图中至少宽 80 像素，最多每秒识别 8 次。余弦相似度至少 0.50，与第二名至少相差 0.08，连续 3 次命中才使用人员编号。数值为初始配置，应按实测调整。切换目标或丢失目标时清空确认记录。模型、照片或身份不可用时不猜姓名。普通照片也可能被识别，不适合用于门禁。
- [问好配置](../../../../configs/intelligence/behavior/auto_greet.yaml) 的 `identity.wait_seconds` 默认在到访确认后最多再等 1.5 秒，受 `policy.max_wait_seconds` 限制。超时后按 `identity.greet_unknown` 选择通用问好或跳过。无人员库时无需等待。`identity.person_cooldown_seconds` 默认 300 秒，与全局冷却同时生效。
- `speech.known_greetings` 每条必须含一个 `{salutation}`。`--greeting` 仅覆盖通用问候语。关闭行为的 `identity.enabled` 只影响称呼。要关闭视觉识别，在识别配置中设 `enabled: false` 并重启视觉节点。

## 外部文件与覆盖顺序

例如将下列内容保存到 CLI 所在主机的 `~/visit.yaml`。

```yaml
speech:
  random: true
  greetings: ["欢迎各位老师！", "各位老师好，欢迎参观实验室！"]
policy:
  cooldown_seconds: 120
motion:
  enabled: false
```

```bash
xiaosuansuan intelligence enable auto_greet --config ~/visit.yaml --set policy.cooldown_seconds=60
xiaosuansuan intelligence configure auto_greet --set speech.enabled=false
xiaosuansuan intelligence config auto_greet
xiaosuansuan intelligence disable auto_greet
# 以下两条指令用于已启用的其他行为
xiaosuansuan intelligence configure sound_turn --set speed_deg_s=50
xiaosuansuan intelligence configure face_follow --set dead_zone_x=0.03
```

- 启用时按模块默认值、[机器人 YAML](../../../../configs/intelligence/behavior/auto_greet.yaml)、客户端 YAML、重复的 `--set`、问好简写参数依次覆盖。分组按字段合并，列表整体替换。不要在外部文件添加行为名称作为根键。
- `configure` 从当前有效配置开始合并。无效参数整批拒绝，当前问好使用触发时的快照。暂停保留配置，重新启用时读取机器人 YAML。`--reset` 仅恢复配置，保留本次来访记录。未启用时 `config` 返回默认值。所有命令均不写回 YAML。
- `--greeting` 覆盖为单条欢迎语，`--expression` 和 `--gesture` 选择表情和挥手动作，不改变开关。动作允许 `greet`、`wave_right_hand` 和 `wave_left_hand`。至少开启语音、表情、动作中的一项。
- ROS 客户端可用 `configure` 和 `reset` 操作。示例参数为 `{"motion":{"enabled":false},"policy":{"cooldown_seconds":60}}`。面部跟随的关节名称和生命周期开关不可通过运行时参数改写。

## 触发与现场检查

默认要求人脸宽度达到画面宽度的 10%，置信度至少 0.65，中心位于画面水平 25% 至 75% 范围，持续 0.7 秒。连续 5 秒的无人脸画面才结束一次到访，触发间隔至少 30 秒。单目标切换和相机断流不会让已问候的人员再次触发。每次只处理视觉节点选中的一个目标，不推断视线，也不会逐个问候同一批人。

语音状态来自 VAD 和 ASR，用户先开口时跳过本次，播报或服务繁忙最多等待 3 秒。关闭问候语输出仍需语音节点提供安静状态。检测存在延迟，正在进行的讲解、课堂或游戏应由应用显式暂停问好。暂停和禁用会请求取消正在执行的输出，已开始的挥手可能执行到动作结束。

### 问好响应耗时

常驻 ROS 2 语音节点在接受请求前用默认音色静音合成一次，丢弃结果，不打开输出流。失败时记录警告并继续启动。预热只增加节点启动时间，单次 CLI 直接调用不会预热。

```bash
cd ~/.local/state/acir_robot_xss/ros2/nodes
grep -E 'GREET_TIMING|TTS_WARMUP|TTS_TIMING' intelligence.log speech.log | tail -20
```

- `GREET_TIMING` 每次触发只记录一条。依次记录行为收到首个目标、进入问候区域、收到当前连续有效的身份、达到停留门槛、发起输出的时间。身份未确定时为 `na`。换人、目标丢失或身份中断时重置对应时间。
- `TTS_WARMUP` 记录启动预热耗时。`TTS_TIMING` 在要求安静的播报结束后打印，包含首段合成耗时及音频输出回调首次填入 PCM 的时间。设备回调时间不包含后续硬件缓冲和声学传播。
- 各时间点使用同一主机本次启动的单调时钟，单位毫秒。取对应问好的 `first_buffer_ms - identity_ms` 可估算识别到播报的耗时，`first_buffer_ms - area_ms` 可估算进入问候区域到播报的耗时。不要跨主机或跨重启相减。日志不包含照片、姓名或问候文本。

检查 `status` 中的 `state`、`last_skip_reason`、`last_error`、`greeting_count` 和 `cooldown_remaining`。持续 `WAITING_DATA` 时先检查视觉节点和人脸目标话题。修改欢迎语后，应在下一次到访验证新内容。
