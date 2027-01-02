//! Issue 1361 — the strih provisioning takes its box/venue FACTS from ONE per-box fact file
//! (`scripts/strih-boxes/<box>.env`), loaded + validated by ONE loader
//! (`scripts/lib/strih-box-facts.sh`), selected by `setup-strih.sh --box <name>` /
//! `verify-strih.sh --box <name>` (default `strih-snv`).
//!
//! What this pins:
//!   * the loader: parses the file WITHOUT executing it, refuses unknown / missing / duplicate keys,
//!     unsafe values, malformed facts, and every `TODO_OWNER` value (naming each one);
//!   * the orchestrators: `--box strih-pp` (the template) refuses; an unknown box refuses;
//!   * byte identity: every fact-dependent file/value `setup-strih.sh --box strih-snv` generates equals
//!     the PRE-change output (`tests/fixtures/strih_box_1361/strih-snv.golden`, captured from the
//!     strih-snv-literal scripts);
//!   * the fleet list's strih-snv row agrees with the fact file;
//!   * no strih-snv identity literal remains on a code line of the touched scripts.
//!
//! Std-only + shells out to bash (no root, no network, nothing written outside a temp dir).

use std::path::{Path, PathBuf};
use std::process::Command;
#[path = "support/snv_facts.rs"]
mod snv_facts;
use snv_facts::{box_fact, snv, strih_snv};

#[path = "support/rig_layout.rs"]
mod rig_layout;

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn facts_lib() -> PathBuf {
    root().join("scripts/lib/strih-box-facts.sh")
}

/// Env vars that could leak box facts in from the CI/dev shell; always removed so the fact file is
/// the only source.
const LEAKY_ENV: &[&str] = &[
    "STRIH_LX_IP",
    "STRIH_LX_HOST",
    "STRIH_LX_DANTESYNC_ROLE",
    "STRIH_LX_NTP_SERVER",
    "STRIH_LX_TARGET_IP",
    "COMPANION_SATELLITE_HOST",
    "STRIH_NIC_IFACE",
    "STRIH_NDI_PEER",
    "STRIH_BOXES_DIR",
    "OBS_FLEET",
];

/// Run `bash -c <script>` with `env` set on top of a cleaned environment. (exit, stdout, stderr).
fn bash(env: &[(&str, &str)], script: &str) -> (i32, String, String) {
    let mut cmd = Command::new("bash");
    cmd.arg("-c").arg(script).current_dir(root());
    for k in LEAKY_ENV {
        cmd.env_remove(k);
    }
    for (k, v) in env {
        cmd.env(k, v);
    }
    let out = cmd.output().expect("failed to run bash");
    (
        out.status.code().unwrap_or(-1),
        String::from_utf8_lossy(&out.stdout).into_owned(),
        String::from_utf8_lossy(&out.stderr).into_owned(),
    )
}

/// Source the facts loader and run `body`.
fn with_loader(env: &[(&str, &str)], body: &str) -> (i32, String, String) {
    let script = format!("set -uo pipefail\n. \"{}\"\n{body}", facts_lib().display());
    bash(env, &script)
}

/// A fresh, empty per-test directory (kernel-atomic name via `tempfile`, removed on drop).
struct TmpDir(tempfile::TempDir);
impl TmpDir {
    fn new(_tag: &str) -> Self {
        TmpDir(tempfile::tempdir().expect("create temp dir"))
    }
    fn path(&self) -> &Path {
        self.0.path()
    }
    fn write(&self, name: &str, body: &str) {
        std::fs::write(self.0.path().join(name), body).expect("write fixture");
    }
}

/// strih-snv.env's facts, as a fixture body we can mutate one line at a time (in the `separate` rig
/// layout, whichever one is committed: issue 1569).
fn strih_lx_env() -> String {
    std::fs::read_to_string(Path::new(rig_layout::separate_boxes()).join("strih-snv.env"))
        .expect("strih-snv.env must exist")
}

/// A fixture box named `name` whose facts are strih-snv's with `edit` applied (line-level replace).
fn fixture_box(dir: &TmpDir, name: &str, edits: &[(&str, &str)]) {
    let mut body = strih_lx_env();
    for (from, to) in edits {
        assert!(
            body.contains(from),
            "fixture edit anchor `{from}` not in strih-snv.env"
        );
        body = body.replacen(from, to, 1);
    }
    dir.write(&format!("{name}.env"), &body);
}

