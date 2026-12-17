# 小算算机器人 Windows 硬件检测工具

本工具用于生产、装配和现场维护阶段快速确认基础硬件是否正常，不依赖 ROS 2、ASR、TTS、人脸识别或大模型。

## 已实现功能

- 摄像机：选择设备编号，按配置请求分辨率、帧率和 MJPG/YUYV 格式，实时显示画面与平均帧率。
- 麦克风：枚举 Windows 音频输入设备，录制现场人员说话并显示 RMS、峰值。
- 扬声器：通过选定输出设备播放刚才录制的原始音频。
- 显示屏：枚举显示器，打开 Windows 显示设置，在选定屏幕显示全屏色条和边界测试图。
- 舵机：选择 COM 串口，检测配置中的四个舵机；按测试人员操作从当前位置正向或负向小幅移动，并可返回测试前位置或释放锁力。
- Input 大按钮：接收通用 USB 键盘/HID 映射的按键按下和松开事件，不绑定厂商型号。
- 报告：每项由测试人员人工标记通过、失败、跳过，输出 JSON 和 HTML 报告。

## 安全说明

1. 舵机测试不会自动回零，也不会自动执行组合动作。
2. 测试前必须确认机器人周围无障碍物，并托稳可能下落的手臂。
3. 默认测试幅度为 5°；除非现场空间确认安全，不要提高到 30°。
4. 一次只操作一个关节。通信成功不代表机械动作一定正确，必须人工观察并确认。
5. 如果串口、舵机 ID 或当前位置异常，应停止测试，不要反复发送指令。

## 开发运行

在仓库根目录执行：

```powershell
python -m pip install -r tools/windows_hardware_test/requirements-windows.txt
python -m pip install -e . --no-deps
python -m tools.windows_hardware_test
```

## 生成可直接运行的 EXE

在 PowerShell 中执行：

```powershell
cd tools/windows_hardware_test
.\build_exe.ps1
```

生成目录：

```text
tools/windows_hardware_test/dist/XiaosuansuanHardwareTest/
```

将整个目录复制到测试电脑，双击 `XiaosuansuanHardwareTest.exe`。目标电脑不需要安装 Python 或 Conda，程序界面仍为中文。

不建议只复制 EXE；`onedir` 目录内包含 Qt、OpenCV、PortAudio、Python 运行库和其他 DLL。

## Windows 系统驱动

EXE 包含应用运行库，但不能替代硬件驱动。测试电脑仍需由 Windows 正确识别：

- USB 摄像机；
- USB 麦克风/声卡；
- USB 扬声器；
- CH340/CH341 等 USB 串口；
- 作为键盘/HID 使用的 USB 大按钮。

## 异常排查与日志

- 摄像机在后台线程中打开。编号不存在或驱动无响应时，8 秒后界面会放弃等待，程序仍可关闭或改选其他编号。
- 音频列表中的“Windows 系统默认输入/输出设备”会真正跟随系统默认设备；如果设备不支持配置采样率，程序会自动改用设备默认采样率。
- 麦克风阵列录制的多通道音频在回放时会混合为单声道，避免普通扬声器不接受 3/4/6 通道而播放失败。
- 舵机、音频等后台任务失败只会写入页面和日志，不应导致整个程序退出。
- 运行日志保存在 EXE 同级的 `logs/hardware_test.log`；若发生 Python 或底层库崩溃，检查 `logs/native_crash.log`。

## 配置

`configs/M2601.yaml` 和 `configs/N2601.yaml` 位于 EXE 同级目录，可直接修改摄像机编号、舵机 ID、方向和软件限位，无需重新打包。

