# Face models

Approved by Jeff on 13 Dec 2026 ("install opencv and face models: yes"). Only the models and their checks exist so
far; no face card code (P3-xx) is written.

- **OpenCV**: `opencv-python-headless==5.1.0.95` (no GUI), installed from the laptop's package feed and listed in
  `pyproject.toml` as the `vision` extra and in `requirements.lock`. numpy stayed at 2.5.4.
- **Models**, from the OpenCV Zoo (github.com/opencv/opencv_zoo): YuNet `face_detection_yunet_2023mar.onnx` (MIT) for
  detection, SFace `face_recognition_sface_2021dec.onnx` (Apache 2.0) for recognition. SFace gives 128 floats per
  face, the same length as the digiKam vectors in `data/faces/digikam_seed/`.

## Fetch it once

    .\.venv\Scripts\python tools\fetch_face_models.py           # download, verify, install into data/models/face/
    .\.venv\Scripts\python tools\fetch_face_models.py --list    # installed and matching the pins?
    .\.venv\Scripts\python tools\fetch_face_models.py --force   # replace an installed set

The brain never downloads. The tool (a development tool, like `fetch_vad_model.py`, so `[egress]` does not apply)
fetches each file over HTTPS into a new empty folder, refuses any file whose size or SHA-256 differs from the pins in
`brain/vision/facemodel.py`, then moves the folder into place and writes `lock.json`. A folder with a changed, missing
or extra file, a link, or a lock that disagrees with the pins is refused (`verify_folder`). Tests: `tests/test_face_model.py`.

| File | Bytes | SHA-256 |
| --- | --- | --- |
| `face_detection_yunet_2023mar.onnx` | 232,589 | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` |
| `face_recognition_sface_2021dec.onnx` | 38,696,353 | `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79` |
| `LICENSE.yunet` (MIT) | 1,085 | `c83b8120c50ccbd4c4f96edf53141bdd566ebb8f8e9227e415326aa1b1aba958` |
| `LICENSE.sface` (Apache 2.0) | 11,358 | `cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30` |

Smoke check (13 Dec, OpenCV 5.1.0): `cv2.FaceDetectorYN.create` and `cv2.FaceRecognizerSF.create` load both files, and
`feature()` on a blank 112x112 image returns shape (1, 128) float32.
