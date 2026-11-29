# 小算算机器人能力开发学习资料

本目录面向希望理解并实践机器人交互开发的学习者。内容以当前 `acir_robot_xss` 源码为依据，把 SPA（Sense–Plan–Act）架构映射到 HRI（人机交互）的感知、决策与表达过程。

## 学习路线

| 阶段 | HRI 任务 | 当前能力模块 | 学习资料 | PPT | 示例程序 |
| --- | --- | --- | --- | --- | --- |
| 架构 | SPA 与模块 API | 全部模块 | [整体架构设计](00_整体架构设计.md) | [SPA 与模块学习路线](slides/00_整体架构与学习路线.pptx) | — |
| 感知 | 语音感知 | `Voice` | [语音感知实践](01_语音感知实践.md) | [语音感知实践](slides/01_语音感知实践.pptx) | `examples/voice_perception_demo.py` |
| 感知 | 视觉感知 | `Camera` | [视觉感知实践](02_视觉感知实践.md) | [视觉感知实践](slides/02_视觉感知实践.pptx) | `examples/camera_perception_demo.py` |
| 感知 | 触摸/按键感知 | `Input` | [触摸感知实践](03_触摸感知实践.md) | [触摸感知实践](slides/03_触摸感知实践.pptx) | `examples/input_perception_demo.py` |
| 表达 | 语音输出 | `Voice` | [语音表达实践](04_语音表达实践.md) | [语音表达实践](slides/04_语音表达实践.pptx) | `examples/voice_expression_demo.py` |
| 表达 | 表情与文字输出 | `Screen` | [表情表达实践](05_表情表达实践.md) | [表情表达实践](slides/05_表情表达实践.pptx) | `examples/screen_expression_demo.py` |
| 表达 | 头部与手臂动作 | `Motion`、`Gestures` | [肢体动作表达实践](06_肢体动作表达实践.md) | [肢体动作表达实践](slides/06_肢体动作表达实践.pptx) | `examples/motion_expression_demo.py` |

对应 PPT 位于 `slides/`。PPT 用于课堂讲解，Markdown 用于课前阅读和实验指导，示例代码用于真机实践。

## 实践前准备

在项目根目录激活环境并安装当前源码：

```bash
conda activate acir_robot_xss
python -m pip install -e .
```

选择机器人硬件配置：

```yaml
# configs/robot.yaml
profile: N2601
```

也可以临时指定另一套配置根目录：

```bash
export ACIR_ROBOT_XSS_CONFIG_DIR=/path/to/configs
```

所有示例都应在机器人主程序停止后运行。Camera、Input、Motion、Screen 和 Voice 会独占相应硬件；重复打开时通常返回 `BUSY`，这是资源保护而不是故障。

## 安全规则

1. 运动示例默认不执行动作，必须显式增加 `--execute`。
2. 真机运动前清理机器人周围空间，托稳可能下落的手臂。
3. 先运行 `--list` 或查看能力信息，再选择当前型号实际支持的关节与动作。
4. 修改限位、方向和舵机编号后，先用小角度低速测试。
5. 示例结束时使用 `Ctrl+C`，代码会关闭订阅并释放能力模块。

## 当前实现边界

- 本版课程只使用 ROS 无关的 Python 原生接口。
- 每个示例只创建并调用一个能力模块，便于理解模块内部原理和参数作用。
- `DeviceLock` 会阻止同一资源被多个程序重复打开，因此运行示例前应停止机器人主程序。
- 本版只讲单模块原生 API，不展开跨模块和跨进程架构。
- Camera 当前输出普通 BGR 图像；深度相机在 N 系列配置中暂时只使用 RGB 采集能力。