const FACT_KEYS: &[&str] = &[
    "STRIH_HOSTNAME",
    "STRIH_IP",
    "STRIH_NDI_PREFIX",
    "STRIH_DANTESYNC_ROLE",
    "STRIH_DANTESYNC_UPSTREAM",
    "STRIH_INTERCOM_CONFIG",
    "STRIH_INTERCOM_HUB_CPUS",
    "STRIH_NIC_DRIVER",
    "STRIH_NIC_OOT_DRIVER",
    "STRIH_NIC_MIN_USB_MBPS",
    "STRIH_NIC_MIN_LINK_MBPS",
    "STRIH_OBS_PROFILE",
    "STRIH_OBS_COLLECTION",
    "STRIH_NDI_RUNTIME_PEER",
    "STRIH_COMPANION_HOST",
    "STRIH_CG_SENDER",
    "STRIH_CAMERAS",
    "STRIH_HDMI_OUTPUT_BACKEND",
    "STRIH_ROLE",
    "STRIH_DANTE_GM",
    "STRIH_PROGRAM_AUDIO_SAMPLER",
    // issue 1439: the console's VBAN program straight into the OBS obs-vban source (stream role).
    "STRIH_PROGRAM_VBAN_STREAMS",
    "STRIH_PROGRAM_VBAN_PORT",
    "STRIH_PROGRAM_VBAN_RESERVE_MS",
    // issue 1462: the OBS program-audio input's name (stream-pp `Zvuk z mixu`, stream-snv `mbc`).
    "STRIH_PROGRAM_AUDIO_INPUT",
    // issue 1439 (ROZHODNUTÉ 6360417876): the VBAN-only leg (a second NIC or a VLAN on the rig NIC).
    "STRIH_PROGRAM_VBAN_LEG",
    "STRIH_PROGRAM_VBAN_LEG_ADDR",
    "STRIH_PROGRAM_VBAN_SENDER",
    // issue 1485: the Dante devices on the leg (strih-snv only).
    "STRIH_DANTE_DEVICES",
    "STRIH_PROGRAM_SENDER",
    "STRIH_VENUE",
    "STRIH_CAMERA_DEV1_NET",
    "STRIH_HTTPS_INTERKOM_HOSTS",
    "STRIH_HTTPS_SHADING_HOST",
    // issue 1424 part 2: the connectors the fixed HDMI output drives + their default views.
    "STRIH_HDMI_OUTPUTS",
    // issue 1453: whether the intercom page is published to phones on mobile data (tunnel + TURN).
    "STRIH_HTTPS_PUBLIC",
    // issue 1462: the stream box's Development design (nested-pro | clip | none).
    "STRIH_STREAM_DEV_SCENE",
    // issue 808 (owner ruling 5977504457): the per-cambox shading relay overrides of the cam1..cam7 panel.
    "STRIH_BKSHADING_RELAYS",
    // issue 1425 (design 6443440513): the box's FIXED OBS audio buffering, ms (0..960).
    "STRIH_AUDIO_BUFFERING_MS",
    // issue 1387: the JPEG XS link -- the strih's N:PORT cameras + their pin, the stream's program
    // port + its pin (the PP pair since issue 1535, 18.11.2026).
    "STRIH_JXS_CAMERAS",
    "STRIH_JXS_CAMERA_PIN_MS",
    // issue 1569 audit (owner 1.12.2026): the receiver bpp cap of the strih's JPEG XS camera inputs.
    "STRIH_JXS_CAMERA_MAX_BPP",
    "STRIH_JXS_PROGRAM_PORT",
    "STRIH_JXS_PROGRAM_PIN_MS",
    // issue 1466: the operator desktop session (openbox | xfce).
    "STRIH_DESKTOP",
    // issues 1510 + 1513: the program Dante device's named latency terms + the program TX.
    "STRIH_DANTE_NETWORK_LATENCY_MS",
    "STRIH_DANTE_RECEIVE_BUFFER_MS",
    "STRIH_DANTE_TX",
    "STRIH_DANTE_TX_TRACK",
    // issue 1425 (obs#96): the program device's RX hand-off margin.
    "STRIH_DANTE_RX_STAMP_MARGIN_MS",
    // issue 1708 (obs#210): how late OBS may still take a received block.
    "STRIH_DANTE_RX_WORK_MARGIN_MS",
    // issue 1553 (dstack#524): the Dante devices the program device asks again (none | names).
    "STRIH_DANTE_RESEND_FROM",
    // issue 1502: the rig NIC's stable short name (`<mac>=<name>` | none).
    "STRIH_NIC_RENAME",
    // issue 1425: the housekeeping CPUs (a cpulist | none).
    "STRIH_HOUSEKEEPING_CPUS",
    "STRIH_DANTE_GM_ADDR", // issue 1553: the address dev1 grades the venue against
    "STRIH_EGRESS_PACING_RATE", // issue 1553: the rig NIC sender egress pacing (none | <N>mbit | <N>gbit)
    "STRIH_PROGRAM_AUDIO_SYNC_MS", // issue 1569: the program audio OBS sync offset (none | ms)
    // issue 1732: the GB vswitcher keeps free by deleting the oldest recordings.
    "STRIH_RECORDINGS_KEEP_FREE_GB",
    // issue 1553: the strih -> stream JPEG XS program link's resend reserve (on | off; the hold is derived).
    "STRIH_JXS_PROGRAM_RESEND",
    // issue 1553 (vstack#64): the camera -> strih link's resend switch (on | off | none; the hold is derived).
    "STRIH_JXS_CAMERA_RESEND",
    // issue 1553 (vstack#45): the JPEG XS program sender's nice + EEVDF slice (strih role; none on the stream).
    "STRIH_JXS_SEND_NICE",
    "STRIH_JXS_SEND_SLICE_100US",
    // issue 1561 (supervisor decision 10.12.2026): the camera inputs' sender binding switch (on | off).
    "STRIH_JXS_CAMERA_SENDER_BIND",
    // issue 1424 (owner 17.12.2026): the operator monitor's connector X keeps connected (strih-pp DP-2).
    "STRIH_X_OPERATOR_OUTPUT",
    // issue 1656: the name of vswitcher's page = vswitcher is installed here (none = not).
    "STRIH_VSWITCHER_HOST",
    // issue 1656: the name of its two Dante receivers without the L / R.
    "STRIH_VSWITCHER_DANTE_LABELS",
    // issue 1599: the venue's stage lights in the shading panel (shading v1.9.0).
    "STRIH_SHADING_LIGHTS_URL",
    "STRIH_POWER_LIMIT_W", // issue 1753: the steady power limit the cooling holds (watts | none)
    // issue 1760: vswitcher's page in a window (yes | no), the screens with a mode of their own (CONNECTOR=WxH@Hz ... | none).
    "STRIH_VSWITCHER_PAGE_WINDOW",
    "STRIH_VSWITCHER_SCREEN_MODES",
    "STRIH_STREAMER_PICTURE_BITS", // issue 1794: the rate of streamer's picture (bits a second | none)
];

// ---------------------------------------------------------------------------------------------
// the loader
// ---------------------------------------------------------------------------------------------

#[test]
fn loader_is_source_only_and_lists_the_fact_keys() {
    let (c, out, err) = with_loader(&[], "strih_box_fact_keys");
    assert_eq!(c, 0, "stderr={err}");
    let keys: Vec<&str> = out.lines().filter(|l| !l.is_empty()).collect();
    assert_eq!(keys, FACT_KEYS, "the fact key list is the contract");
}

