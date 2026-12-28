//! Static-anchor wiring tests for the strih-snv intercom hub provisioning (issue 1345 M1).
//!
//! The hub's systemd unit + routing TOML are installed by `setup-strih.sh`, which also STARTS a
//! stopped hub on the strih role (issue 1418: the interkom runs on it since the M4 cut-over) and never
//! restarts a running one. `verify-strih.sh` FAILs an inactive hub on the strih role and only reports
//! it on the stream role. These tests pin that wiring textually (same `read + .contains` convention as
//! `tests/strih_provision_pure_functions.rs`), so a silent removal, a restart or an ungated start
//! surfaces on CI. Std-only — runs in the appliance `test` job (Tier-0 #557: CI is the first run).

use std::path::PathBuf;

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn read(rel: &str) -> String {
    let p = root().join(rel);
    std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("read {}: {e}", p.display()))
}

#[test]
fn setup_strih_installs_the_unit_and_toml_enable_only() {
    let s = read("scripts/setup-strih.sh");
    assert!(
        s.contains("/etc/systemd/system/intercom-hub.service"),
        "setup-strih must install the intercom-hub systemd unit"
    );
    assert!(
        s.contains("/etc/intercom-hub/intercom.toml"),
        "setup-strih must install the generated routing TOML"
    );
    assert!(
        s.contains("systemctl enable intercom-hub"),
        "setup-strih must ENABLE the intercom-hub unit"
    );
    // issue 1418: a STOPPED hub is started on the strih role only (behind the 13-hub-live gate and an
    // is-active check). Issue 1485: a RUNNING hub is try-restarted only when its install changed, through
    // the lib (strih_intercom_hub_restart_if_changed, tests/python/test_strih_hub_restart_on_change_1485.py);
    // setup-strih itself never runs a plain restart.
    let gate = s
        .find("if WHY=\"$(obs_box_step_applies 13-hub-live)\"")
        .expect("the hub start is gated on the strih role");
    let active = s
        .find("systemctl is-active --quiet intercom-hub")
        .expect("the hub start checks is-active first");
    let start = s
        .find("systemctl start intercom-hub")
        .expect("setup-strih starts a stopped hub on the strih role");
    assert!(
        gate < active && active < start,
        "gate -> is-active -> start, in that order"
    );
    // The unit's LoadCredential needs the room secret step 14 writes: start only after it.
    let step14 = s.find("step 14 ").expect("step 14");
    assert!(
        step14 < start,
        "the hub starts after step 14 wrote its room secret"
    );
    assert!(
        !s.contains("systemctl restart intercom-hub"),
        "setup-strih never runs a plain restart of the hub (a changed install is try-restarted by the lib)"
    );
    assert!(
        s.contains("TOTAL_STEPS=17"),
        "setup-strih TOTAL_STEPS must be bumped for the intercom + issue-1317 perf/companion steps"
    );
}

/// Issue 1487: intercom v1.9.43 removed Janus. Step 14 no longer installs it: it calls the removal
/// lib on every role, and nothing in setup-strih installs, enables or seeds Janus any more.
#[test]
fn setup_strih_removes_janus_on_every_role_1487() {
    let s = read("scripts/setup-strih.sh");
    let a = s.find("step 14 \"").expect("setup-strih step 14");
    let b = s[a..].find("\nstep ").map(|i| a + i).unwrap_or(s.len());
    let step = &s[a..b];
    assert!(
        step.contains("strih_janus_remove || fail"),
        "step 14 runs the Janus removal and fails loud: {step}"
    );
    assert!(
        !step.contains("obs_box_step_applies 14"),
        "the removal runs on every role, never role-gated"
    );
    for gone in [
        "apt-get install -y janus",
        "systemctl enable janus",
        "openssl rand -hex 16",
        "janus.plugin.audiobridge.jcfg",
        "strih_intercom_hub_cred_dropin_apply",
    ] {
        assert!(
            !s.contains(gone),
            "setup-strih must not carry `{gone}` any more"
        );
    }
}

