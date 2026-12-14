//! The `mediabox-status` binary: parse the flags, log the configuration, serve the API until SIGTERM.

use clap::Parser;
use mediabox_status::http::{router, AppState};
use mediabox_status::{Config, DEFAULT_IDENTITY, DEFAULT_LISTEN, DEFAULT_MANIFEST};
use std::io::Write;
use std::net::SocketAddr;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};
use tokio::signal::unix::{signal, Signal, SignalKind};

#[derive(Parser, Debug)]
#[command(
    version,
    about = "The machine service of a media box (rig-service contract v2, issue 1602)"
)]
struct Args {
    /// Address to serve on (port 0 = any free port; the bound address is printed on stdout).
    #[arg(long, default_value = DEFAULT_LISTEN)]
    listen: SocketAddr,
    /// The services manifest written by setup (scripts/mediabox_manifest.py).
    #[arg(long, default_value = DEFAULT_MANIFEST)]
    manifest: PathBuf,
    /// The machine identity file ({name, venue, addresses}, written by setup).
    #[arg(long, default_value = DEFAULT_IDENTITY)]
    identity: PathBuf,
    /// The filesystem root a user unit (passwd, its unit files, its cgroup) is read under: `/` on a
    /// box; the integration tests' fake root.
    #[arg(long, env = "MEDIABOX_FS_ROOT", default_value = "/")]
    fs_root: PathBuf,
}

/// Wait for SIGINT or SIGTERM. The handlers are installed by the CALLER before the agent says it is
/// listening: a signal that arrives before the server polls this future still stops it gracefully,
/// never through the default action (killed by the signal).
async fn shutdown_signal(mut int: Signal, mut term: Signal) {
    tokio::select! {
        _ = int.recv() => tracing::info!("SIGINT: stopping"),
        _ = term.recv() => tracing::info!("SIGTERM: stopping"),
    }
}

#[tokio::main]
async fn main() -> std::process::ExitCode {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| tracing_subscriber::EnvFilter::new("info")),
        )
        .with_writer(std::io::stderr)
        .with_ansi(false)
        .init();
    let args = Args::parse();
    let started = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    let run_id: Arc<str> = format!("{started:x}-{:x}", std::process::id()).into();
    let cfg = Config {
        manifest_path: args.manifest,
        identity_path: args.identity,
        fs_root: args.fs_root,
    };
    tracing::info!(
        version = mediabox_status::version::SELF_VERSION,
        run_id = %run_id,
        listen = %args.listen,
        manifest = %cfg.manifest_path.display(),
        identity = %cfg.identity_path.display(),
        fs_root = %cfg.fs_root.display(),
        "mediabox-status starting"
    );
    let (int, term) = match (
        signal(SignalKind::interrupt()),
        signal(SignalKind::terminate()),
    ) {
        (Ok(i), Ok(t)) => (i, t),
        (Err(e), _) | (_, Err(e)) => {
            tracing::error!(error = %e, "cannot install the SIGINT / SIGTERM handlers");
            return std::process::ExitCode::FAILURE;
        }
    };
    let listener = match tokio::net::TcpListener::bind(args.listen).await {
        Ok(l) => l,
        Err(e) => {
            tracing::error!(listen = %args.listen, error = %e, "cannot bind");
            return std::process::ExitCode::FAILURE;
        }
    };
    let bound = match listener.local_addr() {
        Ok(a) => a,
        Err(e) => {
            tracing::error!(error = %e, "cannot read the bound address");
            return std::process::ExitCode::FAILURE;
        }
    };
    // The one stdout line: the bound address (the integration tests start the agent on port 0).
    println!("mediabox-status listening on {bound}");
    if let Err(e) = std::io::stdout().flush() {
        tracing::warn!(error = %e, "cannot flush stdout");
    }
    tracing::info!(%bound, "serving");
    let state = AppState::new(cfg, run_id);
    let app = router(state).into_make_service_with_connect_info::<SocketAddr>();
    let served = axum::serve(listener, app)
        .with_graceful_shutdown(shutdown_signal(int, term))
        .await;
    tracing::info!("stopped");
    // Exit here, not by returning: dropping the runtime would wait for a blocking read still hung
    // on its file (crate::userunit on a hung filesystem), and the stop would never end.
    match served {
        Ok(()) => std::process::exit(0),
        Err(e) => {
            tracing::error!(error = %e, "server failed");
            std::process::exit(1)
        }
    }
}