#[test]
fn loader_loads_strih_lx_facts() {
    // issue 1569: the values below are the `separate` rig layout's.
    let (c, out, err) = with_loader(
        &[("STRIH_BOXES_DIR", rig_layout::separate_boxes())],
        "strih_box_load strih-snv || exit 9\n\
         for k in $(strih_box_fact_keys); do printf '%s=%s\\n' \"$k\" \"$(strih_box_fact \"$k\")\"; done\n\
         printf 'LOADED=%s\\n' \"$(strih_box_loaded_name)\"",
    );
    assert_eq!(c, 0, "strih-snv must load cleanly; stderr={err}");
    // issue 1584 (owner 9.12.2026): strih-snv's Dante leg is static in the OS since its renumber window; the
    // address is its fact (read here, never typed).
    let leg_addr = format!(
        "STRIH_PROGRAM_VBAN_LEG_ADDR={}",
        box_fact("strih-snv", "STRIH_PROGRAM_VBAN_LEG_ADDR")
    );
    assert!(
        leg_addr.starts_with("STRIH_PROGRAM_VBAN_LEG_ADDR=static:"),
        "{leg_addr}"
    );
    for want in [
        "STRIH_HOSTNAME=strih-snv",
        &snv("STRIH_IP=@STRIH_SNV@"),
        "STRIH_NDI_PREFIX=STRIH-SNV",
        "STRIH_DANTESYNC_ROLE=server",
        "STRIH_DANTESYNC_UPSTREAM=",
        "STRIH_INTERCOM_CONFIG=intercom.strih-snv.toml",
        "STRIH_INTERCOM_HUB_CPUS=0-1",
        // issue 1411: the new notebook's rig NIC is the 10 GbE Thunderbolt Aquantia (in-tree atlantic,
        // PCIe, no USB device), replacing the returned notebook's USB RTL8157 (r8152).
        "STRIH_NIC_DRIVER=atlantic",
        "STRIH_NIC_OOT_DRIVER=none",
        "STRIH_NIC_MIN_USB_MBPS=none",
        "STRIH_NIC_MIN_LINK_MBPS=10000",
        "STRIH_OBS_PROFILE=strih-snv",
        "STRIH_OBS_COLLECTION=strih-snv",
        "STRIH_NDI_RUNTIME_PEER=10.77.9.65",
        "STRIH_COMPANION_HOST=10.77.9.25",
        "STRIH_CG_SENDER=SONGS-SNV (SP-program)",
        "STRIH_CAMERAS=2 3 5",
        "STRIH_HDMI_OUTPUT_BACKEND=vk-direct",
        "STRIH_ROLE=strih",
        "STRIH_DANTE_GM=video-clock.lan",
        "STRIH_PROGRAM_AUDIO_SAMPLER=off",
        // issue 1439 phase 2: the FOH console's `strih-obs` VBAN straight into the OBS obs-vban source
        // `ASIO zvuk` on UDP 6981 (the hub keeps 6980), a low fixed Receive Buffer.
        // issue 1485: the program comes over Dante (the strih-snv-obs device below, issue 1570), no VBAN program
        "STRIH_PROGRAM_VBAN_STREAMS=none",
        "STRIH_PROGRAM_VBAN_PORT=none",
        "STRIH_PROGRAM_VBAN_RESERVE_MS=none",
        "STRIH_PROGRAM_AUDIO_INPUT=ASIO zvuk",
        // issue 1439 (supervisor 23.10.2026 10:31): VLAN 70 tagged on the rig NIC. Issue 1519: VBAN on the
        // Dante leg is retired (dstack's generic filter), so no sender. Issue 1553: the Dante leg was DHCP;
        // issue 1584: static on the SNV PCs (above).
        "STRIH_PROGRAM_VBAN_LEG=vlan:70",
        &leg_addr,
        "STRIH_PROGRAM_VBAN_SENDER=none",
        // issue 1485: the hub's Dante device + the OBS device; issue 1519: no RX range (the fixed slot blocks).
        // issue 1570 (SNV line, dcontroller#169): the OBS device carries the venue, `strih-snv-obs`.
        "STRIH_DANTE_DEVICES=strih-snv-intercom=4441:8801:4456 strih-snv-obs=4440:8800:4455 strih-snv-vswitcher=4442:8802:4457",
        "STRIH_PROGRAM_SENDER=none",
        "STRIH_VENUE=snv",
        "STRIH_CAMERA_DEV1_NET=direct",
        // issue 1399: the TLS front end the box serves itself (design 6142127441).
        "STRIH_HTTPS_INTERKOM_HOSTS=interkom-lx.newlevel.media interkom.newlevel.media interkom-snv.newlevel.media",
        "STRIH_HTTPS_SHADING_HOST=shading.newlevel.media",
        // issue 1424 part 2: one output on the first connected HDMI (the issue-1346 behaviour).
        "STRIH_HDMI_OUTPUTS=auto",
        // issue 1453: strih-snv publishes its intercom page to mobile data (tunnel + TURN).
        "STRIH_HTTPS_PUBLIC=yes",
        // issue 1462: the strih role has no stream Development scene.
        "STRIH_STREAM_DEV_SCENE=none",
        // issue 1556: the Orange handheld board (cam3-shading) controls cam3; cam2 takes the default cambox relay.
        "STRIH_BKSHADING_RELAYS=3=sbc-relay@register:cam3-shading",
        // issue 1425: strih-snv drew 0 ms on its last 10 launches; the fact fixes it there.
        "STRIH_AUDIO_BUFFERING_MS=0",
        // issue 1387: cam2/3/5 on the JPEG XS link at their live ports; issue 1553: the pin with the
        // owner's one more frame of reserve (2.12.2026), the 133.3 ms grid age.
        "STRIH_JXS_CAMERAS=2:7002 3:7003 5:7000",
        "STRIH_JXS_CAMERA_PIN_MS=70",
        // issue 1589 (owner 13.12.2026): the separate rig caps no camera input; the 4 is the joint rig's.
        "STRIH_JXS_CAMERA_MAX_BPP=0",
        "STRIH_JXS_PROGRAM_PORT=none",
        "STRIH_JXS_PROGRAM_PIN_MS=none",
        // issue 1466: strih-snv stays on the openbox kiosk until its turn.
        "STRIH_DESKTOP=openbox",
        // issues 1510 + 1513: P = 1 + 12.041666 ms, today's; strih-snv-obs sends nothing.
        "STRIH_DANTE_NETWORK_LATENCY_MS=1",
        "STRIH_DANTE_RECEIVE_BUFFER_MS=12.041666",
        "STRIH_DANTE_TX=none",
        "STRIH_DANTE_TX_TRACK=none",
        // issue 1425 (obs#96): strih-snv-obs stamps every RX chunk 10 ms after dlink's play time.
        "STRIH_DANTE_RX_STAMP_MARGIN_MS=10",
        // issue 1553: only stream-snv asks mbc-snv again.
        "STRIH_DANTE_RESEND_FROM=none",
        // issue 1502: strih-snv's rig NIC keeps its kernel name.
        "STRIH_NIC_RENAME=none",
        // issue 1425: strih-snv's housekeeping (ROZHODNUTE 7183885100: 0-3, two whole cores, the OBS mask 4-15 follows it).
        "STRIH_HOUSEKEEPING_CPUS=0-3",
        // issue 1553: the sender egress pacing, one value on every box.
        "STRIH_EGRESS_PACING_RATE=900mbit",
        // issue 1553: the program audio follows the cameras' added frame (pin 36 -> 70).
        "STRIH_PROGRAM_AUDIO_SYNC_MS=34",
        // issue 1732: vswitcher deletes below 60 GB free (owner 28.12.2026).
        "STRIH_RECORDINGS_KEEP_FREE_GB=60",
        // issue 1553: the program resend switch is the venue stream box's; the strih carries none.
        "STRIH_JXS_PROGRAM_RESEND=none",
        // issue 1553: the camera link's resend switch is the strih's own (its cameras arrive here).
        "STRIH_JXS_CAMERA_RESEND=on",
        // issue 1553 (vstack#45): the program sender's jxs-send at nice -5 and a 0.3 ms slice.
        "STRIH_JXS_SEND_NICE=-5",
        "STRIH_JXS_SEND_SLICE_100US=3",
        // issue 1561: the camera sender binding ships on: the obs Kamera pick moves the sender (v0.4.86).
        "STRIH_JXS_CAMERA_SENDER_BIND=on",
        "LOADED=strih-snv",
    ] {
        assert!(
            out.lines().any(|l| l == want),
            "missing `{want}` in:\n{out}"
        );
    }
}

#[test]
fn accessors_lazily_load_the_default_box_strih_lx() {
    // No explicit load: the first accessor call loads the default box.
    let (c, out, err) = with_loader(&[], "strih_box_fact STRIH_IP; echo; strih_box_loaded_name");
    assert_eq!(c, 0, "stderr={err}");
    assert_eq!(out, snv("@STRIH_SNV@\nstrih-snv"), "got: {out}");
}

/// issue 1412: strih-pp carries every fact; the last open one (the NDI runtime peer) is answered
/// 11.10.2026. Since issue 1413 it is cam7 (10.77.9.67), a cambox on the Poprad network: SNV cam5
/// is not reachable from the PP LAN.
#[test]
fn strih_pp_loads_with_every_fact_answered() {
    let (c, out, err) = with_loader(
        &[],
        "strih_box_load strih-pp || exit 9\nstrih_lx_ndi_runtime_peer",
    );
    assert_eq!(c, 0, "strih-pp must load; stderr={err}");
    assert!(!err.contains("TODO_OWNER"), "{err}");
    assert_eq!(out.trim(), "10.77.9.67");
}