/// Issue 1487: the pinned v1.9.43 unit loads no Janus room credential any more (the hub has no Janus
/// leg); it keeps DynamicUser=yes as its standalone default.
#[test]
fn systemd_unit_loads_no_janus_credential_and_keeps_dynamicuser_1487() {
    let unit = read("tests/fixtures/intercom_pinned/intercom-hub.service");
    assert!(
        !unit.contains("janus-room.secret"),
        "the v1.9.43 unit must not load the Janus room secret"
    );
    assert!(
        unit.contains("DynamicUser=yes"),
        "the unit keeps DynamicUser=yes (the step-12 drop-in runs it as the operator)"
    );
}

/// Issue 1401 (design 5980775411): the hub's block loop runs on one thread, "hub-mix", at
/// SCHED_FIFO 10. The unit that strih-snv runs (the base unit plus the step-12 local-audio drop-in)
/// must let it: `LimitRTPRIO=10` in the base unit's `[Service]`, and the drop-in neither lowers nor
/// forbids it.
#[test]
fn the_real_hub_unit_lets_the_hub_mix_thread_run_sched_fifo_10() {
    let unit = read("tests/fixtures/intercom_pinned/intercom-hub.service");
    let service = unit
        .split("[Service]")
        .nth(1)
        .and_then(|s| s.split("[Install]").next())
        .expect("the unit has a [Service] section");
    assert!(
        service.lines().any(|l| l.trim() == "LimitRTPRIO=10"),
        "the base unit's [Service] must grant LimitRTPRIO=10"
    );
    assert!(!unit.contains("RestrictRealtime=yes"));
    let lib = read("scripts/lib/strih-provision.sh");
    let start = lib
        .find("strih_intercom_audio_dropin() {")
        .expect("the step-12 drop-in renderer");
    let body = &lib[start..];
    let dropin = &body[..body.find("\nDROPIN\n").expect("its heredoc end")];
    assert!(
        !dropin.contains("LimitRTPRIO") && !dropin.contains("RestrictRealtime"),
        "the local-audio drop-in must leave the realtime grant alone"
    );
}

/// Issue 1401, design 6265012279: the hub locks its memory and is never the OOM victim. The base
/// unit grants both (`LimitMEMLOCK=infinity`, `OOMScoreAdjust=-900`), and no drop-in a provisioning
/// lib writes (the step-12 local audio, the NDI discovery, the
/// public tunnel) may lower or reset either.
#[test]
fn the_real_hub_unit_grants_the_memory_lock_and_no_dropin_takes_it_back() {
    let unit = read("tests/fixtures/intercom_pinned/intercom-hub.service");
    let service = unit
        .split("[Service]")
        .nth(1)
        .and_then(|s| s.split("[Install]").next())
        .expect("the unit has a [Service] section");
    for line in ["LimitMEMLOCK=infinity", "OOMScoreAdjust=-900"] {
        assert!(
            service.lines().any(|l| l.trim() == line),
            "the base unit's [Service] must carry {line}"
        );
    }
    let libs = std::fs::read_dir(root().join("scripts/lib")).expect("scripts/lib");
    let mut paths: Vec<PathBuf> = libs.map(|e| e.expect("a lib entry").path()).collect();
    // setup-strih.sh writes the hub's drop-ins (step 12 / 13 / 4b), so it is scanned too.
    paths.push(root().join("scripts/setup-strih.sh"));
    for path in paths {
        if path.extension().and_then(|e| e.to_str()) != Some("sh") {
            continue;
        }
        let text = std::fs::read_to_string(&path).expect("read a lib");
        // A drop-in directive starts its line; a grade message naming the key does not. An unlimited
        // lock takes nothing back: the memory guard gives it to the user's services (issue 1706).
        for key in ["LimitMEMLOCK=", "OOMScoreAdjust="] {
            assert!(
                !text
                    .lines()
                    .map(str::trim)
                    .any(|l| l.starts_with(key) && l != "LimitMEMLOCK=infinity"),
                "{} must leave the hub's {key} alone",
                path.display()
            );
        }
    }
}

