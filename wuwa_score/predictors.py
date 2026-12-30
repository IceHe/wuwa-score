"""OCR components owned by the scanner thread."""
from copy import copy
from functools import cached_property

from onnxocr.onnx_paddleocr import ONNXPaddleOcr
from onnxocr.predict_det import TextDetector
from onnxocr.predict_rec import TextRecognizer


class DetailOcr(ONNXPaddleOcr):
    """Regular grids need only the recognizer. Defer full detection to first use."""

    detector_type = TextDetector
    recognizer_type = TextRecognizer

    def _initialize_models(self, params):
        # EchoReader disables angle classification and uses a single worker.
        self.args = params
        self.text_recognizer = self.recognizer_type(params)
        self.use_angle_cls = False
        self.drop_score = params.drop_score
        self.crop_image_res_index = 0

    def detect_panel(self, image, cells):
        # Use the same detector and recognizer as a wide read. Only redirect
        # the detected small text crops through the per-reader exact cache.
        detector = self.text_detector
        view = copy(self)
        view.text_detector = detector

        def recognize(crops):
            if len(crops) > 32 or any(crop.nbytes > 128 * 1024 for crop in crops):
                return self.text_recognizer(crops)
            return cells.text_recognizer(crops)

        view.text_recognizer = recognize
        return view(image, cls=False)

    @cached_property
    def text_detector(self):
        return self.detector_type(self.args)
