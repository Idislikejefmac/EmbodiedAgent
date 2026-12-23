"""A command that listens on the brain's port while another process holds it ends with one plain line and exit code 2
(EXIT_REFUSED), never in the crash barrier ("unexpected OSError reached main()") or a crash report. Every command
that binds the port is covered: serve, and mic-check, tts-check, body-check and chat with a link body. Loopback only."""

import argparse
import asyncio
import logging
import socket

import pytest

import brain.__main__ as cli
from brain.body.link import LinkBody
from brain.transport.server import BrainServer, PortInUse
from tests.test_mic_check import _AlwaysSpeech, _mic_engine, _sim_config

TOKEN = bytes(range(32))


@pytest.fixture
def held_port():
    """A loopback port held by another listener (as another brain would hold it)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    try:
        yield s.getsockname()[1]
    finally:
        s.close()


def test_the_server_says_the_port_is_in_use_with_a_plain_message(held_port):
    async def go():
        await BrainServer("127.0.0.1", held_port, token=TOKEN).start()

    with pytest.raises(PortInUse) as e:
        asyncio.run(go())
    assert e.value.port == held_port and isinstance(e.value, OSError)
    assert f"127.0.0.1:{held_port} is already in use" in str(e.value) and "\n" not in str(e.value)


@pytest.mark.parametrize("command", ["mic-check", "tts-check", "body-check", "chat", "capture-check", "talk"])
def test_each_command_with_a_link_body_ends_with_one_line_and_exit_code_2(command, held_port, tmp_path, monkeypatch,
                                                                         capsys):
    import brain.body
    import brain.voice.stt
    import brain.voice.vad

    cfg = _sim_config(tmp_path)
    monkeypatch.setattr(brain.voice.vad, "SileroVad", _AlwaysSpeech)  # talk: no model files needed here
    monkeypatch.setattr(brain.voice.stt, "LocalWhisperEngine", _mic_engine())
    monkeypatch.setattr(brain.body, "create_body", lambda *a, **k: LinkBody(token=TOKEN, port=held_port))
    monkeypatch.setattr(cli, "load_token", lambda *a, **k: (TOKEN, ""))
    crashed = []
    monkeypatch.setattr(cli, "_crashed", lambda e: crashed.append(e) or cli.EXIT_CRASH)
    args = argparse.Namespace(body="phone", seconds=1.0, wait=0.0, transcribe=False, segment=None, echo=False,
                              reply=False, tries=0, listen=False, as_app=False, quiet=True, live=False, rate=1.0,
                              max_edge=640, stand_in=True)
    run = {"mic-check": cli.mic_check, "tts-check": cli.tts_check, "body-check": cli.body_check,
           "chat": cli.chat, "capture-check": cli.capture_check, "talk": cli.talk}[command]
    cli._run["command"] = command
    root = logging.getLogger()
    before = (list(root.handlers), [h.level for h in root.handlers], root.level, logging.raiseExceptions)
    try:
        code = cli._barrier(lambda: run(args, cfg))
    finally:  # chat and talk set up logging for a whole process: put back what later tests rely on
        for h in list(root.handlers):
            if h not in before[0]:
                root.removeHandler(h)
                h.close()
        for h, level in zip(before[0], before[1], strict=True):
            h.setLevel(level)
        root.setLevel(before[2])
        logging.raiseExceptions = before[3]
    err = capsys.readouterr().err
    assert code == cli.EXIT_REFUSED and not crashed
    lines = [line for line in err.splitlines() if line.strip()]
    assert len(lines) == 1 and lines[0].startswith(f"{command}: could not listen on 127.0.0.1:{held_port}")


def test_serve_stops_at_once_with_exit_code_2_and_no_retries(held_port, caplog):
    args = argparse.Namespace(host="127.0.0.1", port=held_port, phone_link=False)
    with caplog.at_level(logging.INFO):
        code = asyncio.run(asyncio.wait_for(cli._serve(args, TOKEN, logging.getLogger("test.serve")), 30))
    assert code == cli.EXIT_REFUSED
    assert any("is already in use" in r.getMessage() for r in caplog.records)
    assert not any("restart" in r.getMessage().lower() for r in caplog.records if r.name.startswith("brain.obs"))


def test_any_other_os_error_still_reaches_the_crash_barrier(monkeypatch):
    crashed = []
    monkeypatch.setattr(cli, "_crashed", lambda e: crashed.append(e) or cli.EXIT_CRASH)

    def boom():
        raise OSError(5, "disk on fire")

    assert cli._barrier(boom) == cli.EXIT_CRASH and isinstance(crashed[0], OSError)
