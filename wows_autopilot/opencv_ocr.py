"""CPU inference for the packaged RapidOCR 1.2.3 models, without ORT imports."""
from pathlib import Path


class OpenCVSession:
    def __init__(self, config):
        import cv2
        model = Path(config['model_path'])
        # A byte buffer also works with non-ASCII Windows game paths.
        import numpy as np
        self.net = cv2.dnn.readNetFromONNX(np.frombuffer(model.read_bytes(),dtype=np.uint8))
        self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
        self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
        self.characters = model.with_suffix('.characters')

    def __call__(self, batch):
        self.net.setInput(batch)
        return [self.net.forward()]

    def have_key(self, key='character'):
        return key=='character' and self.characters.is_file()

    def get_character_list(self, key='character'):
        if not self.have_key(key):
            raise KeyError(key)
        return self.characters.read_bytes().decode('utf8').splitlines()
