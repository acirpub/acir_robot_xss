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
        "speech_node = acir_robot_xss_ros2.nodes.capabilities.speech_node:main",
        "vision_node = acir_robot_xss_ros2.nodes.capabilities.vision_node:main",
        "display_node = acir_robot_xss_ros2.nodes.capabilities.display_node:main",
        "motion_node = acir_robot_xss_ros2.nodes.capabilities.motion_node:main",
        "input_node = acir_robot_xss_ros2.nodes.capabilities.input_node:main",
        "robot_state_node = acir_robot_xss_ros2.nodes.system.robot_state_node:main",
        "intelligence_node = acir_robot_xss_ros2.nodes.intelligence.intelligence_node:main",
    ]},
)