/// issue 1412: with strih-pp decided, the "name EVERY open fact" contract keeps a fixture of its own.
#[test]
fn several_todo_owner_values_are_each_named() {
    let d = TmpDir::new("todo3");
    fixture_box(
        &d,
        "strih-snv",
        &[
            ("STRIH_NIC_DRIVER=atlantic", "STRIH_NIC_DRIVER=TODO_OWNER"),
            ("STRIH_CAMERAS=2 3 5", "STRIH_CAMERAS=TODO_OWNER"),
            ("STRIH_ROLE=strih", "STRIH_ROLE=TODO_OWNER"),
        ],
    );
    let dir = d.path().to_string_lossy().into_owned();
    let (c, _o, err) = with_loader(&[("STRIH_BOXES_DIR", &dir)], "strih_box_load strih-snv");
    assert_ne!(c, 0);
    for k in ["STRIH_NIC_DRIVER", "STRIH_CAMERAS", "STRIH_ROLE"] {
        assert!(err.contains(&format!("{k} is TODO_OWNER")), "{k}: {err}");
    }
}

#[test]
fn a_single_todo_owner_value_is_refused_by_name() {
    let d = TmpDir::new("todo1");
    fixture_box(
        &d,
        "strih-snv",
        &[("STRIH_NIC_DRIVER=atlantic", "STRIH_NIC_DRIVER=TODO_OWNER")],
    );
    let dir = d.path().to_string_lossy().into_owned();
    let (c, _o, err) = with_loader(&[("STRIH_BOXES_DIR", &dir)], "strih_box_load strih-snv");
    assert_ne!(c, 0);
    assert!(err.contains("STRIH_NIC_DRIVER is TODO_OWNER"), "{err}");
}

/// Every malformed-fact shape refuses with a message naming the problem.
#[test]
fn malformed_fact_files_are_refused() {
    type Case<'a> = (&'a str, Vec<(&'a str, &'a str)>, &'a str);
    // issue 1584: the edits address strih-snv's committed STRIH_IP line (its fact), never a typed copy.
    let ip_line = snv("STRIH_IP=@STRIH_SNV@");
    let dup_ip = snv("STRIH_IP=@STRIH_SNV@\nSTRIH_CAMERAS=");
    let cases: Vec<Case> = vec![
        (
            "unknown key",
            vec![("STRIH_CAMERAS=", "STRIH_BOGUS=1\nSTRIH_CAMERAS=")],
            "unknown fact STRIH_BOGUS",
        ),
        (
            "duplicate key",
            vec![("STRIH_CAMERAS=", dup_ip.as_str())],
            "duplicate fact STRIH_IP",
        ),
        (
            "missing key",
            vec![("STRIH_NIC_DRIVER=atlantic\n", "")],
            "missing fact STRIH_NIC_DRIVER",
        ),
        (
            "shell metachar",
            vec![("STRIH_OBS_PROFILE=strih-snv", "STRIH_OBS_PROFILE=$(reboot)")],
            "unsafe character",
        ),
        (
            "not KEY=value",
            vec![("STRIH_CAMERAS=", "export STRIH_X\nSTRIH_CAMERAS=")],
            "not a KEY=value line",
        ),
        (
            "bad ip",
            vec![(ip_line.as_str(), "STRIH_IP=10.77.9")],
            "STRIH_IP",
        ),
        (
            "bad role",
            vec![("STRIH_DANTESYNC_ROLE=server", "STRIH_DANTESYNC_ROLE=master")],
            "STRIH_DANTESYNC_ROLE",
        ),
        (
            "client without upstream",
            vec![("STRIH_DANTESYNC_ROLE=server", "STRIH_DANTESYNC_ROLE=client")],
            "STRIH_DANTESYNC_UPSTREAM",
        ),
        (
            "server with upstream",
            vec![(
                "STRIH_DANTESYNC_UPSTREAM=\n",
                "STRIH_DANTESYNC_UPSTREAM=strih.lan\n",
            )],
            "STRIH_DANTESYNC_UPSTREAM",
        ),
        (
            "prefix != upper(hostname)",
            vec![("STRIH_NDI_PREFIX=STRIH-SNV", "STRIH_NDI_PREFIX=STRIH-PP")],
            "STRIH_NDI_PREFIX",
        ),
        (
            "hostname != file name",
            vec![("STRIH_HOSTNAME=strih-snv", "STRIH_HOSTNAME=strih-other")],
            "STRIH_HOSTNAME",
        ),
        (
            "intercom config not a release file name intercom.*.toml",
            vec![(
                "STRIH_INTERCOM_CONFIG=intercom.strih-snv.toml",
                "STRIH_INTERCOM_CONFIG=/etc/intercom-hub/intercom.toml",
            )],
            "STRIH_INTERCOM_CONFIG",
        ),
        (
            "client upstream is not a host name",
            vec![
                ("STRIH_DANTESYNC_ROLE=server", "STRIH_DANTESYNC_ROLE=client"),
                (
                    "STRIH_DANTESYNC_UPSTREAM=\n",
                    "STRIH_DANTESYNC_UPSTREAM=venue ntp.lan\n",
                ),
            ],
            "STRIH_DANTESYNC_UPSTREAM",
        ),
        (
            "client upstream that is a flag, not a host",
            vec![
                ("STRIH_DANTESYNC_ROLE=server", "STRIH_DANTESYNC_ROLE=client"),
                (
                    "STRIH_DANTESYNC_UPSTREAM=\n",
                    "STRIH_DANTESYNC_UPSTREAM=--master\n",
                ),
            ],
            "STRIH_DANTESYNC_UPSTREAM",
        ),
        (
            "Companion host that is a flag, not a host",
            vec![("STRIH_COMPANION_HOST=10.77.9.25", "STRIH_COMPANION_HOST=-x")],
            "STRIH_COMPANION_HOST",
        ),
        (
            "NDI runtime peer that is a flag, not a host",
            vec![(
                "STRIH_NDI_RUNTIME_PEER=10.77.9.65",
                "STRIH_NDI_RUNTIME_PEER=--x",
            )],
            "STRIH_NDI_RUNTIME_PEER",
        ),
        (
            "control character in a value",
            vec![(
                "STRIH_CG_SENDER=SONGS-SNV (SP-program)",
                "STRIH_CG_SENDER=RESOLUME-SNV\t(cg-obs)",
            )],
            "unsafe character",
        ),
        (
            "camera listed twice",
            vec![("STRIH_CAMERAS=2 3 5", "STRIH_CAMERAS=1 2 2")],
            "STRIH_CAMERAS",
        ),
        (
            "camera number with a leading zero",
            vec![("STRIH_CAMERAS=2 3 5", "STRIH_CAMERAS=01 2")],
            "STRIH_CAMERAS",
        ),
        (
            "cameras not numbers",
            vec![("STRIH_CAMERAS=2 3 5", "STRIH_CAMERAS=1 two")],
            "STRIH_CAMERAS",
        ),
        (
            "camera network that is neither direct, none nor an A.B.C prefix (issue 1413)",
            vec![(
                "STRIH_CAMERA_DEV1_NET=direct",
                "STRIH_CAMERA_DEV1_NET=10.76",
            )],
            "STRIH_CAMERA_DEV1_NET",
        ),
        (
            "camera network none on a box that lists cameras (issue 1413)",
            vec![("STRIH_CAMERA_DEV1_NET=direct", "STRIH_CAMERA_DEV1_NET=none")],
            "STRIH_CAMERA_DEV1_NET",
        ),
        (
            "camera network prefix with an octet over 255 (issue 1413)",
            vec![(
                "STRIH_CAMERA_DEV1_NET=direct",
                "STRIH_CAMERA_DEV1_NET=10.300.9",
            )],
            "STRIH_CAMERA_DEV1_NET",
        ),
        (
            "empty required fact",
            vec![("STRIH_NIC_DRIVER=atlantic", "STRIH_NIC_DRIVER=")],
            "STRIH_NIC_DRIVER is empty",
        ),
        (
            "HDMI output backend is neither lease nor vk-direct (issue 1346)",
            vec![(
                "STRIH_HDMI_OUTPUT_BACKEND=vk-direct",
                "STRIH_HDMI_OUTPUT_BACKEND=vulkan",
            )],
            "STRIH_HDMI_OUTPUT_BACKEND",
        ),
    ];
    for (label, edits, want) in cases {
        let d = TmpDir::new("bad");
        fixture_box(&d, "strih-snv", &edits);
        let dir = d.path().to_string_lossy().into_owned();
        let (c, out, err) = with_loader(
            &[("STRIH_BOXES_DIR", &dir)],
            "strih_box_load strih-snv && echo LOADED",
        );
        assert_ne!(c, 0, "[{label}] must refuse; out={out}");
        assert!(!out.contains("LOADED"), "[{label}] loaded anyway");
        assert!(
            err.contains(want),
            "[{label}] stderr must mention `{want}`:\n{err}"
        );
    }
}

