"""Conversions between native face perception and lightweight ROS messages."""

import time

try:
    from acir_robot_xss.intelligence.perception.vision import (
        FaceDetection,
        FaceObservation,
    )
except ImportError:
    from intelligence.perception.vision import FaceDetection, FaceObservation


def _stamp_from_float(stamp, value):
    seconds = max(0.0, float(value))
    stamp.sec = int(seconds)
    stamp.nanosec = int((seconds - stamp.sec) * 1_000_000_000)


def face_observation_to_ros(observation, message_type, frame_id):
    """Encode only the selected target; raw images remain in the vision process."""
    message = message_type()
    _stamp_from_float(message.header.stamp, observation.timestamp)
    message.header.frame_id = str(frame_id)
    message.frame_sequence = int(observation.frame_sequence)
    target = observation.target
    message.detected = target is not None
    message.track_id = int(target.track_id) if target is not None else -1
    if target is None:
        return message

    x, y, width, height = target.bbox
    center_x, center_y = target.center_normalized
    message.bbox_x = float(x)
    message.bbox_y = float(y)
    message.bbox_width = float(width)
    message.bbox_height = float(height)
    message.center_x = float(center_x)
    message.center_y = float(center_y)
    message.confidence = float(target.confidence)
    message.image_width = int(target.image_width)
    message.image_height = int(target.image_height)
    message.person_id = target.person_id
    message.identity_pending = target.identity_pending
    return message


def ros_to_face_observation(message, *, monotonic_time=None):
    """Decode a target message into the native contract consumed by FaceFollow."""
    timestamp = (
        float(message.header.stamp.sec)
        + float(message.header.stamp.nanosec) / 1_000_000_000.0
    )
    observed_at = time.monotonic() if monotonic_time is None else float(monotonic_time)
    target = None
    if message.detected:
        target = FaceDetection(
            int(message.track_id),
            (
                float(message.bbox_x),
                float(message.bbox_y),
                float(message.bbox_width),
                float(message.bbox_height),
            ),
            float(message.confidence),
            timestamp,
            int(message.frame_sequence),
            int(message.image_width),
            int(message.image_height),
            True,
            person_id=str(message.person_id),
            identity_pending=bool(message.identity_pending),
        )
    faces = (target,) if target is not None else ()
    return FaceObservation(
        faces,
        target,
        timestamp,
        observed_at,
        int(message.frame_sequence),
    )
