"""Card P1-01 (camera stills), brain side, without the phone: the media gate for received JPEGs
(brain/vision/jpeg.py; DEC-016), LinkBody.capture_image over the real protocol server on loopback with a scripted
test body playing the phone, and the unsolicited-image rule (DEC-054). Test ids from docs/testing/20 section 4."""

import asyncio
import struct
from pathlib import Path

import pytest

from brain.body import BodyBusy, BodyError, BodyTimeout, BodyUnavailable, Capability
from brain.body.phone import PhoneBody
from brain.body.types import CameraFacing, Image, TrackingState
from brain.limits import (CAPTURE_READY_MS_MAX, JPEG_SEGMENTS_MAX, MAX_IMAGE_BYTES, MAX_IMAGE_DIM_PX, MAX_IMAGE_PIXELS,
                          UNSOLICITED_IMAGES_PER_MIN_MAX)
from brain.transport import protocol as p
from brain.vision.jpeg import MediaError, check_jpeg
from tests.test_link_body import TOKEN, ScriptedBody, run

CARD = (Path(__file__).parent / "corpora" / "images" / "card_64x48.jpg").read_bytes()  # GDI+ output, quality 80
CAMERA = ("event", "echo", "image")
COMMANDS = ("get_status", "capture_image")


def seg(marker: int, body: bytes) -> bytes:
    return bytes([0xFF, marker]) + struct.pack(">H", len(body) + 2) + body


def sof(width: int, height: int, *, marker: int = 0xC0, precision: int = 8, components: int = 3) -> bytes:
    comps = b"".join(bytes([i + 1, 0x11, 0]) for i in range(components))
    return seg(marker, bytes([precision]) + struct.pack(">HH", height, width) + bytes([components]) + comps)


def tiny_jpeg(width: int = 64, height: int = 48, *, frame: bytes | None = None, extra: bytes = b"",
              scan: bytes = b"\x12\x34\xff\x00\x56\xff\xd0\x78", tail: bytes = b"\xff\xd9") -> bytes:
    """A structurally valid JPEG (the gate does not decode the entropy-coded data)."""
    sos = seg(0xDA, bytes([3, 1, 0, 2, 0x11, 3, 0x11, 0, 63, 0]))
    return (b"\xff\xd8" + extra + seg(0xDB, bytes(65)) + (frame if frame is not None else sof(width, height))
            + seg(0xC4, bytes(17) + b"\x00") + sos + scan + tail)


EXIF = seg(0xE1, b"Exif\x00\x00GPS 51.5N 0.1W serial 1234")
COMMENT = seg(0xFE, b"taken by someone")

# ---- the media gate (T-P1-01-015, -020 to -023) -------------------------------------------------------------------


def test_a_real_encoders_jpeg_passes_and_loses_its_metadata():
    c = check_jpeg(CARD, width=64, height=48)
    assert (c.width, c.height, c.kind, c.components) == (64, 48, "baseline", 3)
    assert c.stripped == 1 and b"JFIF" not in c.data and c.data.startswith(b"\xff\xd8") and c.data.endswith(b"\xff\xd9")
    assert check_jpeg(c.data).stripped == 0  # the cleaned file is itself accepted


def test_exif_gps_and_comments_are_removed():  # T-P1-01-015
    c = check_jpeg(tiny_jpeg(extra=EXIF + COMMENT + seg(0xED, b"Photoshop 3.0")))
    assert c.stripped == 3
    assert b"Exif" not in c.data and b"GPS" not in c.data and b"taken by" not in c.data and b"Photoshop" not in c.data


def test_progressive_and_greyscale_are_accepted():
    assert check_jpeg(tiny_jpeg(frame=sof(64, 48, marker=0xC2))).kind == "progressive"
    sos1 = seg(0xDA, bytes([1, 1, 0, 0, 63, 0]))
    grey = (b"\xff\xd8" + seg(0xDB, bytes(65)) + sof(8, 8, components=1) + seg(0xC4, bytes(18)) + sos1
            + b"\x00\xff\xd9")
    assert check_jpeg(grey).components == 1


