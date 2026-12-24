#!/usr/bin/env python3
"""issue 1412 slice B: the stream ROLE's OBS profile on a Linux OBS box (stream-pp).

setup-strih.sh step 3 (stream role) runs it with OBS STOPPED (OBS rewrites its profile on exit). It
writes into ~/.config/obs-studio/basic/profiles/<profile>/:

  * basic.ini -- Advanced output, the stream encoder chosen by the GPU (an NVIDIA dGPU -> NVENC,
    otherwise the VAAPI texture encoder: the stream-pp laptop has an AMD iGPU only), 1920x1080 base +
    output at 30 fps, the stream output rescaled to 3840x2160 lanczos (ADVOUT_RESCALE), NV12 / 709 / partial, 48 kHz stereo. Every other key is kept (an upsert).
  * streamEncoder.json -- the advanced-output stream encoder settings: CBR 19000 kb/s, a keyframe
    every 2 s, H.264 High, no B-frames (the old Windows AMF profile of the box, issue 1412 recon).
  * service.json -- `rtmp_custom` to the local restreamer: the server, and (issue 1436) an explicit
    stream key derived from the box name (`--key stream-pp` -> rtmp://127.0.0.1:1234/live/stream-pp,
    the URL shape stream-snv's monitor plays) when the file carries NO key. A key already there (one
    the operator pasted) is kept as it is: the operator wins. The headphone monitor
    (scripts/strih_stream_monitor.py) plays that key, and verify grades it (`--grade-key`).

Pure helpers + a small CLI; tests/python/test_obs_box_stream_role_1412.py.
"""
import argparse
import configparser
import io
import json
import os
import sys

VAAPI_ENCODER = "ffmpeg_vaapi_tex"
NVENC_ENCODER = "obs_nvenc_h264_tex"
VAAPI_RENDER_NODE = "/dev/dri/renderD128"
STREAM_BITRATE_KBPS = 19000
STREAM_KEYINT_S = 2
# FF_PROFILE_H264_HIGH, the int OBS's ffmpeg_vaapi encoder takes (scripts/imag_record_encoder.py).
H264_HIGH_PROFILE = 100
DEFAULT_RTMP_SERVER = "rtmp://127.0.0.1:1234/live"
# Owner request through restreamer, 13.10.2026: the stream output rescaled to 3840x2160 lanczos like the
# SNV stream OBS (canvas + output stay 1080p30). stream-pp's VAAPI H.264 encoder did 4K30 at 2.37x
# realtime with OBS running beside it (restreamer benchmark); 4K60 would take ~85 % and is not stable.
ADVOUT_RESCALE = {"Rescale": "true", "RescaleRes": "3840x2160", "RescaleFilter": "4", "Track1Bitrate": "320"}

BASIC_INI = {
    "Output": {"Mode": "Advanced"},
    "Video": {
        "BaseCX": "1920", "BaseCY": "1080", "OutputCX": "1920", "OutputCY": "1080",
        "FPSType": "0", "FPSCommon": "30",
        "ColorFormat": "NV12", "ColorSpace": "709", "ColorRange": "Partial",
    },
    "Audio": {"SampleRate": "48000", "ChannelSetup": "Stereo"},
}


def encoder_for(has_nvidia):
    """The stream encoder for the box's GPU: NVENC on an NVIDIA dGPU, else the VAAPI texture encoder."""
    return NVENC_ENCODER if has_nvidia else VAAPI_ENCODER


def stream_encoder_settings(encoder):
    """streamEncoder.json for ENCODER (CBR 19000, keyint 2 s, High, no B-frames)."""
    if encoder == VAAPI_ENCODER:
        return {"vaapi_device": VAAPI_RENDER_NODE, "rate_control": "CBR", "bitrate": STREAM_BITRATE_KBPS,
                "keyint_sec": STREAM_KEYINT_S, "bf": 0, "profile": H264_HIGH_PROFILE}
    if encoder == NVENC_ENCODER:
        return {"rate_control": "CBR", "bitrate": STREAM_BITRATE_KBPS, "keyint_sec": STREAM_KEYINT_S,
                "bf": 0, "profile": "high"}
    raise ValueError("unknown stream encoder %r" % encoder)


