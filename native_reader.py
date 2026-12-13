"""Desktop OCR adapter. The reader receives raw pixels only, never document paths."""

import subprocess
from pathlib import Path


class Reader:
    def __init__(self, path: Path, lang: str):
        self.directory = path.parent
        self.executable = path
        self.lang = lang
        self.mode = 6
        self.image = None

    def SetPageSegMode(self, mode):
        self.mode = mode

    def SetImage(self, image):
        self.image = image

    def GetUTF8Text(self):
        image = self.image
        if image is None or image.mode != "L":
            raise ValueError("Expected 8-bit grayscale")
        result = subprocess.run(
            [
                str(self.executable),
                str(image.width),
                str(image.height),
                str(self.mode),
                self.lang,
            ],
            input=image.tobytes(),
            cwd=self.directory,
            capture_output=True,
            check=False,
            timeout=18,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode != 0:
            raise RuntimeError("문자 인식 모듈이 종료되었습니다.")
        return result.stdout.decode("utf-8")

    def Clear(self):
        self.image = None

    def End(self):
        self.Clear()

    def ClearAdaptiveClassifier(self):
        # Each read is already isolated in a fresh process.
        pass
