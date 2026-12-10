# PhoneCam tests

Run from the repository root:

```sh
python3 -m unittest discover -s tests -v
```

The default suite uses temporary configuration and runtime directories. It needs no phone
or internet connection. API and streaming tests use local sockets and synthetic video.
GStreamer tests skip when PyGObject, `x264enc`, or `avdec_h264` is missing. See
[CONTRIBUTING.md](../CONTRIBUTING.md) for the Linux dependencies used in CI.

| Tests | Coverage |
| --- | --- |
| `test_stream_parse.py`, `test_phoneinfo.py` | scrcpy packet framing and Android battery and thermal output parsing |
| `test_adaptive.py`, `test_metrics.py`, `test_health.py` | Quality changes, stream metrics, and health reporting |
| `test_config.py`, `test_failover.py`, `test_pump.py` | Settings validation, transport selection, and live, held, and paused frames |
| `test_control.py` | v1 and v2 control API behavior and request validation |
| `test_gst_pipeline.py`, `test_e2e_fake.py` | Synthetic video through the decoder and output across connection drops, failover, and settings changes |
| `test_app_proto.py`, `test_pairing.py`, `test_discovery.py`, `test_app_session.py`, `test_cli_app.py` | PhoneCam app protocol, pairing store and flow, UDP discovery, sessions and CLI against `FakeAppPhone` (needs the `openssl` CLI; certificates are created at run time) |
| `test_windows_guards.py` | Windows imports and media paths using stubs |

## Linux loopback integration test

With `v4l2loopback` configured and `/dev/video11` free, run:

```sh
PHONECAM_IT=1 python3 -m unittest discover -s tests -p test_integration_v4l2.py -v
```

The test uses `gst-launch-1.0` to read the loopback output across a simulated link drop.
Set `PHONECAM_IT_DEVICE` to use a different test loopback device. The test reserves
`/dev/video10` for the live virtual camera.

For real-phone checks, see [docs/MANUAL_TEST.md](../docs/MANUAL_TEST.md).