#[test]
fn a_box_name_is_a_plain_name_never_a_path() {
    for bad in ["../strih-snv", "strih lx", "", "Strih-LX", "strih-snv/"] {
        let (c, _o, err) = with_loader(&[], &format!("strih_box_load '{bad}'"));
        assert_ne!(c, 0, "box name `{bad}` must be refused");
        assert!(err.contains("box name"), "`{bad}`: {err}");
    }
    let (c, _o, err) = with_loader(&[], "strih_box_load strih-nowhere");
    assert_ne!(c, 0);
    assert!(err.contains("no fact file"), "{err}");
}

#[test]
fn a_fact_file_is_parsed_never_executed() {
    let d = TmpDir::new("noexec");
    let marker = d.path().join("executed");
    // A line that would create the marker if the loader SOURCED the file.
    let edit = format!("touch {}\nSTRIH_CAMERAS=", marker.display());
    fixture_box(&d, "strih-snv", &[("STRIH_CAMERAS=", &edit)]);
    let dir = d.path().to_string_lossy().into_owned();
    let (c, _o, _e) = with_loader(&[("STRIH_BOXES_DIR", &dir)], "strih_box_load strih-snv");
    assert_ne!(c, 0, "a non KEY=value line refuses");
    assert!(!marker.exists(), "the fact file must never be executed");
}

#[test]
fn a_fleet_row_that_disagrees_with_the_fact_ip_is_refused() {
    let fleet = snv(
        "strih-snv|10.77.9.203|linux-genlock|always\nstream|@STREAM_SNV@|windows-genlock|always",
    );
    let (c, _o, err) = with_loader(&[("OBS_FLEET", fleet.as_str())], "strih_box_load strih-snv");
    assert_ne!(c, 0, "fleet row .203 vs fact .202 must refuse");
    assert!(err.contains("fleet"), "{err}");
    // A box with NO fleet row yet (a new strih before go-live) is fine.
    let fleet2 = snv("stream|@STREAM_SNV@|windows-genlock|always");
    let (c2, _o, err2) = with_loader(
        &[("OBS_FLEET", fleet2.as_str())],
        "strih_box_load strih-snv",
    );
    assert_eq!(
        c2, 0,
        "no fleet row = not yet in the fleet, allowed: {err2}"
    );
}

#[test]
fn the_real_fleet_row_matches_the_fact_file() {
    let (c, out, err) = with_loader(
        &[],
        &format!(
            ". \"{}\"\nprintf '%s|%s' \"$(obs_fleet_host strih-snv)\" \"$(strih_box_fact STRIH_IP)\"",
            root().join("scripts/lib/obs-fleet.sh").display()
        ),
    );
    assert_eq!(c, 0, "{err}");
    let (fleet, fact) = out.split_once('|').expect("two fields");
    assert_eq!(
        fleet, fact,
        "obs-fleet.sh strih-snv row must equal strih-snv.env STRIH_IP"
    );
}

#[test]
fn a_per_run_env_knob_that_contradicts_a_fact_is_refused() {
    let (c, _o, err) = with_loader(
        &[("STRIH_LX_IP", "10.77.9.203")],
        "strih_box_load strih-snv",
    );
    assert_ne!(c, 0);
    assert!(err.contains("STRIH_LX_IP"), "{err}");
    let (c2, _o, err2) = with_loader(
        &[("STRIH_LX_DANTESYNC_ROLE", "client")],
        "strih_box_load strih-snv",
    );
    assert_ne!(c2, 0);
    assert!(err2.contains("STRIH_LX_DANTESYNC_ROLE"), "{err2}");
    // An env value EQUAL to the fact is harmless (the old documented invocation still works).
    let (c3, _o, err3) = with_loader(&[("STRIH_LX_IP", &strih_snv())], "strih_box_load strih-snv");
    assert_eq!(c3, 0, "{err3}");
}

#[test]
fn cli_parses_box_flag_default_strih_lx() {
    for (args, want) in [
        ("", "strih-snv"),
        ("--box strih-pp", "strih-pp"),
        ("--box=strih-pp", "strih-pp"),
        ("--yes --box strih-snv", "strih-snv"),
    ] {
        let (c, out, err) = with_loader(&[], &format!("strih_box_cli_box {args}"));
        assert_eq!(c, 0, "`{args}`: {err}");
        assert_eq!(out.trim(), want, "`{args}`");
    }
    for bad in ["--box", "--frobnicate", "--box a --box b"] {
        let (c, _o, err) = with_loader(&[], &format!("strih_box_cli_box {bad}"));
        assert_ne!(c, 0, "`{bad}` must be refused");
        assert!(!err.is_empty(), "`{bad}` must say why");
    }
}

// ---------------------------------------------------------------------------------------------
// the orchestrators
// ---------------------------------------------------------------------------------------------

/// `. setup-strih.sh --box X` (the source-guard stops before the root-only flow).
fn source_orchestrator(script: &str, args: &str, env: &[(&str, &str)]) -> (i32, String, String) {
    let body = format!(
        ". \"{}\" {args}\necho SOURCED-OK",
        root().join(script).display()
    );
    bash(env, &body)
}