BROKEN = {
    "empty": b"",
    "png": b"\x89PNG\r\n\x1a\n" + bytes(40),
    "no eoi (truncated)": tiny_jpeg(tail=b""),
    "trailing data": tiny_jpeg() + b"extra",
    "two soi": b"\xff\xd8" + tiny_jpeg(),
    "inner soi": tiny_jpeg(extra=b"\xff\xd8"),
    "no scan": b"\xff\xd8" + seg(0xDB, bytes(65)) + sof(64, 48) + b"\xff\xd9",
    "scan before tables": b"\xff\xd8" + sof(64, 48) + seg(0xDA, bytes([3, 1, 0, 2, 0x11, 3, 0x11, 0, 63, 0]))
                          + b"\x00\xff\xd9",
    "scan before frame": b"\xff\xd8" + seg(0xDB, bytes(65)) + seg(0xC4, bytes(18))
                         + seg(0xDA, bytes([1, 1, 0, 0, 63, 0])) + b"\x00\xff\xd9",
    "two frames": tiny_jpeg(extra=sof(64, 48)),
    "12-bit": tiny_jpeg(frame=sof(64, 48, precision=12)),
    "cmyk": tiny_jpeg(frame=sof(64, 48, components=4)),
    "arithmetic": tiny_jpeg(frame=sof(64, 48, marker=0xC9)),
    "lossless": tiny_jpeg(frame=sof(64, 48, marker=0xC3)),
    "zero height (DNL)": tiny_jpeg(frame=sof(64, 0)),
    "bomb 20000 x 20000": tiny_jpeg(frame=sof(20_000, 20_000)),
    "one edge over the limit": tiny_jpeg(frame=sof(MAX_IMAGE_DIM_PX + 1, 16)),
    "segment longer than the file": b"\xff\xd8" + b"\xff\xdb\xff\xf0" + bytes(10),
    "segment length 1": b"\xff\xd8\xff\xdb\x00\x01" + bytes(10),
    "reserved marker": tiny_jpeg(extra=seg(0x02, b"x")),
    "jpg extension marker": tiny_jpeg(extra=seg(0xF0, b"x")),
    "bad frame header length": tiny_jpeg(frame=seg(0xC0, bytes([8, 0, 48, 0, 64, 3, 1, 0x11]))),
    "scan header mismatch": b"\xff\xd8" + seg(0xDB, bytes(65)) + sof(64, 48) + seg(0xC4, bytes(18))
                            + seg(0xDA, bytes([3, 1, 0])) + b"\x00\xff\xd9",
    "no marker where one is due": b"\xff\xd8\x00\x00",
    "ends in fill bytes": b"\xff\xd8\xff\xff",
    "too many segments": tiny_jpeg(extra=seg(0xDD, b"\x00\x00") * JPEG_SEGMENTS_MAX),
}


@pytest.mark.parametrize("name", BROKEN)
def test_broken_and_hostile_jpegs_are_refused(name):  # T-P1-01-020, -021, -022
    with pytest.raises(MediaError):
        check_jpeg(BROKEN[name])


def test_size_cap_and_declared_dimensions():  # T-P1-01-021, -023
    with pytest.raises(MediaError, match="limit"):
        check_jpeg(tiny_jpeg(scan=b"\x00" * MAX_IMAGE_BYTES))
    with pytest.raises(MediaError, match="declared"):
        check_jpeg(CARD, width=48, height=64)
    assert MAX_IMAGE_PIXELS >= MAX_IMAGE_DIM_PX  # the pixel-count cap is the tighter one only for large squares
    with pytest.raises(MediaError):
        check_jpeg("not bytes")  # type: ignore[arg-type]


def test_every_truncation_of_a_real_jpeg_is_refused_without_crashing():  # a cheap fuzz (DEC-016: fuzzing)
    for n in range(len(CARD) - 1):
        with pytest.raises(MediaError):
            check_jpeg(CARD[:n])


