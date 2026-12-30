//! #833 -- the [0/8] projector-count preflight shells out to `wmctrl` on imag-nb over SSH; when
//! wmctrl is ABSENT (a freshly (re)provisioned box, #791), the remote command emits nothing, the
//! local `grep -c` reads 0, and recording-e2e.sh reported "Multiview=0 Program=0 -- stray
//! projector windows are accumulating" while BOTH projectors were in fact open and correct --
//! three wasted hardware-gate re-runs before the missing tool was suspected. Same class as #822
//! (a missing `readelf`/`nm` made a hot-swap report a false ABI mismatch), applied here to the
//! SSH-remote case. The [1/8] MV-divisor capability check (`nm -D -u ... | grep -c ...`) has the
//! identical shape with a different tool and is fixed the same way.
//!
//! These tests (a) source the REAL scripts/lib/imag-require-remote-tool.sh (never re-implement
//! the parser) and drive it with a stubbed PATH -- no ssh, no rig -- and (b) pin the structural
//! wiring into scripts/recording-e2e.sh and the provisioned package set in scripts/setup-imag.sh.

use std::fs;
use std::path::PathBuf;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn read(rel: &str) -> String {
    let p = manifest_dir().join(rel);
    let s = fs::read_to_string(&p).unwrap_or_else(|e| panic!("read {}: {e}", p.display()));
    if rel == SETUP {
        // issue 1357: setup-imag.sh's kiosk step (the openbox/lightdm/wmctrl install) moved VERBATIM
        // into the shared OBS-box baseline libs it sources and calls, so the imag provisioning text
        // is setup-imag.sh PLUS those libs.
        return format!(
            "{s}\n{}\n{}",
            read("scripts/lib/obs-box-baseline.sh"),
            read("scripts/lib/obs-box-kiosk.sh")
        );
    }
    s
}

const SETUP: &str = "scripts/setup-imag.sh";

// ---------------------------------------------------------------------------------------------
// 4. setup-imag.sh -- wmctrl joins the provisioned package set (a fresh imag box must have it)
// ---------------------------------------------------------------------------------------------

#[test]
fn setup_imag_installs_wmctrl_833() {
    let body = read(SETUP);
    assert!(
        body.lines()
            .any(|l| { l.contains("apt-get install") && l.contains("wmctrl") }),
        "{SETUP} (#833) must `apt-get install` wmctrl -- the replacement imag notebook lacked it \
         precisely because it was newly provisioned, and the #756 projector-count preflight \
         depends on it being present"
    );
}
