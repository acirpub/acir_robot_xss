"""Dependency-light face detection using OpenCV's bundled Haar cascade."""


class OpenCVHaarDetector:
    def __init__(self, *, cascade_file=None, scale_factor=1.1, min_neighbors=5,
                 min_face_size=48):
        import cv2

        cascade_file = cascade_file or (
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        )
        self._cv2 = cv2
        self._classifier = cv2.CascadeClassifier(str(cascade_file))
        if self._classifier.empty():
            raise OSError(f"Cannot load face cascade: {cascade_file}")
        self.scale_factor = float(scale_factor)
        self.min_neighbors = int(min_neighbors)
        self.min_face_size = int(min_face_size)

    def detect(self, image):
        gray = self._cv2.cvtColor(image, self._cv2.COLOR_BGR2GRAY)
        gray = self._cv2.equalizeHist(gray)
        boxes = self._classifier.detectMultiScale(
            gray,
            scaleFactor=self.scale_factor,
            minNeighbors=self.min_neighbors,
            minSize=(self.min_face_size, self.min_face_size),
        )
        return tuple((float(x), float(y), float(w), float(h), 1.0)
                     for x, y, w, h in boxes)

