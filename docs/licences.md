# Model licences and versions

Card P3-01 step 9. Written 13 Dec 2026 from the pins in `brain/vision/facemodel.py` and [`faces.md`](faces.md).

**Licence pages not re-read on the day.** The card asks for each licence page to be re-read on the day it is
recorded. That was not done: this file was written without network access. The licence names come from the
`LICENSE` files fetched with the models on 13 Dec 2026 (pinned below by SHA-256, so they are the exact texts that
came with the models). Jeff: re-read the pages below once, then replace this paragraph with the date.

| Component | Version or file | Licence | Source | Pin (SHA-256) | Licence page re-read |
| --- | --- | --- | --- | --- | --- |
| YuNet face detector | `face_detection_yunet_2023mar.onnx`, 232,589 bytes | MIT | github.com/opencv/opencv_zoo, `models/face_detection_yunet/` | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` | No (see above) |
| YuNet licence text | `LICENSE.yunet`, 1,085 bytes | MIT | same folder, `LICENSE` | `c83b8120c50ccbd4c4f96edf53141bdd566ebb8f8e9227e415326aa1b1aba958` | No |
| SFace face recogniser | `face_recognition_sface_2021dec.onnx`, 38,696,353 bytes | Apache 2.0 | github.com/opencv/opencv_zoo, `models/face_recognition_sface/` | `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79` | No |
| SFace licence text | `LICENSE.sface`, 11,358 bytes | Apache 2.0 | same folder, `LICENSE` | `cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30` | No |
| OpenCV (runs both models) | `opencv-python-headless==5.1.0.95` (pinned in `requirements.lock`) | Apache 2.0 (OpenCV 4.5 and later; to be confirmed on the PyPI page) | pypi.org/project/opencv-python-headless | hashes in `requirements.lock` | No |

Notes:

- The question put to Jeff on 13 Dec said YuNet was Apache; its `LICENSE` file says MIT. Both allow commercial reuse.
- The models run on the laptop only. Templates (the numbers SFace produces) never leave it (`docs/privacy.md`).
- Not yet recorded here, because they are not chosen: the voice (speaker) model for P3-05 and any InsightFace
  benchmark in P3-09 (its research-only licence must be acknowledged in config before it may load).
- The other models the brain already uses (faster-whisper `small.en`, Silero VAD) are pinned in `docs/stt.md` and
  `docs/vad.md`; add them here when this record is next reviewed.
