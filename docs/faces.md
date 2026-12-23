# Face models

Approved by Jeff on 13 Dec 2026 ("install opencv and face models: yes"). The models and their checks, the
face service (P3-02, below) and the `face-check` development test exist.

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

## The face service (P3-02, built 13 Dec 2026)

A laptop function: a BGR uint8 image (height x width x 3) in; for each face a box, five landmarks, a quality score and,
only when the face is big and clear enough, a unit-length 128-float embedding out. It knows nothing about the body.
Code: `brain/vision/faceservice.py` (interface, checks, quality, `FakeBackend`), `opencvface.py` (YuNet and SFace; image
decoding that reads the size from the header first), `facesheet.py`; tests: `tests/test_face_service.py`.

    svc = load_service("opencv", data_dir / "models" / "face")      # opencvface.load_service; models checked by verify_folder
    analysis = svc.analyse(image)       # FaceAnalysis(faces, extra, invalid); bad faces never raise
    for f in analysis.faces:            # FaceResult: box, landmarks, detect_score, quality, status, reason, embedding
        f.status                        # "ok" (embedding set), "too_small", "low_quality", "error" (embedding None)

- **Backend.** `FaceBackend` has `detect(image)` and `embed(image, face)`. `[faces] backend` in `config.toml` accepts only
  `"opencv"`; anything else stops the brain. The InsightFace backend (research licence only) is deferred until Jeff
  consents to the install.
- **Detection at more than one size.** YuNet misses or wrongly boxes faces over about 500 px, and shrinking loses small
  ones. A picture up to 640 px on its long edge (a phone still) gets one full-size pass, as before. A longer one is also
  searched on copies shrunk to 1,000 and 400 px; the boxes are merged in original pixels (`detect_rows`), and alignment
  and the embedding use the original pixels. `face-check` uses the same function. On a synthetic drawn face in a
  4000x3000 picture, 60 to 2,400 px wide, each gave one box within 15% of the true width (not tried on real photos).
- **Alignment.** SFace's `alignCrop` on the five YuNet landmarks, as `face-check` did; live vectors were shown to match
  the digiKam seed that way (13 Dec). Do not change it without repeating that check.
- **Quality** (`brain/limits.py`, all provisional): box width (`FACE_MIN_WIDTH_PX` 60), blur (`FACE_BLUR_MIN` 35, see below), brightness (`FACE_BRIGHTNESS_MIN` 40, `FACE_BRIGHTNESS_MAX` 220), frontal (from
  the landmarks, `FACE_FRONTAL_MIN` 0.3). The score is the weakest of the four, each scaled so its floor is 0.5. Below a
  floor: status `too_small` or `low_quality` and no embedding. `face-check` keeps its own 40 px (`FACE_MIN_SIZE_PX`).
- **Blur and noise.** The face is area-averaged to 112x112, smoothed 3x3, and the Laplacian variance has the share
  due to estimated pixel noise (estimated on the face's own pixels) subtracted. Synthetic drawn faces, 60 to 900 px, noise standard deviation 0 to 12:
  heavily blurred (Gaussian, width/35) at most 5, sharp at least 68, mildly soft (width/150) at least 59. The floor
  of 35 is provisional: real faces have not been measured. Pure pixel noise counts as no detail.
- **Untrusted numbers.** Detections with a box outside the image, non-finite or far-off landmarks or a score outside 0 to 1
  are dropped and counted (`invalid`); more than `FACES_PER_IMAGE_MAX` (20) faces are cut, most confident first, and
  counted (`extra`). An embedding that is not finite, empty or the wrong length gives status `error`.
- **Timing, 13 Dec, this laptop's CPU, 640x480:** detection plus one face's alignment and embedding, median 10.7 ms,
  worst 12.4 ms (limit `FACE_EMBED_MEDIAN_MAX_MS` 100). A 10-degree turn of the picture keeps cosine 0.9986.
- **Not measured yet:** the blur and brightness floors on real faces, and "19 of 20 faces found". Both need Jeff's photos.
- Writes nothing, no network, no pixel or vector in an error message.

### face-sheet (Jeff runs this; it was not run on any real photo)

    .\.venv\Scripts\python -m brain face-sheet --folder C:\path\to\some\photos

Reads the JPEG and PNG files in the folder in place (never changes them; links, other files and files over
`FACE_IMAGE_FILE_MAX_BYTES` are skipped; at most `FACE_SHEET_MAX_IMAGES` 200). Prints one line per picture (faces, status,
box size, blur, light, frontal, quality) and writes ONE `contact_sheet.jpg` with the boxes drawn on (green: would be
embedded, orange: too small, red: below the quality floor) into a new folder `data/face_sheet_<time>/`. The sheet shows
real faces: look at it, then delete that folder. Nothing is sent anywhere, no model call, no embedding is written.

## Enrolment (P3-03)

Console only, with `talk` and other body commands stopped. The person must already be added and have recorded face
consent (`people add`, `people consent`). Code: `brain/identity/enrol.py`; tests: `tests/test_face_enrol.py`.

    .\.venv\Scripts\python -m brain enrol seed p_... [--seed-name "Name In digiKam"]
    .\.venv\Scripts\python -m brain enrol live p_... --body phone --light "evening lamp" --wait 300 [--stills 6]
    .\.venv\Scripts\python -m brain enrol list [p_...] [--all]

Numbers only: no photograph is written or kept. A refused run saves no template. (Opening the registry still does its
own housekeeping, as any `people` command does: a daily date stamp, due purges, a layout upgrade.) Thresholds are in
`brain/limits.py` ("face enrolment"), all provisional.

- **Seed.** Near-exact copies (cosine 0.9999) count once. The person's reference is the component-wise median of
  their vectors. If the set's median cosine to another person's reference (from the seed or the registry) is 0.363 or
  more, the import is refused. A vector is dropped as possibly the other person when its cosine to another person's
  median is 0.363 or more, or at least 0.30 and within 0.10 of, or above, its cosine to their own; otherwise as an
  outlier when its cosine to their own is under 0.40. A fixed shuffle holds back 20% (at most 60) as the test set,
  never matched against. From the rest, spherical k-means picks 30 (one nearest each cluster centre). Fewer than 15
  usable: nothing is saved. A second import is refused (withdraw and re-record consent to start again). digiKam does
  not tie a vector to its face box, so a wrongly tagged face can only be caught as an outlier or as the other person.
  The model recorded is digiKam's; the date is the import date.
- **Live.** Up to 8 poses (6 by default) are spoken by the body and printed. Each waits 3.5 s, then up to 3 stills;
  one counts only with exactly one face in view and that face "ok". Then: the run is refused if it does not look like
  the templates the person already has (median cosine under 0.363), or if it looks like someone held under another id
  (median cosine 0.363 or more to their reference); a still at 0.363 or more to another person is dropped; so is one
  under 0.363 to the run's median. Fewer than 3 left: nothing
  is saved. Live templates are all for matching.
- **Someone else's face.** The check against other people includes those who have paused recognition, so a paused
  person's face cannot be stored under another id. The refusal never says whose face it resembles
  ([`privacy.md`](privacy.md)). People staged for deletion are not checked against.
- **List.** Per source and model: count, date range, quality range; "DUE FOR REFRESH" after 365 days. `--all` gives
  one line per template. No numbers of a face are printed.