def basic_ini_text(existing_text, encoder, profile_name):
    """Upsert the stream keys into a basic.ini text (None = no file yet); every other key is kept.
    Raises ValueError on a file configparser cannot read (never clobber it)."""
    cp = configparser.RawConfigParser(strict=False)
    cp.optionxform = str
    if existing_text:
        try:
            cp.read_string(existing_text)
        except configparser.Error as e:
            raise ValueError("basic.ini unreadable (%s) -- left untouched" % e)
    sections = dict(BASIC_INI)
    sections["General"] = {"Name": profile_name}
    sections["AdvOut"] = dict(ADVOUT_RESCALE, Encoder=encoder)
    for sec, kv in sections.items():
        if not cp.has_section(sec):
            cp.add_section(sec)
        for k, v in kv.items():
            cp.set(sec, k, v)
    buf = io.StringIO()
    cp.write(buf, space_around_delimiters=False)
    return buf.getvalue()


# issue 1419 (owner 13.10.2026: "cely obs setup ... aky mame v strih snv"): the strih role's profile
# keys beyond BASIC_INI, read from strih-snv's hand-made profile (13.10.2026) -- its venue-neutral
# record / output / video / audio keys. The record keys equal scripts/lib/strih-provision.sh
# strih_lx_profile_facts (pinned by tests/python/test_strih_obs_parity_1419.py). Never copied: window
# geometry, the Panels cookie id, the stream service + its key (the strih box does not stream).
# RecEncoder (issue 1387, measured 4.11.2026): the CUDA NVENC HEVC encoder, never the texture one.
# The texture encoder makes the libobs GL context current on a FRESH thread at every StartRecord and
# StopRecord; that first MakeCurrent takes ~55 ms under the graphics mutex, the render thread lags a
# frame and the JPEG XS program output drops one. Same NVENC hardware + settings, no GL context.
STRIH_PROFILE = {
    "Output": {"Reconnect": "true", "RetryDelay": "2", "MaxRetries": "25",
               "FilenameFormatting": "%CCYY-%MM-%DD %hh-%mm-%ss"},
    "AdvOut": {"RecType": "Standard", "RecEncoder": "obs_nvenc_hevc_soft", "RecFilePath": "/srv/_REC",
               "RecFormat2": "mkv", "RecSplitFileType": "Time", "RecSplitFileTime": "15", "RecTracks": "1",
               # issue 1659: at 160 kb/s AAC drops everything above 17 kHz, the test's tones too
               "Track1Bitrate": "320"},
    "Video": {"FPSInt": "30", "FPSNum": "30", "FPSDen": "1", "ScaleType": "bicubic"},
    "Audio": {"MonitoringDeviceId": "default", "MonitoringDeviceName": "Default"},
}
# strih-snv's recordEncoder.json (the NVENC HEVC record encoder's settings), read 13.10.2026.
STRIH_RECORD_ENCODER = {"rate_control": "CBR", "bitrate": 20000, "preset": "p5"}


def _strih_sections(profile_name):
    """BASIC_INI + STRIH_PROFILE merged per section, plus [General] Name."""
    out = {sec: dict(kv) for sec, kv in BASIC_INI.items()}
    for sec, kv in STRIH_PROFILE.items():
        out.setdefault(sec, {}).update(kv)
    out["General"] = {"Name": profile_name}
    return out


