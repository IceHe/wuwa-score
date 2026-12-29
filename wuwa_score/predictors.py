"""OCR components owned by the scanner thread."""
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

    @cached_property
    def text_detector(self):
        return self.detector_type(self.args)
