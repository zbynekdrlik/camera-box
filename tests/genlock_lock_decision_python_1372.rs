//! The fleet watchdog's media-clock window (`scripts/genlock_lock_decision.py`) against vstack's Rust authority
//! (issue 1372 part D). The C twin is held to the same authority in the obs repository since issue 1599.

use camera_box::genlock_lock_state::{
    media_clock_window, GENLOCK_MEDIA_CLOCK_BAND_US, GENLOCK_MEDIA_CLOCK_MAX_GAP_MS,
    GENLOCK_MEDIA_CLOCK_WINDOW_S,
};
use std::fs;
use std::path::PathBuf;
use std::process::Command;

#[test]
fn the_python_media_clock_window_matches_the_rust_authority_1372_part_d() {
    let (win, gap) = (GENLOCK_MEDIA_CLOCK_WINDOW_S, GENLOCK_MEDIA_CLOCK_MAX_GAP_MS);
    let dir = PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join("genlock_lock_decision_python_1372");
    fs::create_dir_all(&dir).expect("create the work directory");
    let mut diffs = Vec::new();

    // Window vectors `((t_ms, offset_us) samples, window_s, max_gap_ms)`: the pre-part-A stream rate at
    // 1 Hz, the real dantesync step shapes (a locked master's 1460 µs, a client's 600 µs, a not-locked
    // master's 250 µs, the −146 µs seen on win-resolume) alone and on the rate, a late tick carrying a
    // step, wobble, a gap, jittered ticks, odd/even counts, a non-increasing time, 0/1 samples, a
    // non-positive window, and the i64 extremes the saturating arithmetic must agree on.
    let at_1hz = |n: i64, f: &dyn Fn(i64) -> i64| -> Vec<(i64, i64)> {
        (0..=n).map(|i| (i * 1000, f(i))).collect()
    };
    let mut late = at_1hz(600, &|i| i * 27 / 2);
    for (k, s) in late.iter_mut().enumerate().skip(300) {
        s.0 += 500;
        s.1 += 520 + if k >= 450 { 520 } else { 0 };
    }
    let jittered: Vec<(i64, i64)> = (0..=600i64)
        .map(|i| (i * 1000 + (i * 7919) % 97 - 48, i * 20 + (i * 31) % 41 - 20))
        .collect();
    /// `((t_ms, offset_us) samples, window_s, max_gap_ms)`.
    type Window = (Vec<(i64, i64)>, i64, i64);
    let windows: Vec<Window> = vec![
        (at_1hz(600, &|i| i * 27 / 2), win, gap),
        (at_1hz(600, &|i| (i / 60) * 1460), win, gap),
        (at_1hz(600, &|i| (i / 30) * 600), win, gap),
        (at_1hz(600, &|i| (i / 25) * 250), win, gap),
        (at_1hz(600, &|i| (i / 20) * -146), win, gap),
        (at_1hz(600, &|i| i * 27 / 2 + (i / 60) * 1460), win, gap),
        (late, win, gap),
        (at_1hz(600, &|i| (i * 7919) % 81 - 40), win, gap),
        (
            vec![(0, 0), (1000, 20), (121_000, -14_000), (122_000, -13_980)],
            win,
            gap,
        ),
        (jittered, win, gap),
        (at_1hz(3, &|i| -20 * i), win, gap),
        (vec![(0, 0), (1000, 10), (2000, 30)], win, gap),
        (vec![(0, 0), (3, -1), (6, -1)], win, gap),
        (vec![(0, 0), (3, 1), (6, 3)], win, gap),
        (at_1hz(600, &|i| (i * 9 / 20) * 20), win, gap),
        (at_1hz(600, &|i| (i * 9 / 20) * 40), win, gap),
        (
            (0..=300i64)
                .map(|i| (i * 1000, 0))
                .chain((1..=60i64).map(|k| (300_000 + k * 4000, 60 * k)))
                .collect(),
            win,
            gap,
        ),
        (
            (0..=3000i64)
                .map(|i| (i * 16, i * 16 * 20 / 1000))
                .collect(),
            win,
            gap,
        ),
        (
            vec![
                (0, 0),
                (1000, 0),
                (2000, 0),
                (3000, 0),
                (4000, 0),
                (5000, 0),
                (6000, 100),
            ],
            win,
            gap,
        ),
        (vec![(1000, 0), (1000, 50), (500, 70)], win, gap),
        (vec![(0, 7)], win, gap),
        (vec![], win, gap),
        (vec![(0, 0), (1000, 5)], 0, gap),
        (vec![(0, 0), (1000, 5)], -3, gap),
        (vec![(0, i64::MIN), (1, i64::MAX)], i64::MAX, i64::MAX),
        (
            vec![(0, 0), (1, i64::MIN), (2, i64::MAX)],
            i64::MAX,
            i64::MAX,
        ),
        (
            vec![(i64::MAX - 1, 0), (i64::MAX, 3), (i64::MIN, 4)],
            win,
            i64::MAX,
        ),
    ];
    // Every window runs against several step bands: the production one, exact (0), none kept (-1), a
    // wide one and all-inclusive.
    let bands = [GENLOCK_MEDIA_CLOCK_BAND_US, 0, -1, 1000, i64::MAX];
    let runs: Vec<(&Window, i64)> = windows
        .iter()
        .flat_map(|w| bands.iter().map(move |b| (w, *b)))
        .collect();
    // The python mirror (scripts/genlock_lock_decision.py, the fleet watchdog's decision module) gets
    // the same real-range runs: python ints never saturate, so the i64-extreme vectors stay C/Rust only.
    let real = |v: i64| v.unsigned_abs() < 1_000_000_000_000;
    let py_runs: Vec<(&Window, i64)> = runs
        .iter()
        .copied()
        .filter(|((w, ws, g), band)| {
            w.iter().all(|(t, o)| real(*t) && real(*o))
                && real(*ws)
                && real(*g)
                && (real(*band) || *band == i64::MAX)
        })
        .collect();
    let py_in: Vec<String> = py_runs
        .iter()
        .map(|((w, ws, g), band)| {
            let pts: Vec<String> = w.iter().map(|(t, o)| format!("[{t},{o}]")).collect();
            format!("[[{}],{ws},{g},{band}]", pts.join(","))
        })
        .collect();
    let py_file = dir.join("media_py_runs.json");
    fs::write(&py_file, format!("[{}]", py_in.join(","))).expect("write the python runs");
    let py = Command::new("python3")
        .arg("-c")
        .arg(
            "import json, sys; sys.path.insert(0, sys.argv[1]); import genlock_lock_decision as d\n\
             for w, ws, g, b in json.load(open(sys.argv[2])):\n\
             \x20   print(*d.media_clock_window([tuple(x) for x in w], ws, g, b))",
        )
        .arg(concat!(env!("CARGO_MANIFEST_DIR"), "/scripts"))
        .arg(&py_file)
        .output()
        .unwrap_or_else(|e| {
            panic!("issue 1372 part D: could not run python3 ({e}); the python mirror of the media-clock term must be checked, never skipped")
        });
    assert!(
        py.status.success(),
        "issue 1372 part D: the python mirror run failed: {}",
        String::from_utf8_lossy(&py.stderr)
    );
    let py_out: Vec<Vec<i64>> = String::from_utf8(py.stdout)
        .expect("python stdout is utf-8")
        .lines()
        .map(|l| {
            l.split_whitespace()
                .map(|x| x.parse().expect("an int"))
                .collect()
        })
        .collect();
    assert_eq!(
        py_out.len(),
        py_runs.len(),
        "issue 1372 part D: python line count"
    );
    assert!(
        py_runs.len() > 100,
        "issue 1372 part D: too few real-range runs reach the python mirror"
    );
    for (((w, ws, g), band), pv) in py_runs.iter().zip(&py_out) {
        let rv = media_clock_window(w, *ws, *g, *band);
        if pv[..] != [rv.drift_us, rv.counted_ms] {
            diffs.push(format!(
                "  PYTHON window len={} first={:?} window_s={ws} gap={g} band={band} -> python {pv:?}, Rust {rv:?}",
                w.len(),
                w.first()
            ));
        }
    }
    assert!(
        diffs.is_empty(),
        "issue 1372 part D: scripts/genlock_lock_decision.py DIVERGED from the Rust authority:\n{}",
        diffs.join("\n")
    );
}
