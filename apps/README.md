# 机器人应用

每个业务应用使用独立目录，例如 `apps/reception/`。角色、业务知识、任务流程和应用专用配置随应用维护。

- 硬件读写和确定性动作使用 `acir_robot_xss.capabilities`。
- 语音、感知和面部跟随等行为使用 `acir_robot_xss.intelligence`。
- 跨场景复用的上下文、推理和规划接口预留在 `acir_robot_xss.agent`。

可运行的对话示例仍在 [examples/dialogue_robot](../examples/dialogue_robot/README.md)。