#[test]
fn setup_and_verify_refuse_the_todo_owner_box() {
    let d = TmpDir::new("todo-orch");
    fixture_box(
        &d,
        "strih-todo",
        &[(
            "STRIH_NDI_RUNTIME_PEER=10.77.9.65",
            "STRIH_NDI_RUNTIME_PEER=TODO_OWNER",
        )],
    );
    let dir = d.path().to_string_lossy().into_owned();
    for script in ["scripts/setup-strih.sh", "scripts/verify-strih.sh"] {
        let (c, out, err) =
            source_orchestrator(script, "--box strih-todo", &[("STRIH_BOXES_DIR", &dir)]);
        assert_ne!(c, 0, "{script} --box strih-todo must refuse; out={out}");
        assert!(
            !out.contains("SOURCED-OK"),
            "{script} continued past the refusal"
        );
        assert!(
            err.contains("STRIH_NDI_RUNTIME_PEER is TODO_OWNER"),
            "{script}: refusal must name the open fact:\n{err}"
        );
        let (c2, _o, err2) = source_orchestrator(script, "--box strih-nowhere", &[]);
        assert_ne!(c2, 0, "{script}: unknown box must refuse");
        assert!(err2.contains("no fact file"), "{script}: {err2}");
    }
}

#[test]
fn setup_and_verify_default_to_strih_lx() {
    for script in ["scripts/setup-strih.sh", "scripts/verify-strih.sh"] {
        let (c, out, err) = source_orchestrator(script, "", &[]);
        assert_eq!(c, 0, "{script}: {err}");
        assert!(out.contains("SOURCED-OK"));
        let body = format!(
            ". \"{}\"\nstrih_box_loaded_name",
            root().join(script).display()
        );
        let (_c, out2, _e) = bash(&[], &body);
        assert_eq!(out2.trim(), "strih-snv", "{script} default box");
    }
}

/// The byte-identity net: every fact-dependent output of `setup-strih.sh --box strih-snv` equals the
/// pre-change (strih-snv-literal) output.
#[test]
fn strih_lx_generated_output_is_byte_identical_to_the_pre_change_golden() {
    let render = root().join("tests/fixtures/strih_box_1361/render.sh");
    let golden =
        std::fs::read_to_string(root().join("tests/fixtures/strih_box_1361/strih-snv.golden"))
            .expect("golden");
    let body = format!(
        "bash \"{}\" \"{}\" strih-snv",
        render.display(),
        root().display()
    );
    // issue 1569: the golden is the `separate` rig layout's output.
    let (c, out, err) = bash(&[("STRIH_BOXES_DIR", rig_layout::separate_boxes())], &body);
    assert_eq!(c, 0, "render failed: {err}");
    if out != golden {
        let first = out
            .lines()
            .zip(golden.lines())
            .enumerate()
            .find(|(_, (a, b))| a != b)
            .map(|(i, (a, b))| format!("line {}: got `{a}` want `{b}`", i + 1))
            .unwrap_or_else(|| format!("length differs: got {} want {}", out.len(), golden.len()));
        panic!("strih-snv output drifted from the pre-change golden -- {first}");
    }
}

#[test]
fn setup_strih_takes_every_identity_value_from_the_facts() {
    let s = std::fs::read_to_string(root().join("scripts/setup-strih.sh")).unwrap();
    for want in [
        ". \"${HERE}/lib/strih-box-facts.sh\"",
        "STRIH_FACT_BOX=\"$(strih_box_cli_box \"$@\")\"",
        "strih_box_load \"$STRIH_FACT_BOX\"",
        "DS_ROLE=\"$(strih_lx_dantesync_role)\"",
        "DS_ARGS=\"$(strih_lx_dantesync_args)\"",
        "NDI_PEER=\"${STRIH_NDI_PEER:-$(strih_lx_ndi_runtime_peer)}\"",
        // the file's existence is checked in the release bundle, not at fact load
        "[ -f \"${IH_BUNDLE}/$(strih_lx_intercom_config)\" ]",
        "\"${IH_BUNDLE}/$(strih_lx_intercom_config)\" /etc/intercom-hub/intercom.toml",
        "strih_obs_box_facts_dropin_text > \"${USER_HOME}/.config/systemd/user/strih-obs.service.d/10-box-facts.conf\"",
        "\"${HERE}/verify-strih.sh\" --box \"$STRIH_FACT_BOX\"",
    ] {
        assert!(s.contains(want), "setup-strih.sh must carry `{want}`");
    }
    // The box selection + load happens BEFORE the source-guard, so a sourced setup (tests) sees the
    // same facts the real run uses.
    let load = s.find("strih_box_load \"$STRIH_FACT_BOX\"").unwrap();
    let guard = s
        .find("if [ \"${BASH_SOURCE[0]}\" != \"${0}\" ]; then")
        .unwrap();
    assert!(load < guard, "load facts before the source-guard");
}

#[test]
fn verify_strih_takes_the_box_facts() {
    let v = std::fs::read_to_string(root().join("scripts/verify-strih.sh")).unwrap();
    for want in [
        ". \"${HERE}/lib/strih-box-facts.sh\"",
        "STRIH_FACT_BOX=\"$(strih_box_cli_box \"$@\")\"",
        "strih_box_load \"$STRIH_FACT_BOX\"",
        "DS_ROLE_V=\"$(strih_lx_dantesync_role)\"",
        "IRQ_TARGET_IP=\"${STRIH_LX_TARGET_IP:-$(strih_lx_ip)}\"",
        "strih_nic_iface_by_driver /sys \"$(strih_lx_nic_driver)\"",
    ] {
        assert!(v.contains(want), "verify-strih.sh must carry `{want}`");
    }
}

#[test]
fn obs_profile_and_collection_facts_reach_the_launcher_via_a_unit_dropin() {
    let (c, out, err) = with_loader(
        &[],
        &format!(
            ". \"{}\"\nstrih_obs_box_facts_dropin_text",
            root().join("scripts/lib/strih-provision.sh").display()
        ),
    );
    assert_eq!(c, 0, "{err}");
    assert_eq!(
        out,
        snv("[Service]\nEnvironment=\"STRIH_OBS_PROFILE=strih-snv\"\nEnvironment=\"STRIH_OBS_COLLECTION=strih-snv\"\nEnvironment=\"STRIH_RIG_IP=@STRIH_SNV@\"\n"),
        "drop-in text"
    );
    // the launcher still reads exactly these two env names.
    let l = std::fs::read_to_string(root().join("scripts/strih-obs-start.sh")).unwrap();
    assert!(l.contains("STRIH_OBS_PROFILE=\"${STRIH_OBS_PROFILE:-"));
    assert!(l.contains("STRIH_OBS_COLLECTION=\"${STRIH_OBS_COLLECTION:-"));
}