def strih_basic_ini_text(existing_text, profile_name):
    """The strih ROLE's profile keys (issue 1361, live strih-pp 13.10.2026: OBS ran the default profile
    `Untitled` with output 1280x720, so the NDI program was 720p): BASIC_INI's Output mode, Video and
    Audio + [General] Name, upserted; no encoder, no rescale, every other key kept (a box's recording
    path, panels, hotkeys). Raises ValueError on an unreadable file (never clobber it)."""
    cp = configparser.RawConfigParser(strict=False)
    cp.optionxform = str
    if existing_text:
        try:
            cp.read_string(existing_text)
        except configparser.Error as e:
            raise ValueError("basic.ini unreadable (%s) -- left untouched" % e)
    for sec, kv in _strih_sections(profile_name).items():
        if not cp.has_section(sec):
            cp.add_section(sec)
        for k, v in kv.items():
            cp.set(sec, k, v)
    buf = io.StringIO()
    cp.write(buf, space_around_delimiters=False)
    return buf.getvalue()


def apply_strih(profile_dir, profile_name):
    """Write the strih role's basic.ini into PROFILE_DIR (created when missing). Returns log lines."""
    os.makedirs(profile_dir, exist_ok=True)
    path = os.path.join(profile_dir, "basic.ini")
    _write(path, strih_basic_ini_text(_read(path), profile_name), 0o644)
    _write(os.path.join(profile_dir, "recordEncoder.json"), json.dumps(STRIH_RECORD_ENCODER, indent=4) + "\n",
           0o644)
    v = BASIC_INI["Video"]
    adv = STRIH_PROFILE["AdvOut"]
    return ["basic.ini: %s, Advanced output, %sx%s base + output @ %s fps %s"
            % (profile_name, v["OutputCX"], v["OutputCY"], v["FPSCommon"], v["ColorFormat"]),
            "record: %s -> %s, %s split every %s min; recordEncoder.json CBR %d kb/s preset %s"
            % (adv["RecEncoder"], adv["RecFilePath"], adv["RecFormat2"], adv["RecSplitFileTime"],
               STRIH_RECORD_ENCODER["bitrate"], STRIH_RECORD_ENCODER["preset"])]


def grade_strih(profile_dir):
    """The strih profile's drift from every key apply_strih writes (General Name aside) and from
    recordEncoder.json, one text per key; empty = no drift. Read-only."""
    path = os.path.join(profile_dir, "basic.ini")
    if not os.path.isfile(path):
        return ["profile %s missing (OBS runs another profile)" % profile_dir]
    cp = configparser.RawConfigParser(strict=False)
    cp.optionxform = str
    try:
        cp.read(path)
    except configparser.Error as e:
        return ["basic.ini unreadable (%s)" % e]
    out = []
    for sec, kv in _strih_sections("").items():
        if sec == "General":
            continue
        for k, want in kv.items():
            got = cp.get(sec, k, fallback=None)
            if got != want:
                out.append("[%s] %s=%s (want %s)" % (sec, k, got, want))
    try:
        with open(os.path.join(profile_dir, "recordEncoder.json")) as fh:
            enc = json.load(fh)
    except (OSError, ValueError) as e:
        return out + ["recordEncoder.json unreadable (%s)" % e]
    for k, want in STRIH_RECORD_ENCODER.items():
        if enc.get(k) != want:
            out.append("recordEncoder.json %s=%s (want %s)" % (k, enc.get(k), want))
    return out


def grade_video(profile_dir):
    """The profile's [Video] drift from BASIC_INI's size + fps keys, one text per key; empty = none."""
    path = os.path.join(profile_dir, "basic.ini")
    if not os.path.isfile(path):
        return ["profile %s missing (OBS runs another profile)" % profile_dir]
    cp = configparser.RawConfigParser(strict=False)
    cp.optionxform = str
    try:
        cp.read(path)
    except configparser.Error as e:
        return ["basic.ini unreadable (%s)" % e]
    vid = cp["Video"] if cp.has_section("Video") else {}
    keys = ("BaseCX", "BaseCY", "OutputCX", "OutputCY", "FPSCommon")
    return ["[Video] %s=%s (want %s)" % (k, vid.get(k), BASIC_INI["Video"][k])
            for k in keys if vid.get(k) != BASIC_INI["Video"][k]]