/// Issue 1487: verify item 17 FAILs any Janus left on the box (its report-only notes are gone).
#[test]
fn verify_strih_grades_janus_absent_1487() {
    let v = read("scripts/verify-strih.sh");
    let a = v.find("# 17) Janus ABSENT").expect("verify-strih item 17");
    let b = v[a..].find("# 19)").map(|i| a + i).expect("item 19");
    assert!(v[a..b].contains("strih_janus_absent_grade"));
    for gone in [
        "janus.service (enabled=",
        "strih_janus_room_jcfg_ok",
        "strih_janus_ice_grade",
        "strih_intercom_hub_cred_grade",
    ] {
        assert!(
            !v.contains(gone),
            "verify-strih must not carry `{gone}` any more"
        );
    }
}

#[test]
fn verify_strih_grades_the_unit_by_role() {
    let v = read("scripts/verify-strih.sh");
    let a = v
        .find("# 16) intercom hub unit")
        .expect("verify-strih item 16");
    let b = v[a..].find("# 17)").map(|i| a + i).expect("item 17");
    let item = &v[a..b];
    // issue 1418: the strih role FAILs an inactive / disabled / missing hub (the interkom runs on it) ...
    assert!(
        item.contains("obs_box_step_applies 13-hub-live"),
        "item 16 grades the hub by the 13-hub-live role gate: {item}"
    );
    assert!(
        item.contains("bad \"intercom-hub.service enabled=")
            && item.contains("bad \"intercom-hub.service not installed"),
        "an inactive or missing hub is a FAIL on the strih role: {item}"
    );
    // ... and the stream role keeps the report-only NOTE.
    let idx = item
        .find("intercom-hub.service installed")
        .expect("the stream-role NOTE line");
    assert!(
        item[idx.saturating_sub(200)..idx].contains("note "),
        "the stream role's hub line is a NOTE: {item}"
    );
    assert!(!item.contains("M4"), "no stale M4 wording: {item}");
}

/// Issue 1487: the hub is built, tested and released by the intercom repo.
#[test]
fn ci_no_longer_builds_the_hub() {
    let ci = read(".github/workflows/ci.yml");
    assert!(!ci.contains("intercom-hub"), "the hub leaves camera-box CI");
    assert!(!ci.contains("intercom-web-e2e"), "the PWA E2E leaves too");
}

/// Issue 1487: `StateDirectory=` in the released unit keeps the hub's Dante state; systemd creates it
/// owned by the unit's user, so the operator drop-in (DynamicUser=no + User=) must keep both keys.
#[test]
fn the_released_unit_keeps_its_state_directory_under_the_operator_dropin() {
    let unit = read("tests/fixtures/intercom_pinned/intercom-hub.service");
    assert!(unit.contains("StateDirectory=intercom-hub"));
    assert!(read("scripts/lib/strih-provision.sh").contains("DynamicUser=no\nUser=${user}"));
    let purge = read("scripts/lib/strih-pipewire-purge.sh");
    assert!(
        purge.contains("DynamicUser=no"),
        "the no-PipeWire render too"
    );
}

#[test]
fn systemd_unit_runs_the_binary_against_the_installed_toml() {
    let unit = read("tests/fixtures/intercom_pinned/intercom-hub.service");
    assert!(
        unit.contains(
            "ExecStart=/usr/local/bin/intercom-hub --config /etc/intercom-hub/intercom.toml"
        ),
        "the unit must run the hub binary against the installed matrix"
    );
    assert!(
        unit.contains("Restart=on-failure"),
        "the unit must restart on failure"
    );
    assert!(unit.contains("Type=simple"), "the unit must be Type=simple");
}