def test_every_single_byte_change_either_passes_cleanly_or_raises_media_error():
    for i in range(0, len(CARD), 3):
        for value in (0x00, 0xFF, 0xD8, 0xD9):
            mutated = CARD[:i] + bytes([value]) + CARD[i + 1:]
            try:
                c = check_jpeg(mutated)
            except MediaError:
                continue
            assert c.width <= MAX_IMAGE_DIM_PX and c.height <= MAX_IMAGE_DIM_PX


# ---- the Image type -------------------------------------------------------------------------------------------------


def test_image_carries_tracking_and_ready_time_and_round_trips():
    img = Image("i-1", "jpeg", 64, 48, CARD, 5, 6, None, "limited", 92)
    assert img.tracking is TrackingState.LIMITED and img.ready_ms == 92
    assert Image.from_json(img.to_json()) == img
    for bad in (-1, CAPTURE_READY_MS_MAX + 1, 1.5, True):
        with pytest.raises(ValueError):
            Image("i-1", "jpeg", 64, 48, CARD, ready_ms=bad)
    with pytest.raises(ValueError):
        Image("i-1", "jpeg", 64, 48, CARD, tracking="great")


# ---- LinkBody.capture_image over loopback (T-P1-01-001, -005, -012, -013) --------------------------------------------


def image_answer(data=CARD, *, width=64, height=48, pose=True, tracking="ok", ready_ms=40, camera="back", check=True):
    async def answer(client, r):
        payload = {"encoding": "jpeg", "width": width, "height": height, "byte_length": len(data)}
        if camera is not None:
            payload["camera"] = camera
        if pose:
            payload["pose"] = {"frame_id": "world-1", "position_m": [0.1, 1.4, -2.0],
                               "orientation_xyzw": [0.0, 0.0, 0.0, 1.0]}
        if tracking is not None:
            payload["tracking"] = tracking
        if ready_ms is not None:
            payload["ready_ms"] = ready_ms
        await client.link.send("image", payload, reply_to=r.msg["id"], data=data, check=check)
    return answer


def refuse(code, message="scripted"):
    async def answer(client, r):
        await client.link.refuse(p.ProtocolError(code, message, reply_to=r.msg["id"]), peer_fault=False)
    return answer


async def with_camera(fn, answer, *, capabilities=CAMERA, commands=COMMANDS, capture_timeout_s=1.0):
    body = PhoneBody(token=TOKEN, port=0, phone_link=False, heartbeat_s=0.1, liveness_s=3.0, status_timeout_s=0.4,
                     capture_timeout_s=capture_timeout_s)
    await body.start()
    try:
        async with ScriptedBody(f"ws://127.0.0.1:{body.port}/", answer, capabilities=capabilities,
                                commands=commands) as client:
            assert await body.wait_connected(5.0)
            return await fn(body, client)
    finally:
        await body.close()


def test_a_capture_returns_a_checked_still_with_pose_and_tracking_from_the_body():  # T-P1-01-001, -005
    async def go(body, client):
        assert Capability.IMAGE in body.capabilities
        img = await body.capture_image(max_edge_px=640)
        img2 = await body.capture_image(max_edge_px=640)
        assert client.commands_seen == ["capture_image", "capture_image"]
        assert (img.encoding, img.width_px, img.height_px, img.media_type) == ("jpeg", 64, 48, "image/jpeg")
        assert img.data == check_jpeg(CARD).data and b"JFIF" not in img.data  # metadata gone on the brain too
        assert img.tracking is TrackingState.OK and img.ready_ms == 40
        assert img.camera_pose is not None and img.camera_pose.frame_id == "world-1"
        assert img.camera_pose.tracking is TrackingState.OK and img.camera_pose.t_body_us == img.t_body_us
        assert img.image_id != img2.image_id

    run(with_camera(go, image_answer()))


def test_a_still_taken_while_tracking_is_lost_has_no_pose():  # doc 20 section 4.7, T-P1-01-031
    async def go(body, client):
        img = await body.capture_image()
        assert img.camera_pose is None and img.tracking is TrackingState.LOST and img.ready_ms is None

    run(with_camera(go, image_answer(pose=False, tracking="lost", ready_ms=None)))


