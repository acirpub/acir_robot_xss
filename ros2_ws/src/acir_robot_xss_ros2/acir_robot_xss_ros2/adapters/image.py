"""Image contract conversions shared by ROS vision and perception nodes."""


def vision_frame_to_ros_image(frame, image_type, stamp, frame_id):
    message = image_type()
    message.header.stamp = stamp
    message.header.frame_id = frame_id
    message.height, message.width = frame.image.shape[:2]
    message.encoding = frame.encoding
    message.is_bigendian = False
    message.step = int(frame.image.strides[0])
    message.data = frame.image.tobytes()
    return message
