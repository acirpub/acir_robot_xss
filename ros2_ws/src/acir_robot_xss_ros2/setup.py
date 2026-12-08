from setuptools import find_packages, setup

package_name = "acir_robot_xss_ros2"
setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(exclude=("test",)),
    data_files=[
        ("share/ament_index/resource_index/packages", [f"resource/{package_name}"]),
        (f"share/{package_name}", ["package.xml"]),
        (f"share/{package_name}/launch", ["launch/robot.launch.py"]),
    ],
    install_requires=["setuptools", "PyYAML"],
    zip_safe=True,
    maintainer="ACIR",
    maintainer_email="acir@example.com",
    description="ROS 2 adapters for ACIR XSS native capabilities",
    license="Apache-2.0",
    entry_points={"console_scripts": [
        "speech_node = acir_robot_xss_ros2.speech_node:main",
        "camera_node = acir_robot_xss_ros2.camera_node:main",
        "screen_node = acir_robot_xss_ros2.screen_node:main",
        "motion_node = acir_robot_xss_ros2.motion_node:main",
        "input_node = acir_robot_xss_ros2.input_node:main",
        "robot_state_node = acir_robot_xss_ros2.robot_state_node:main",
    ]},
)