#[test]
fn seed_manifest_follows_the_camera_and_cg_facts() {
    let d = TmpDir::new("seed");
    fixture_box(
        &d,
        "strih-snv",
        &[
            ("STRIH_CAMERAS=2 3 5", "STRIH_CAMERAS=2 5"),
            // issue 1387: a JPEG XS camera must be one of the box's cameras.
            (
                "STRIH_JXS_CAMERAS=2:7002 3:7003 5:7000",
                "STRIH_JXS_CAMERAS=2:7002 5:7000",
            ),
            // issue 808 (owner 26.10.2026): a relay override must name one of the box's cameras.
            (
                "STRIH_BKSHADING_RELAYS=3=sbc-relay@register:cam3-shading",
                "STRIH_BKSHADING_RELAYS=none",
            ),
            (
                "STRIH_CG_SENDER=SONGS-SNV (SP-program)",
                "STRIH_CG_SENDER=none",
            ),
        ],
    );
    let dir = d.path().to_string_lossy().into_owned();
    let (c, out, err) = with_loader(
        &[("STRIH_BOXES_DIR", &dir)],
        &format!(
            ". \"{}\"\nstrih_box_load strih-snv || exit 9\nstrih_lx_seed_manifest_json | python3 -c 'import json,sys; d=json.load(sys.stdin); print(\" \".join(i[\"input\"] for i in d[\"inputs\"]))'",
            root().join("scripts/lib/strih-provision.sh").display()
        ),
    );
    assert_eq!(c, 0, "{err}");
    assert_eq!(out.trim(), "NDI cam2 NDI cam5 NDI 2ME PVW NDI 2ME PGM (mv)");
}

// ---------------------------------------------------------------------------------------------
// the static net: no strih-snv identity literal outside strih-snv.env
// ---------------------------------------------------------------------------------------------

/// Tokens that legitimately contain an identity string and are NOT a box fact:
///   * the on-box ROLE artifact paths (the same name on every strih box, read by strih_scenes.py /
///     strih-obs-start.sh -- historical names, not the box identity);
///   * the retired logind drop-in a self-heal removes (a historical file name, issue 1414 keeps it);
///   * the committed strih-nic-irq-affinity.service Description (pinned byte-identical to systemd/);
///   * the loader's default-box constant (the selector default, the dispatch's `--box` default).
const ALLOWED_TOKENS: &[&str] = &[
    "strih-seed.json",
    "strih-lx-projector.json",
    "strih-profile-facts.txt",
    "90-strih-lx.conf",
    "Description=strih-snv:",
    "STRIH_BOX_DEFAULT=strih-snv",
];

#[test]
fn no_strih_lx_identity_literal_remains_outside_the_fact_file() {
    // The identity values = strih-snv.env's facts that name THIS box / venue.
    let env = strih_lx_env();
    let fact = |k: &str| -> String {
        env.lines()
            .find_map(|l| l.strip_prefix(&format!("{k}=")))
            .unwrap_or_else(|| panic!("{k} not in strih-snv.env"))
            .to_string()
    };
    let mut needles: Vec<String> = [
        "STRIH_HOSTNAME",
        "STRIH_IP",
        "STRIH_NDI_PREFIX",
        "STRIH_NDI_RUNTIME_PEER",
        "STRIH_COMPANION_HOST",
        "STRIH_CG_SENDER",
        "STRIH_NIC_DRIVER",
    ]
    .iter()
    .map(|k| fact(k))
    .collect();
    let ic = fact("STRIH_INTERCOM_CONFIG");
    needles.push(ic.rsplit('/').next().unwrap().to_string());
    needles.push("strih.lan".to_string());

    let mut hits = Vec::new();
    for f in [
        "scripts/setup-strih.sh",
        "scripts/verify-strih.sh",
        "scripts/lib/strih-provision.sh",
        "scripts/lib/strih-dantesync.sh",
        "scripts/lib/strih-box-facts.sh",
    ] {
        let text = std::fs::read_to_string(root().join(f)).unwrap();
        for (i, line) in text.lines().enumerate() {
            if line.trim_start().starts_with('#') {
                continue;
            }
            let mut l = line.to_string();
            for t in ALLOWED_TOKENS {
                l = l.replace(t, "");
            }
            for n in &needles {
                if l.contains(n.as_str()) {
                    hits.push(format!("{f}:{}: `{n}` in `{}`", i + 1, line.trim()));
                }
            }
        }
    }
    assert!(
        hits.is_empty(),
        "strih-snv identity literals must live only in scripts/strih-boxes/strih-snv.env:\n{}",
        hits.join("\n")
    );
}

/// A client box whose venue NTP host is NAMED like a master (`ntp-master.lan`) loads AND renders a
/// client unit -- the host name is not a master flag (review finding: it used to pass the loader and
/// then fail setup step 2).
#[test]
fn a_client_box_with_a_master_named_upstream_host_renders_its_unit() {
    let d = TmpDir::new("client");
    fixture_box(
        &d,
        "strih-snv",
        &[
            ("STRIH_DANTESYNC_ROLE=server", "STRIH_DANTESYNC_ROLE=client"),
            (
                "STRIH_DANTESYNC_UPSTREAM=\n",
                "STRIH_DANTESYNC_UPSTREAM=ntp-master.lan\n",
            ),
        ],
    );
    let dir = d.path().to_string_lossy().into_owned();
    let (c, out, err) = with_loader(
        &[("STRIH_BOXES_DIR", &dir)],
        &format!(
            ". \"{}\"\nstrih_box_load strih-snv || exit 9\n\
             strih_dantesync_unit_text \"$(strih_lx_dantesync_role)\" \"$(strih_lx_dantesync_args)\"",
            root().join("scripts/lib/strih-provision.sh").display()
        ),
    );
    assert_eq!(c, 0, "a client box must render its unit: {err}");
    assert!(
        out.contains("ExecStart=/usr/local/bin/dsync --ntp-server ntp-master.lan\n"),
        "{out}"
    );
}

