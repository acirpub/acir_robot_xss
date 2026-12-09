"""Motion contract conversions shared by ROS motion and state nodes."""

import math


def joint_statuses_to_ros_state(statuses, message_type, stamp):
    message = message_type()
    message.header.stamp = stamp
    for status in statuses:
        message.name.append(status.name)
        message.position.append(status.position if status.position_valid else math.nan)
        message.velocity.append(math.nan)
        message.effort.append(math.nan)
    return message