def service_json(existing, server, key=None):
    """The service.json dict: `rtmp_custom` to SERVER. An existing non-blank key and every other
    setting are kept. KEY (issue 1436, the box name) is written only when the file carries no key or a
    blank one; with KEY None no key is ever added (the old contract)."""
    d = dict(existing) if isinstance(existing, dict) else {}
    settings = dict(d.get("settings") or {}) if isinstance(d.get("settings"), dict) else {}
    if d.get("type") != "rtmp_custom":
        # another service type carries its own server/key meaning: start a clean custom service, but
        # keep a key the owner already pasted.
        settings = {k: v for k, v in settings.items() if k == "key"}
    d["type"] = "rtmp_custom"
    settings["server"] = server
    settings.setdefault("use_auth", False)
    current = settings.get("key")
    if key and not (isinstance(current, str) and current.strip()):
        settings["key"] = key
    d["settings"] = settings
    return d


def grade_key(profile_dir, key):
    """issue 1436: the stream service's drift from the key the headphone monitor plays, one text per
    problem; empty = the service is `rtmp_custom` to DEFAULT_RTMP_SERVER with exactly KEY. Read-only."""
    path = os.path.join(profile_dir, "service.json")
    try:
        svc = json.loads(_read(path) or "")
    except (OSError, ValueError) as e:
        return ["service.json unreadable (%s: %s)" % (path, e)]
    svc = svc if isinstance(svc, dict) else {}
    settings = svc.get("settings")
    settings = settings if isinstance(settings, dict) else {}
    out = []
    if svc.get("type") != "rtmp_custom" or settings.get("server") != DEFAULT_RTMP_SERVER:
        out.append("service.json %s server %r (want rtmp_custom %s)" % (svc.get("type"), settings.get("server"),
                                                                         DEFAULT_RTMP_SERVER))
    if settings.get("key") != key:
        out.append("service.json key %r (want %r)" % (settings.get("key"), key))
    return out


def _write(path, text, mode):
    """Temp file created WITH its final mode (never briefly world-readable), then renamed."""
    tmp = path + ".tmp-1412"
    if os.path.exists(tmp):
        os.unlink(tmp)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _read(path):
    """A file OBS wrote, possibly with the UTF-8 BOM a Windows OBS writes; None when absent."""
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8-sig") as fh:
        return fh.read()


def apply(profile_dir, encoder, server, profile_name, key=None):
    """Write the three files under PROFILE_DIR (created). KEY: the box's stream key (issue 1436),
    written only where service.json carries none. Returns the lines to log."""
    os.makedirs(profile_dir, exist_ok=True)
    ini = os.path.join(profile_dir, "basic.ini")
    svc_path = os.path.join(profile_dir, "service.json")
    # parse every input BEFORE writing anything: a bad file leaves the whole profile untouched.
    ini_text = basic_ini_text(_read(ini), encoder, profile_name)
    svc_text = _read(svc_path)
    existing = None
    if svc_text is not None:
        try:
            existing = json.loads(svc_text)
        except ValueError:
            raise ValueError("service.json unreadable -- the profile is left untouched")
    svc = service_json(existing, server, key)
    _write(ini, ini_text, 0o644)
    _write(os.path.join(profile_dir, "streamEncoder.json"),
           json.dumps(stream_encoder_settings(encoder), indent=4) + "\n", 0o644)
    _write(svc_path, json.dumps(svc, indent=4) + "\n", 0o600)
    return ["basic.ini: Advanced output, %s, 1920x1080 @ 30 fps NV12" % encoder,
            "streamEncoder.json: CBR %d kb/s, keyint %d s, High" % (STREAM_BITRATE_KBPS, STREAM_KEYINT_S),
            "service.json: rtmp_custom %s (stream key %s)" % (server, _key_note(existing, svc, key))]


def _key_note(existing, svc, key):
    """The log text of the service.json key: written, kept (the operator's) or not set."""
    now = svc["settings"].get("key")
    if not now:
        return "not set -- the owner pastes it"
    old_settings = existing.get("settings") if isinstance(existing, dict) else None
    old = old_settings.get("key") if isinstance(old_settings, dict) else None
    if key and now == key and old != key:
        return "%s written (the box name, issue 1436)" % key
    if key and now != key:
        return "kept: %s (the operator's; the headphone monitor plays %s)" % (now, key)
    return "%s kept" % now if key else "kept"