def test_the_capture_command_carries_max_edge_and_bad_values_never_leave():
    seen = []

    async def answer(client, r):
        seen.append(r.msg["payload"]["args"])
        await image_answer()(client, r)

    async def go(body, client):
        await body.capture_image(max_edge_px=64)  # the card is 64 wide: exactly at the limit
        for bad in (63, 4097, 640.0, True, "640"):
            with pytest.raises(ValueError):
                await body.capture_image(max_edge_px=bad)
        assert seen == [{"max_edge": 64}]

    run(with_camera(go, answer))


def test_a_still_larger_than_asked_for_is_refused():  # never upscaled, never larger than max_edge (DEC-054)
    async def go(body, client):
        with pytest.raises(BodyError) as e:
            await body.capture_image(max_edge_px=64)
        assert e.value.code == "bad_image"

    run(with_camera(go, image_answer(data=tiny_jpeg(65, 48), width=65, height=48)))


@pytest.mark.parametrize("data, width, height", [
    (tiny_jpeg(64, 48), 48, 64),  # dims that lie
    (b"\xff\xd8not a jpeg", 64, 48),
    (tiny_jpeg(tail=b""), 64, 48),
    (b"\x89PNG\r\n\x1a\n" + bytes(40), 64, 48),
])
def test_a_still_that_fails_the_media_gate_fails_the_capture_and_is_counted(data, width, height):  # T-P1-01-020 to -023
    async def go(body, client):
        with pytest.raises(BodyError) as e:
            await body.capture_image()
        assert e.value.code == "bad_image" and body.refused_images == 1
        assert body.connected  # a bad still fails its request; the link stays up

    run(with_camera(go, image_answer(data=data, width=width, height=height)))


def test_busy_comes_back_with_the_bodys_reason():  # DEC-054: extra requests get `busy` with a reason
    async def go(body, client):
        with pytest.raises(BodyBusy, match="a capture is already pending"):
            await body.capture_image()

    run(with_camera(go, refuse("busy", "a capture is already pending")))


def test_other_refusals_and_silence_fail_the_capture():
    async def refused(body, client):
        with pytest.raises(BodyError) as e:
            await body.capture_image()
        assert e.value.code == "refused" and "internal" in str(e.value)

    async def silent(body, client):
        with pytest.raises(BodyTimeout):
            await body.capture_image()

    async def nothing(client, r):
        return None

    run(with_camera(refused, refuse("internal")))
    run(with_camera(silent, nothing, capture_timeout_s=0.3))


def test_capture_needs_both_the_capability_and_the_command():
    async def go(body, client):
        assert Capability.IMAGE not in body.capabilities
        with pytest.raises(BodyError):  # NotYetImplemented, naming the card
            await body.capture_image()
        assert client.commands_seen == []

    run(with_camera(go, image_answer(), capabilities=("event", "echo")))
    run(with_camera(go, image_answer(), commands=("get_status",)))


def test_the_link_dropping_mid_capture_is_unavailable():  # T-P1-01-033
    async def hang_up(client, r):
        await client.link.close(1000, "bye")

    async def go(body, client):
        with pytest.raises(BodyUnavailable):
            await body.capture_image()

    run(with_camera(go, hang_up))


def test_unsolicited_images_are_dropped_counted_and_close_the_link_past_the_limit():  # T-P1-01-012
    async def go(body, client):
        payload = {"encoding": "jpeg", "width": 64, "height": 48, "byte_length": len(CARD), "camera": "back"}
        for _ in range(UNSOLICITED_IMAGES_PER_MIN_MAX):
            await client.link.send("image", payload, data=CARD)
        for _ in range(50):
            if body.unsolicited_images == UNSOLICITED_IMAGES_PER_MIN_MAX:
                break
            await asyncio.sleep(0.02)
        assert body.unsolicited_images == UNSOLICITED_IMAGES_PER_MIN_MAX and body.connected
        await client.link.send("image", payload, data=CARD)  # one too many
        for _ in range(100):
            if not body.connected:
                break
            await asyncio.sleep(0.02)
        assert not body.connected

    run(with_camera(go, image_answer()))


