"""Small IoU tracker designed to stabilize head-follow targets."""

from dataclasses import dataclass

from ..types import FaceDetection


def _iou(first, second):
    ax, ay, aw, ah = first
    bx, by, bw, bh = second
    left, top = max(ax, bx), max(ay, by)
    right, bottom = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    intersection = max(0.0, right - left) * max(0.0, bottom - top)
    union = aw * ah + bw * bh - intersection
    return intersection / union if union > 0 else 0.0


@dataclass
class _Track:
    track_id: int
    bbox: tuple[float, float, float, float]
    confidence: float
    hits: int = 1
    missed: int = 0
    landmarks: tuple = ()


class FaceTracker:
    def __init__(self, *, iou_threshold=.2, confirm_hits=2, max_missed_frames=8,
                 smoothing_alpha=.35, target_policy="sticky"):
        if not 0 <= iou_threshold <= 1 or confirm_hits < 1 or max_missed_frames < 0:
            raise ValueError("Invalid face tracker thresholds")
        if not 0 < smoothing_alpha <= 1:
            raise ValueError("smoothing_alpha must be in (0, 1]")
        if target_policy not in {"largest", "nearest_center", "sticky"}:
            raise ValueError(f"Unsupported face target policy: {target_policy}")
        self.iou_threshold = float(iou_threshold)
        self.confirm_hits = int(confirm_hits)
        self.max_missed_frames = int(max_missed_frames)
        self.alpha = float(smoothing_alpha)
        self.target_policy = target_policy
        self._tracks = {}
        self._next_id = 1
        self._target_id = None

    def reset(self):
        self._tracks.clear()
        self._target_id = None

    def update(self, detections, *, timestamp, frame_sequence, image_width,
               image_height):
        detections = tuple(detections)
        unmatched_tracks = set(self._tracks)
        unmatched_detections = set(range(len(detections)))
        candidates = []
        for track_id, track in self._tracks.items():
            for index, detection in enumerate(detections):
                candidates.append((_iou(track.bbox, detection[:4]), track_id, index))
        for score, track_id, index in sorted(candidates, reverse=True):
            if score < self.iou_threshold:
                break
            if track_id not in unmatched_tracks or index not in unmatched_detections:
                continue
            track = self._tracks[track_id]
            raw = detections[index]
            track.bbox = tuple(
                self.alpha * float(new) + (1 - self.alpha) * old
                for old, new in zip(track.bbox, raw[:4])
            )
            track.confidence = float(raw[4])
            track.landmarks = raw[5] if len(raw) > 5 else ()
            track.hits += 1
            track.missed = 0
            unmatched_tracks.remove(track_id)
            unmatched_detections.remove(index)

        for track_id in unmatched_tracks:
            self._tracks[track_id].missed += 1
        for index in unmatched_detections:
            raw = detections[index]
            track_id = self._next_id
            self._next_id += 1
            self._tracks[track_id] = _Track(
                track_id, tuple(float(value) for value in raw[:4]), float(raw[4]),
                landmarks=raw[5] if len(raw) > 5 else (),
            )
        for track_id in tuple(self._tracks):
            if self._tracks[track_id].missed > self.max_missed_frames:
                del self._tracks[track_id]
                if track_id == self._target_id:
                    self._target_id = None

        visible = tuple(
            FaceDetection(
                track.track_id, track.bbox, track.confidence, timestamp,
                frame_sequence, image_width, image_height,
                track.hits >= self.confirm_hits, landmarks=track.landmarks,
            )
            for track in self._tracks.values() if track.missed == 0
        )
        confirmed = tuple(face for face in visible if face.confirmed)
        if self._target_id not in self._tracks:
            self._target_id = None
        if self.target_policy == "nearest_center":
            selected = min(
                confirmed,
                key=lambda face: (
                    (face.center_normalized[0] - .5) ** 2
                    + (face.center_normalized[1] - .5) ** 2
                ),
                default=None,
            )
            self._target_id = selected.track_id if selected else None
        elif self.target_policy == "largest":
            selected = max(
                confirmed, key=lambda face: face.area_normalized,
                default=None,
            )
            self._target_id = selected.track_id if selected else None
        elif self._target_id is None:
            selected = max(
                confirmed, key=lambda face: face.area_normalized,
                default=None,
            )
            self._target_id = selected.track_id if selected else None
        target = next((face for face in confirmed
                       if face.track_id == self._target_id), None)
        return visible, target