def grade_drift(profile_dir):
    """The written profile's drift from the stream keys this tool owns beyond the encoder name (the
    4K rescale + CBR / bitrate / keyint), one text per key; an empty list = no drift. Read-only."""
    out = []
    cp = configparser.RawConfigParser(strict=False)
    cp.optionxform = str
    try:
        cp.read(os.path.join(profile_dir, "basic.ini"))
    except configparser.Error as e:
        return ["basic.ini unreadable (%s)" % e]
    adv = cp["AdvOut"] if cp.has_section("AdvOut") else {}
    out += ["%s=%s (want %s)" % (k, adv.get(k), v) for k, v in ADVOUT_RESCALE.items() if adv.get(k) != v]
    try:
        with open(os.path.join(profile_dir, "streamEncoder.json")) as fh:
            enc = json.load(fh)
    except (OSError, ValueError) as e:
        return out + ["streamEncoder.json unreadable (%s)" % e]
    for k, v in (("rate_control", "CBR"), ("bitrate", STREAM_BITRATE_KBPS), ("keyint_sec", STREAM_KEYINT_S)):
        if enc.get(k) != v:
            out.append("streamEncoder.json %s=%s (want %s)" % (k, enc.get(k), v))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--grade", metavar="PROFILE_DIR", default=None,
                    help="read-only: print the profile's drift (nothing printed = no drift)")
    ap.add_argument("--grade-video", metavar="PROFILE_DIR", default=None,
                    help="read-only: print the profile's [Video] drift (nothing printed = no drift)")
    ap.add_argument("--grade-strih", metavar="PROFILE_DIR", default=None,
                    help="read-only: the strih profile's drift, every key --strih writes (issue 1419)")
    ap.add_argument("--strih", action="store_true",
                    help="the strih role: write only the Output mode, Video and Audio keys (issue 1361)")
    ap.add_argument("--profile-dir")
    ap.add_argument("--profile-name")
    ap.add_argument("--has-nvidia", choices=("0", "1"))
    ap.add_argument("--server", default=DEFAULT_RTMP_SERVER)
    ap.add_argument("--key", default=None,
                    help="issue 1436: the box's stream key, written when service.json carries none")
    ap.add_argument("--grade-key", metavar="PROFILE_DIR", default=None,
                    help="read-only: print the service.json drift from --key (nothing printed = no drift)")
    a = ap.parse_args(argv)
    if a.grade_key is not None:
        if not a.key:
            ap.error("--grade-key needs --key")
        drift = grade_key(a.grade_key, a.key)
        if drift:
            print(", ".join(drift))
        return
    if a.grade is not None:
        drift = grade_drift(a.grade)
        if drift:
            print(", ".join(drift))
        return
    if a.grade_strih is not None:
        drift = grade_strih(a.grade_strih)
        if drift:
            print(", ".join(drift))
        return
    if a.grade_video is not None:
        drift = grade_video(a.grade_video)
        if drift:
            print(", ".join(drift))
        return
    if a.strih:
        if not (a.profile_dir and a.profile_name):
            ap.error("--strih needs --profile-dir and --profile-name")
        try:
            lines = apply_strih(a.profile_dir, a.profile_name)
        except (ValueError, OSError) as e:
            sys.exit("FAIL issue 1361: %s" % e)
        for ln in lines:
            print("  " + ln)
        return
    if not (a.profile_dir and a.profile_name and a.has_nvidia):
        ap.error("--profile-dir, --profile-name and --has-nvidia are required (or --grade DIR)")
    try:
        lines = apply(a.profile_dir, encoder_for(a.has_nvidia == "1"), a.server, a.profile_name, a.key)
    except (ValueError, OSError) as e:
        sys.exit("FAIL issue 1412: %s" % e)
    for ln in lines:
        print("  " + ln)


if __name__ == "__main__":
    main()