def test_a_late_image_after_a_timeout_completes_nothing_and_counts_as_unsolicited():  # T-P1-01-013
    pending = []

    async def late(client, r):
        pending.append(r)

    async def go(body, client):
        with pytest.raises(BodyTimeout):
            await body.capture_image()
        await image_answer()(client, pending[0])  # the answer arrives after the brain gave up
        for _ in range(50):
            if body.unsolicited_images:
                break
            await asyncio.sleep(0.02)
        assert body.unsolicited_images == 1 and body.connected

    run(with_camera(go, late, capture_timeout_s=0.3))


# ---- front and back camera (Jeff, 13 Dec 2026: a switch on the body, front by default) --------------------------------


def test_a_back_still_says_which_camera_took_it():
    async def go(body, client):
        img = await body.capture_image()
        assert img.camera is CameraFacing.BACK and img.camera_pose is not None and img.tracking is TrackingState.OK

    run(with_camera(go, image_answer()))


def test_a_front_still_has_no_pose_and_no_tracking():
    async def go(body, client):
        img = await body.capture_image()
        assert img.camera is CameraFacing.FRONT and img.camera_pose is None and img.tracking is None
        assert img.ready_ms == 40 and img.data == check_jpeg(CARD).data

    run(with_camera(go, image_answer(camera="front", pose=False, tracking=None)))


@pytest.mark.parametrize("camera, pose, tracking", [
    (None, True, "ok"),  # an older body: no camera field
    ("side", False, None),  # unknown camera
    ("FRONT", False, None),  # exact names only
    ("front", True, None),  # a front still with a pose
    ("front", False, "ok"),  # ... or with a tracking state
    ("front", False, "lost"),
])
def test_an_image_with_a_bad_camera_field_never_reaches_the_brain(camera, pose, tracking):
    """Put on the wire unchecked: the brain's schema refuses it (bad_payload) before LinkBody sees it, so the capture
    is never answered with a still."""
    async def go(body, client):
        with pytest.raises(BodyTimeout):  # bad_payload is not fatal: the message is dropped, the request waits
            await body.capture_image()
        assert body.connected
        assert body.refused_images == 0  # it never got as far as the media gate

    run(with_camera(go, image_answer(camera=camera, pose=pose, tracking=tracking, check=False), capture_timeout_s=0.3))


def test_the_image_type_refuses_a_front_still_with_pose_or_tracking():
    img = Image("i-1", "jpeg", 64, 48, CARD, 5, 6, None, None, 7, "front")
    assert img.camera is CameraFacing.FRONT and Image.from_json(img.to_json()) == img
    assert Image.from_json(Image("i-2", "jpeg", 64, 48, CARD, camera="back").to_json()).camera is CameraFacing.BACK
    with pytest.raises(ValueError):
        Image("i-1", "jpeg", 64, 48, CARD, tracking="ok", camera="front")
    with pytest.raises(ValueError):
        Image("i-1", "jpeg", 64, 48, CARD, camera="side")


@pytest.mark.parametrize("payload, ok", [
    ({"camera": "back", "tracking": "ok"}, True),
    ({"camera": "back"}, True),
    ({"camera": "front"}, True),
    ({}, False),
    ({"camera": None}, False),
    ({"camera": "side"}, False),
    ({"camera": "front", "tracking": "ok"}, False),
    ({"camera": "front", "pose": {"frame_id": "w", "position_m": [0, 0, 0], "orientation_xyzw": [0, 0, 0, 1]}}, False),
])
def test_the_schema_on_the_camera_field(payload, ok):
    msg = {"v": 0, "type": "image", "id": 5, "reply_to": 4, "ts_body": 100, "ts_brain": None,
           "payload": {"encoding": "jpeg", "width": 64, "height": 48, "byte_length": 10, **payload}}
    if ok:
        p.validate(msg, sender=p.BODY)
    else:
        with pytest.raises(p.ProtocolError) as e:
            p.validate(msg, sender=p.BODY)
        assert e.value.code == "bad_payload"