/// The facts reach EVERY fact-dependent output: render a synthetic box whose every fact differs from
/// strih-snv and prove no strih-snv value (and no unsubstituted placeholder) survives anywhere.
#[test]
fn every_fact_dependent_output_follows_a_different_box() {
    let d = TmpDir::new("zz");
    fixture_box(
        &d,
        "strih-zz",
        &[
            ("STRIH_HOSTNAME=strih-snv", "STRIH_HOSTNAME=strih-zz"),
            (&snv("STRIH_IP=@STRIH_SNV@"), "STRIH_IP=10.0.0.5"),
            ("STRIH_NDI_PREFIX=STRIH-SNV", "STRIH_NDI_PREFIX=STRIH-ZZ"),
            ("STRIH_DANTESYNC_ROLE=server", "STRIH_DANTESYNC_ROLE=client"),
            (
                "STRIH_DANTESYNC_UPSTREAM=\n",
                "STRIH_DANTESYNC_UPSTREAM=venue-ntp.lan\n",
            ),
            ("STRIH_NIC_DRIVER=atlantic", "STRIH_NIC_DRIVER=r8169"),
            (
                "STRIH_OBS_PROFILE=strih-snv",
                "STRIH_OBS_PROFILE=zz-profile",
            ),
            (
                "STRIH_OBS_COLLECTION=strih-snv",
                "STRIH_OBS_COLLECTION=zz-collection",
            ),
            (
                "STRIH_NDI_RUNTIME_PEER=10.77.9.65",
                "STRIH_NDI_RUNTIME_PEER=10.0.0.61",
            ),
            (
                "STRIH_COMPANION_HOST=10.77.9.25",
                "STRIH_COMPANION_HOST=10.0.0.205",
            ),
            (
                "STRIH_CG_SENDER=SONGS-SNV (SP-program)",
                "STRIH_CG_SENDER=none",
            ),
            ("STRIH_CAMERAS=2 3 5", "STRIH_CAMERAS=1 3"),
            // issue 808: a relay override must name one of the box's cameras.
            (
                "STRIH_BKSHADING_RELAYS=3=sbc-relay@register:cam3-shading",
                "STRIH_BKSHADING_RELAYS=1=sbc-relay@register:cam3-shading",
            ),
            // issue 1387: a JPEG XS camera must be one of the box's cameras.
            (
                "STRIH_JXS_CAMERAS=2:7002 3:7003 5:7000",
                "STRIH_JXS_CAMERAS=3:7003",
            ),
            // issue 1570 (the SNV line): the program device carries the box name, so a new box names its own.
            (
                " strih-snv-obs=4440:8800:4455 strih-snv-vswitcher=4442:8802:4457\n",
                " strih-zz-obs=4440:8800:4455\n",
            ),
        ],
    );
    let dir = d.path().to_string_lossy().into_owned();
    let render = root().join("tests/fixtures/strih_box_1361/render.sh");
    let body = format!(
        "bash \"{}\" \"{}\" strih-zz\nprintf '=== dropin ===\\n'\n\
         . \"{}\" --box strih-zz\nstrih_obs_box_facts_dropin_text",
        render.display(),
        root().display(),
        root().join("scripts/setup-strih.sh").display()
    );
    let (c, out, err) = bash(&[("STRIH_BOXES_DIR", &dir)], &body);
    assert_eq!(c, 0, "render failed: {err}");
    for gone in [
        strih_snv().as_str(),
        "10.77.9.65",
        "10.77.9.25",
        "atlantic",
        "STRIH-SNV",
        "strih-snv",
        "RESOLUME-SNV",
        "@STRIH_",
    ] {
        assert!(
            !out.contains(gone),
            "a strih-snv value / placeholder `{gone}` survived for strih-zz:\n{out}"
        );
    }
    for want in [
        "=== hostname ===\nstrih-zz\n",
        "=== ip ===\n10.0.0.5\n",
        "=== host ===\n10.0.0.5\n",
        "STRIH-ZZ (2ME PGM)",
        "STRIH-ZZ (Grading)",
        "{\"sender\": \"STRIH-ZZ (2ME PVW)\", \"input\": \"NDI 2ME PVW\", \"scene\": \"2ME PVW\"}",
        "{\"sender\": \"CAM3 (usb)\", \"input\": \"NDI cam3\", \"scene\": \"Cam 3\"}",
        "ExecStart=/usr/local/bin/dsync --ntp-server venue-ntp.lan --interface enp7s0\n",
        "# strih-zz OBS kiosk boot",
        "label=\"strih-zz\"",
        "TARGET_IP=\"${STRIH_LX_TARGET_IP:-10.0.0.5}\"",
        "[ \"$_drv\" = r8169 ]",
        "=== ndi-runtime-peer ===\n10.0.0.61\n",
        "COMPANION_SATELLITE_HOST=10.0.0.205",
        "\"remoteIp\": \"10.0.0.205\"",
        "Environment=\"STRIH_OBS_PROFILE=zz-profile\"",
        "Environment=\"STRIH_OBS_COLLECTION=zz-collection\"",
        "Environment=\"STRIH_RIG_IP=10.0.0.5\"",
    ] {
        assert!(out.contains(want), "strih-zz output lacks `{want}`:\n{out}");
    }
    // cameras 1 + 3 only, and no CG inputs (the fact is `none`).
    assert!(!out.contains("NDI cam2"), "{out}");
    assert!(!out.contains("\"input\": \"cg\""), "{out}");
    // issue 1487: no Janus jcfg is rendered any more (intercom v1.9.43 removed Janus).
    assert!(!out.contains("janus"), "{out}");
}

/// A value's safety must not depend on the caller's locale: a non-ASCII byte is refused under a
/// UTF-8 locale exactly as under C (setup runs under sudo, the tests under whatever CI sets).
#[test]
fn a_non_ascii_value_is_refused_in_every_locale() {
    for locale in ["C", "C.UTF-8"] {
        let d = TmpDir::new("locale");
        fixture_box(
            &d,
            "strih-snv",
            &[(
                "STRIH_CG_SENDER=SONGS-SNV (SP-program)",
                "STRIH_CG_SENDER=RESOLUME-\u{10c} (cg)",
            )],
        );
        let dir = d.path().to_string_lossy().into_owned();
        let (c, _o, err) = with_loader(
            &[("STRIH_BOXES_DIR", &dir), ("LC_ALL", locale)],
            "strih_box_load strih-snv",
        );
        assert_ne!(c, 0, "[{locale}] a non-ASCII value must refuse");
        assert!(err.contains("unsafe character"), "[{locale}] {err}");
    }
}

/// After a FAILED load nothing is served -- an accessor must not silently fall back to the default
/// box; and an inherited scalar STRIH_BOX_FACTS / STRIH_BOX_LOADED pair is not a load either.
#[test]
fn a_failed_load_is_never_papered_over_by_the_default_box() {
    let (c, out, err) = with_loader(
        &[],
        "strih_box_load strih-nowhere\nstrih_box_fact STRIH_HOSTNAME",
    );
    assert_ne!(
        c, 0,
        "an accessor after a failed load must refuse: out={out}"
    );
    assert!(out.is_empty(), "no fact after a failed load: {out}");
    assert!(err.contains("strih-nowhere"), "names the failed box: {err}");
    // an EMPTY box name is a failed load too -- never a silent fall back to the default.
    let (ce, oute, _e) = with_loader(&[], "strih_box_load ''\nstrih_box_fact STRIH_HOSTNAME");
    assert_ne!(
        ce, 0,
        "an accessor after an empty-name load must refuse: {oute}"
    );
    assert!(oute.is_empty(), "{oute}");
    let (c2, out2, err2) = with_loader(
        &[
            ("STRIH_BOX_LOADED", "strih-snv"),
            ("STRIH_BOX_FACTS", "junk"),
        ],
        "strih_box_fact STRIH_IP",
    );
    assert_eq!(
        c2, 0,
        "an inherited scalar is not a load -- load the default: {err2}"
    );
    assert_eq!(out2, strih_snv());
}

/// The explicit STRIH_LX_NTP_SERVER override must be a host too -- never a flag smuggled into the
/// dantesync ExecStart.
#[test]
fn the_ntp_server_override_must_be_a_host_name() {
    let (c, out, err) = with_loader(
        &[("STRIH_LX_NTP_SERVER", "--master")],
        &format!(
            ". \"{}\"\nstrih_lx_dantesync_client_args",
            root().join("scripts/lib/strih-provision.sh").display()
        ),
    );
    assert_ne!(c, 0, "a flag-shaped override must refuse: out={out}");
    assert!(out.is_empty(), "{out}");
    assert!(err.contains("STRIH_LX_NTP_SERVER"), "{err}");
}
