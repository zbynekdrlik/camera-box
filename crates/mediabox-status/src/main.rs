//! The `mediabox-status` binary: parse the flags, log the configuration, serve the API until SIGTERM.

use clap::Parser;
use mediabox_status::http::{router, AppState};
use mediabox_status::{
    Config, DEFAULT_LISTEN, DEFAULT_MANIFEST, DEFAULT_SYSTEM_CONTROL_DIR, DEFAULT_TOKEN_FILE,
};
use std::io::Write;
use std::net::SocketAddr;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Parser, Debug)]
#[command(
    version,
    about = "Media-box status + service switch agent (issue 1602)"
)]
struct Args {
    /// Address to serve on (port 0 = any free port; the bound address is printed on stdout).
    #[arg(long, default_value = DEFAULT_LISTEN)]
    listen: SocketAddr,
    /// The services manifest written by setup (scripts/mediabox_manifest.py).
    #[arg(long, default_value = DEFAULT_MANIFEST)]
    manifest: PathBuf,
    /// The root-only file holding the rig's switch token.
    #[arg(long, default_value = DEFAULT_TOKEN_FILE)]
    token_file: PathBuf,
    /// The system manager's control directory (where an off switch writes its mask link).
    #[arg(long, default_value = DEFAULT_SYSTEM_CONTROL_DIR)]
    system_control_dir: PathBuf,
}

async fn shutdown_signal() {
    let ctrl_c = async {
        if let Err(e) = tokio::signal::ctrl_c().await {
            tracing::error!(error = %e, "cannot listen for SIGINT");
            std::future::pending::<()>().await;
        }
    };
    let term = async {
        match tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
            Ok(mut s) => {
                s.recv().await;
            }
            Err(e) => {
                tracing::error!(error = %e, "cannot listen for SIGTERM");
                std::future::pending::<()>().await;
            }
        }
    };
    tokio::select! {
        _ = ctrl_c => tracing::info!("SIGINT: stopping"),
        _ = term => tracing::info!("SIGTERM: stopping"),
    }
}

#[tokio::main]
async fn main() -> std::process::ExitCode {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| {
                tracing_subscriber::EnvFilter::new("info,mediabox_status=debug")
            }),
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
        token_path: args.token_file,
        system_control_dir: args.system_control_dir,
    };
    tracing::info!(
        version = mediabox_status::version::SELF_VERSION,
        run_id = %run_id,
        listen = %args.listen,
        manifest = %cfg.manifest_path.display(),
        token_file = %cfg.token_path.display(),
        system_control_dir = %cfg.system_control_dir.display(),
        "mediabox-status starting"
    );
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
    let change = Arc::new(tokio::sync::Mutex::new(()));
    let state = AppState {
        cfg: Arc::new(cfg),
        change: change.clone(),
        run_id,
    };
    let app = router(state).into_make_service_with_connect_info::<SocketAddr>();
    let served = axum::serve(listener, app)
        .with_graceful_shutdown(shutdown_signal())
        .await;
    // A switch runs in its own task (its caller may have hung up, so no request is left for the
    // graceful shutdown to wait on). Exiting now would cancel it, possibly inside an open rw window:
    // wait until it holds the change lock no more.
    if change.try_lock().is_err() {
        tracing::warn!("stopping: a service switch is still running, waiting for it to finish");
    }
    drop(change.lock().await);
    tracing::info!("stopped");
    match served {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(e) => {
            tracing::error!(error = %e, "server failed");
            std::process::ExitCode::FAILURE
        }
    }
}
