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

## face-check (a development test, not the product)

Jeff, 13 Dec 2026: "face test: yes". Built before the face cards P3-01 to P3-04 to answer one question: do the SFace
vectors digiKam stored for Jeff and Syd (`data/faces/digikam_seed/`) match the vectors OpenCV computes from the phone's
stills? digiKam may crop and align faces differently. Code: `brain/vision/facecheck.py`; tests:
`tests/test_face_check.py`.

    .\.venv\Scripts\python -m brain face-check --seed-check                                   # no camera: the seeds alone
    .\.venv\Scripts\python -m brain face-check --body phone --seconds 120 --rate 0.5 --wait 300  # the Camera screen open

Per still it asks the body for a still (through the Body interface, as `capture-check`), finds faces with YuNet,
embeds each with SFace (`alignCrop`, then `feature`) and compares it by cosine with each seeded person: `max` (the
largest cosine to one of the person's vectors; this rule names the face), `mean` (to the person's normalised mean
vector) and `top5` (the mean of the five largest). One line a still, for example
`12.0 s: 1 face: Jeff MacDermot 0.62 (max 0.62 mean 0.48 top5 0.58; next Syd Matchett 0.21) 142x180`; a best `max`
under `--threshold` (default `FACE_MATCH_COSINE_MIN`, OpenCV's published 0.363) prints `unknown`. The summary gives
stills, stills with a face, per-person counts, and for each rule the best and runner-up distributions (median, p10,
p90) and the margin between them, which is the evidence, plus detection and embedding times. `--seed-check` prints
each person's cosine to their own mean and pairwise, the cross-person cosines, and a leave-one-out count.

Limits (`brain/limits.py`): `FACE_MATCH_COSINE_MIN`, `FACE_DETECT_SCORE_MIN` (0.6), `FACE_MIN_SIZE_PX` (40; smaller
faces are counted, not matched), `FACE_CHECK_MAX_FACES` (5 a still), and the seed caps `FACE_SEED_*`.

Privacy: stills are decoded in memory and dropped; no picture, crop or live vector is written, logged or sent, and no
model is called (no cost). It emits no events of its own. The seed folder is read only. Only the people in the seed
manifest are ever named. It needs OpenCV (the `vision` extra) and verified models (`verify_folder` before loading;
the models are loaded from the checked bytes), and refuses with one line otherwise.

Seed check, 13 Dec 2026 (396 vectors for Jeff, 441 for Syd): cosine to own mean, median 0.75 (Jeff) and 0.77 (Syd),
p10 about 0.48; pairwise within a person, median 0.52 and 0.55 (p10 0.24 and 0.20); Jeff against Syd, median 0.004,
p90 0.09, max 0.381; leave one out at 0.363: 822 of 837 right, 2 wrong, 13 unknown. One caution seen while building:
a random-noise image given a made-up face box scored `max` 0.34 against Jeff's 396 vectors, so the `max` rule over
hundreds of vectors sits higher by chance than a single comparison; read it beside `mean` and the margin.
