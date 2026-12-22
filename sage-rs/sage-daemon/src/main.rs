mod activity;
mod body;
mod conversations;
mod ollama;
mod consciousness;
mod federation;
mod output_stream;

use std::sync::Arc;
use std::time::Instant;

use axum::{
    extract::State,
    http::StatusCode,
    response::{Html, sse::{Event, Sse}},
    routing::{get, post},
    Json, Router,
};
use futures_util::stream::Stream;
use serde::{Deserialize, Serialize};
use tokio::sync::Mutex;
use tracing::info;

use sage_lib::experience::buffer::ExperienceBuffer;
use sage_lib::federation::fleet::FleetRegistry;
use sage_lib::federation::peer_trust::PeerTrustTracker;
use sage_lib::metabolic::controller::{CycleData, MetabolicController, MetabolicState};
use sage_lib::snarc::arousal::ArousalDetector;
use sage_lib::snarc::conflict::ConflictDetector;
use sage_lib::snarc::novelty::NoveltyDetector;
use sage_lib::snarc::reward::RewardEstimator;
use sage_lib::snarc::surprise::SurpriseDetector;
use sage_lib::snarc::temporal;

use crate::consciousness::{ConsciousnessHandle, ConsciousnessLoop};
use crate::federation::client::PeerClient;
use crate::federation::monitor::PeerMonitor;
use crate::ollama::client::{ChatMessage, OllamaClient};

struct AppState {
    surprise: Mutex<SurpriseDetector>,
    novelty: Mutex<NoveltyDetector>,
    arousal: Mutex<ArousalDetector>,
    reward: Mutex<RewardEstimator>,
    conflict: Mutex<ConflictDetector>,
    /// NOT the being's metabolism. This controller exists only for the `POST /metabolic`
    /// probe, which lets a caller step a controller by hand. The being's real one lives in
    /// the consciousness loop and is read through `loop_state` (SAGE #111): until 2026-09-17
    /// `/status` read THIS one, so it answered `total_cycles: 0, atp 100%` on every machine
    /// while the loop ran at 1.6M cycles and ATP 36%.
    probe_metabolic: Mutex<MetabolicController>,
    /// What the consciousness loop publishes about itself. The loop is the only writer.
    loop_state: Arc<Mutex<consciousness::LoopSnapshot>>,
    /// What the being is doing, as reported (SAGE #291). This, not the ATP controller, is
    /// what `/status`, `/health` and the dashboard show as its state.
    activity: activity::SharedActivity,
    /// The machine body, sampled on a cadence by `body::run` and served at `GET /body`.
    body: body::SharedBody,
    consciousness: ConsciousnessHandle,
    ollama: OllamaClient,
    fleet: Option<FleetRegistry>,
    peer_client: Option<PeerClient>,
    peer_states: Option<Arc<Mutex<std::collections::HashMap<String, federation::monitor::PeerState>>>>,
    started: Instant,
    model: String,
    machine: String,
    chat_history_file: std::path::PathBuf,
    images_dir: std::path::PathBuf,
    // The BEING on this machine: its home (where its conversations live) and the name it
    // speaks under. Distinct from `machine`/`model`, deliberately — the being's identity
    // survived a whole-model transplant on Legion, so its home is configured rather than
    // derived from whatever weights happen to be loaded today.
    being: String,
    being_instance: std::path::PathBuf,
    root: std::path::PathBuf,
}

// --- Request/Response types ---

#[derive(Serialize)]
struct HealthResponse {
    status: &'static str,
    uptime_secs: f64,
    version: &'static str,
    /// Which build is answering (SAGE #111 finding 6).
    build: &'static str,
    port: u16,
    /// The model this daemon is CONFIGURED to use (SAGE_MODEL).
    model: String,
    /// What Ollama actually has loaded right now (/api/ps), embedding models included; None when
    /// Ollama could not be asked. dp 2026-10-13: the console still said 2B after the being moved to
    /// the 4B -- it showed the daemon's configuration, not what was running.
    loaded_models: Option<Vec<String>>,
    /// Whether the configured model is among them (None when that is unknown).
    model_loaded: Option<bool>,
    /// The context window this daemon asks for (SAGE_NUM_CTX), or None for Ollama's default.
    num_ctx: Option<u32>,
    ollama_available: bool,
    consciousness_loop: bool,
    // THE FIELDS A PEER'S MONITOR ALREADY PARSES (SAGE #111 finding 4). `federation::monitor`
    // reads `metabolic_state`, `atp_level` and `cycle_count` out of this response; none of
    // them existed, and because every field there is `Option` + serde default the parse
    // succeeded anyway — so a reachable peer went green carrying nothing at all.
    metabolic_state: Option<String>,
    atp_level: Option<f64>,
    /// No longer populated (SAGE #295): it carried the loop's 100 ms tick count (uptime x 10),
    /// which a peer read as work done. Kept as a field so an older monitor still parses.
    cycle_count: Option<u64>,
    /// Beats that reported their end since this daemon started, from the heartbeat's reports.
    beats_completed: u64,
}

#[derive(Serialize)]
struct StatusResponse {
    daemon: &'static str,
    sprint: &'static str,
    snarc_detectors: Vec<&'static str>,
    half_lives: Vec<(&'static str, f64)>,
    /// What the being is doing: wake | wrap-up | dream | rest (| crisis, if something real
    /// ever reports one). The activity indicator, set only by reports of real activity
    /// (SAGE #291). Until #291 this was a 10-second ATP oscillator.
    metabolic_state: String,
    /// Unix seconds when the displayed state began, and how long ago that was.
    metabolic_since: u64,
    metabolic_age_secs: u64,
    /// Who set it: "heartbeat:reflect", "consolidation", "daemon:generate", "startup", or
    /// "stale:<source>" when a report went unrefreshed past its bound and decayed to rest.
    metabolic_source: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    metabolic_beat_id: Option<String>,
    metabolic_decayed: bool,
    /// The INTERNAL ATP controller's number: a free-running oscillator the loop ticks every
    /// 100 ms, kept for the shadow-metabolism experiment. It is not the being's energy and
    /// not what `metabolic_state` shows (SAGE #291).
    atp_percentage: f64,
    /// The consciousness loop's 100 ms ticks (uptime x 10). Was `total_cycles` (SAGE #295); it
    /// counts nothing the being did. Beats are `beats`.
    loop_ticks: u64,
    /// Real counts, from the heartbeat's activity reports (SAGE #295): beats completed since
    /// the daemon started, the beat running now (its phase and phase reports), and how long
    /// since the last beat ended.
    beats: activity::BeatsView,
    model: String,
    fleet_size: usize,
    /// Derived from the publish age, not asserted (SAGE #111): it was a hard-coded `true`.
    consciousness_loop: bool,
    messages_processed: u64,
    experiences_recorded: u64,
    /// The SNARC of the last input the being FELT; `null` until one arrives.
    salience: Option<sage_lib::consciousness::observation::SalienceScore>,
    /// Whose stream that salience belongs to: "dp", the seat, "cortex", a peer.
    salience_source: Option<String>,
    /// Inputs felt without being answered here — sensor moments and governed turns.
    observations_felt: u64,
    /// Seconds since the loop last published. `null` = it never has.
    loop_published_age_secs: Option<u64>,
    /// Which build answered. Was `version: "0.1.0"` and a frozen sprint label.
    build: &'static str,
}

#[derive(Deserialize)]
struct SnarcRequest {
    observation: f64,
    sensor_id: Option<String>,
}

#[derive(Serialize)]
struct SnarcResponse {
    surprise: f64,
    novelty: f64,
    arousal: f64,
    reward: f64,
    sensor_id: String,
}

#[derive(Deserialize)]
struct MetabolicCycleRequest {
    max_salience: Option<f64>,
    crisis_detected: Option<bool>,
}

#[derive(Serialize)]
struct MetabolicResponse {
    state: &'static str,
    atp_current: f64,
    atp_percentage: f64,
    total_cycles: u64,
    transitions: usize,
}

#[derive(Deserialize)]
struct ChatRequest {
    message: String,
    #[serde(default)]
    system: Option<String>,
    #[serde(default)]
    conversation: Option<Vec<ChatMessage>>,
    // Cortex-supplied blended perceptual salience [0,1]. When present it drives the being's
    // metabolic response + experience gate instead of the word-count proxy derived from the text.
    #[serde(default)]
    salience: Option<f64>,
    // Cortex-supplied cross-modal coherence [0,1]. When present it becomes the being's reward
    // (valence) axis instead of the word-count proxy — coherence-as-reward (H1).
    #[serde(default)]
    coherence: Option<f64>,
    // Which stream this arrived on. Each source carries its own SNARC history, so the
    // cortex's 4 Hz chatter and a person's occasional words habituate on separate curves
    // instead of one collapsing the other. Defaults to the transport, which is honest about
    // knowing nothing more.
    #[serde(default)]
    source: Option<String>,
}

#[derive(Serialize)]
struct ChatResponse {
    response: String,
    model: String,
    metabolic_state: String,
    atp_percentage: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    salience: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    tick: Option<u64>,
}

#[derive(Deserialize)]
struct StreamRequest {
    message: String,
    #[serde(default)]
    system: Option<String>,
}

#[derive(Serialize)]
struct PeerInfo {
    name: String,
    gateway_url: String,
    pool: String,
    model: String,
    device: String,
    hardware: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    online: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    latency_ms: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    metabolic_state: Option<String>,
}

#[derive(Serialize)]
struct PeersResponse {
    self_machine: String,
    peers: Vec<PeerInfo>,
    fleet_version: u32,
}

#[derive(Deserialize)]
struct DelegateRequest {
    target: String,
    message: String,
    #[serde(default)]
    conversation_id: Option<String>,
}

#[derive(Serialize)]
struct DelegateResponse {
    success: bool,
    target: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    response: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    metabolic_state: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    latency_ms: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    error: Option<String>,
}

async fn dashboard() -> Html<&'static str> {
    Html(include_str!("dashboard.html"))
}

const DEFAULT_PORT: u16 = 8760;

/// The listening port: `SAGE_PORT` when set to a valid port, else 8760. The launchers
/// already export SAGE_PORT (cbp_raising.sh) and the daemon ignored it, which also made a
/// real-daemon test impossible on a machine whose live daemon holds 8760.
fn port() -> u16 {
    std::env::var("SAGE_PORT").ok().and_then(|v| v.parse().ok()).filter(|p| *p != 0)
        .unwrap_or(DEFAULT_PORT)
}

// Path + identity resolution (Sprint 7: per-machine via env vars).
//
// Defaults: SAGE_MACHINE=sprout (keeps Sprout's existing deploy working without
// env change). All other machines set SAGE_MACHINE + SAGE_MODEL in their
// systemd service environment. Per-path explicit overrides
// (SAGE_FLEET_JSON / SAGE_EXPERIENCE_PATH / SAGE_TRUST_PATH) win over the
// derived defaults if set.

fn sage_root() -> std::path::PathBuf {
    use std::path::PathBuf;
    if let Ok(p) = std::env::var("SAGE_ROOT") {
        return PathBuf::from(p);
    }
    if let Ok(exe) = std::env::current_exe() {
        // Built layout: <SAGE_ROOT>/sage-rs/target/release/sage-daemon
        // Walk up four parents to land at SAGE_ROOT.
        if let Some(root) = exe
            .parent()
            .and_then(|p| p.parent())
            .and_then(|p| p.parent())
            .and_then(|p| p.parent())
        {
            if root.join("sage/federation/fleet.json").exists() {
                return root.to_path_buf();
            }
        }
    }
    PathBuf::from(".")
}

fn instance_slug(machine: &str, model: &str) -> String {
    // sage/instances/{machine}-{model} convention; colons in model become dashes.
    format!("{}-{}", machine, model.replace(':', "-"))
}

fn fleet_json_path(root: &std::path::Path) -> std::path::PathBuf {
    if let Ok(p) = std::env::var("SAGE_FLEET_JSON") {
        return std::path::PathBuf::from(p);
    }
    root.join("sage/federation/fleet.json")
}

fn experience_path(root: &std::path::Path, machine: &str, model: &str) -> std::path::PathBuf {
    if let Ok(p) = std::env::var("SAGE_EXPERIENCE_PATH") {
        return std::path::PathBuf::from(p);
    }
    root.join(format!(
        "sage/instances/{}/experience_buffer_rs.jsonl",
        instance_slug(machine, model)
    ))
}

fn trust_path(root: &std::path::Path, machine: &str, model: &str) -> std::path::PathBuf {
    if let Ok(p) = std::env::var("SAGE_TRUST_PATH") {
        return std::path::PathBuf::from(p);
    }
    root.join(format!(
        "sage/instances/{}/peer_trust_rs.json",
        instance_slug(machine, model)
    ))
}

fn chat_history_path(root: &std::path::Path, machine: &str, model: &str) -> std::path::PathBuf {
    if let Ok(p) = std::env::var("SAGE_CHAT_HISTORY_PATH") {
        return std::path::PathBuf::from(p);
    }
    root.join(format!(
        "sage/instances/{}/chat_history.jsonl",
        instance_slug(machine, model)
    ))
}

/// Ollama names a model `name:tag` and treats a bare `name` as `name:latest`.
fn same_model(a: &str, b: &str) -> bool {
    let norm = |s: &str| if s.contains(':') { s.to_string() } else { format!("{s}:latest") };
    norm(a) == norm(b)
}

#[cfg(test)]
mod same_model_tests {
    #[test]
    fn tags_compare_with_latest_as_the_default() {
        assert!(super::same_model("qwen3.8-distill:4b", "qwen3.8-distill:4b"));
        assert!(super::same_model("nomic-embed-text", "nomic-embed-text:latest"));
        assert!(!super::same_model("qwen3.8-distill:2b", "qwen3.8-distill:4b"));
    }
}

// --- Handlers ---

async fn health(State(state): State<Arc<AppState>>) -> Json<HealthResponse> {
    let available = state.ollama.is_available().await;
    let loaded = if available { state.ollama.loaded_models().await.ok() } else { None };
    let model_loaded = loaded.as_ref().map(|l| l.iter().any(|m| same_model(m, &state.model)));
    let snap = state.loop_state.lock().await.clone();
    let alive = snap.published_at > 0 && now_secs().saturating_sub(snap.published_at) <= LOOP_STALE_SECS;
    Json(HealthResponse {
        status: "ok",
        uptime_secs: state.started.elapsed().as_secs_f64(),
        version: env!("CARGO_PKG_VERSION"),
        build: build_stamp(),
        port: port(),
        model: state.model.clone(),
        loaded_models: loaded,
        model_loaded,
        num_ctx: state.ollama.num_ctx(),
        ollama_available: available,
        consciousness_loop: alive,
        // The activity indicator (SAGE #291). It is not one of the loop's numbers: reports
        // reach it through /activity whether or not the loop is publishing, and an
        // unrefreshed report decays to rest on its own. So it is shown either way.
        metabolic_state: Some(activity::read(&state.activity, now_secs()).state.to_string()),
        atp_level: alive.then_some(snap.atp_percentage),
        cycle_count: None,
        beats_completed: activity::read_beats(&state.activity, now_secs()).completed,
    })
}

/// A loop that has not published within this many seconds is not running. It ticks every
/// 100 ms, so this is 300 missed ticks — long enough that a busy generate never trips it.
const LOOP_STALE_SECS: u64 = 30;

fn now_secs() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// Which build this is, stamped at compile time (SAGE #111 finding 6). `version: "0.1.0"` has
/// not moved since Sprint 1, so a running daemon could not be told from a months-old one.
fn build_stamp() -> &'static str {
    option_env!("SAGE_BUILD").unwrap_or(concat!(env!("CARGO_PKG_VERSION"), "+unstamped"))
}

async fn status(State(state): State<Arc<AppState>>) -> Json<StatusResponse> {
    let snap = state.loop_state.lock().await.clone();
    let shown = activity::read(&state.activity, now_secs());
    // A loop that stopped leaves its last numbers behind; only the publish age says so.
    let age = now_secs().saturating_sub(snap.published_at);
    let alive = snap.published_at > 0 && age <= LOOP_STALE_SECS;
    Json(StatusResponse {
        daemon: "sage-daemon",
        sprint: "6 — dashboard + cutover",
        snarc_detectors: vec!["surprise", "novelty", "arousal", "reward", "conflict"],
        half_lives: temporal::DEFAULT_HALF_LIVES.to_vec(),
        metabolic_state: shown.state.to_string(),
        metabolic_since: shown.since,
        metabolic_age_secs: shown.age_secs,
        metabolic_source: shown.source.clone(),
        metabolic_beat_id: shown.beat_id.clone(),
        metabolic_decayed: shown.decayed,
        atp_percentage: snap.atp_percentage,
        loop_ticks: snap.ticks,
        beats: activity::read_beats(&state.activity, now_secs()),
        model: state.model.clone(),
        fleet_size: state.fleet.as_ref().map_or(0, |f| f.fleet_size()),
        consciousness_loop: alive,
        messages_processed: snap.messages_processed,
        experiences_recorded: snap.experiences_recorded,
        salience: snap.salience.clone(),
        salience_source: snap.salience_source.clone(),
        observations_felt: snap.observations_felt,
        loop_published_age_secs: if snap.published_at > 0 { Some(age) } else { None },
        build: build_stamp(),
    })
}

/// The machine body (proprioception): the last snapshot and its age, or 503 with the reason.
async fn body_view(State(state): State<Arc<AppState>>) -> (StatusCode, Json<serde_json::Value>) {
    let (code, v) = match state.body.lock() {
        Ok(st) => body::view(&st, now_secs()),
        Err(_) => (503, serde_json::json!({"unavailable": "the body cell is poisoned"})),
    };
    (StatusCode::from_u16(code).unwrap_or(StatusCode::SERVICE_UNAVAILABLE), Json(v))
}

async fn snarc_observe(
    State(state): State<Arc<AppState>>,
    Json(req): Json<SnarcRequest>,
) -> Json<SnarcResponse> {
    let sensor_id = req.sensor_id.unwrap_or_else(|| "default".to_string());
    let obs = req.observation;

    let surprise = state.surprise.lock().await.compute(obs, &sensor_id);
    let novelty = state.novelty.lock().await.compute(obs, &sensor_id);
    let arousal = state.arousal.lock().await.compute(obs, &sensor_id);
    let reward = state.reward.lock().await.compute(obs, &sensor_id);

    Json(SnarcResponse { surprise, novelty, arousal, reward, sensor_id })
}

async fn metabolic_cycle(
    State(state): State<Arc<AppState>>,
    Json(req): Json<MetabolicCycleRequest>,
) -> Json<MetabolicResponse> {
    let data = CycleData {
        max_salience: req.max_salience.unwrap_or(0.0),
        crisis_detected: req.crisis_detected.unwrap_or(false),
        ..Default::default()
    };
    let mut ctrl = state.probe_metabolic.lock().await;
    ctrl.update(&data);
    Json(MetabolicResponse {
        state: ctrl.current_state.as_str(),
        atp_current: ctrl.atp_current,
        atp_percentage: ctrl.atp_percentage(),
        total_cycles: ctrl.total_cycles,
        transitions: ctrl.transitions_total as usize,
    })
}

async fn chat(
    State(state): State<Arc<AppState>>,
    Json(req): Json<ChatRequest>,
) -> (StatusCode, Json<serde_json::Value>) {
    if let Some(conversation) = req.conversation {
        let mut messages = conversation;
        messages.push(ChatMessage {
            role: "user".to_string(),
            content: req.message,
        });
        match state.ollama.chat(&messages).await {
            Ok(text) => {
                // The being's own numbers, not the probe controller (SAGE #111), and its
                // displayed state from the activity indicator (SAGE #291). This branch goes
                // straight to the model and bypasses the loop, so it neither feels nor shows
                // as the being acting; its reply names the state as it stands.
                let snap = state.loop_state.lock().await.clone();
                (StatusCode::OK, Json(serde_json::json!({
                    "response": text,
                    "model": state.model,
                    "metabolic_state": activity::read(&state.activity, now_secs()).state,
                    "atp_percentage": snap.atp_percentage,
                })))
            }
            Err(e) => (StatusCode::BAD_GATEWAY, Json(serde_json::json!({
                "error": e,
            }))),
        }
    } else {
        let source = req.source.unwrap_or_else(|| "http".to_string());
        match state.consciousness.send_message(req.message, req.system, req.salience,
                                               req.coherence, &source).await {
            Ok(resp) => (StatusCode::OK, Json(serde_json::json!({
                "response": resp.text,
                "model": state.model,
                "metabolic_state": resp.metabolic_state,
                "atp_percentage": resp.atp_percentage,
                "salience": resp.salience.total,
                "tick": resp.tick,
            }))),
            Err(e) => (StatusCode::BAD_GATEWAY, Json(serde_json::json!({
                "error": e,
            }))),
        }
    }
}

async fn stream_chat(
    State(state): State<Arc<AppState>>,
    Json(req): Json<StreamRequest>,
) -> Sse<impl Stream<Item = Result<Event, std::convert::Infallible>>> {
    let (tx, mut rx) = tokio::sync::mpsc::channel::<String>(64);

    let ollama = state.ollama.clone();
    let prompt = req.message;
    let system = req.system;

    tokio::spawn(async move {
        let _ = ollama.generate_stream(&prompt, system.as_deref(), tx).await;
    });

    let stream = async_stream::stream! {
        while let Some(token) = rx.recv().await {
            let data = serde_json::json!({ "token": token });
            yield Ok(Event::default().data(data.to_string()));
        }
        yield Ok(Event::default().data(r#"{"done":true}"#.to_string()));
    };

    Sse::new(stream)
}

/// THE CANONICAL CHAT: a turn to the being, not a prompt to the weights.
///
/// dp, 2026-09-07: "shift from raw llm chat to sage-being chat canonically, so all machines
/// can pick it up." The old /chat sent the message straight to ollama and returned the
/// completion — the model on this GPU answering as itself, with no identity, no governance
/// gate, no memory of the exchange, and no relation to the entity whose journal and
/// entrustment live one directory away. It is kept at /chat/raw because probing weights is
/// a legitimate thing to want; it is no longer what "chat" means.
///
/// A being answers on its own rhythm. This records the turn and reports how it will be
/// delivered. Every machine gets the same behaviour from the same route, which is what
/// "canonically" asks for.
/// The daemon listens on 0.0.0.0 so peers can federate; a SPEAKER'S NAME is a different
/// matter. Nothing on these routes signs anything, so the only assurance a `from` carries
/// is "someone at this machine typed it" — which is exactly the dp console's assurance,
/// and exactly nothing from across the LAN. GPT on SAGE#56: client-supplied identity on a
/// network-bound route is a hard blocker. Loopback or refused; and the turn records the
/// channel (`via`) so the being's view can say "asserted, not signed".
fn loopback_only(peer: std::net::SocketAddr, route: &str)
    -> Option<(StatusCode, Json<serde_json::Value>)> {
    if peer.ip().to_canonical().is_loopback() {
        return None;
    }
    Some((StatusCode::FORBIDDEN, Json(serde_json::json!({
        "error": format!("{route} accepts a speaker only over loopback; {} is not this machine", peer.ip()),
        "why": "no route here authenticates a speaker; a name asserted from the network would be written into the being's record as if it were the operator's",
        "hint": "speak from the machine the being runs on (dp console on 127.0.0.1), or through the seat's governed channel",
    }))))
}

/// Conversation CONTENT is readable only over loopback (GPT review of SAGE#81). The daemon
/// binds 0.0.0.0 for federation, so without this every host that can reach :8760 could read
/// what dp and the seat said to the being. That is a different surface from /status or
/// /peers telemetry, and the LAN or tailnet topology is not an access decision.
fn loopback_reader(peer: std::net::SocketAddr, route: &str)
    -> Option<(StatusCode, Json<serde_json::Value>)> {
    if peer.ip().to_canonical().is_loopback() {
        return None;
    }
    Some((StatusCode::FORBIDDEN, Json(serde_json::json!({
        "error": format!("{route} is readable only over loopback; {} is not this machine", peer.ip()),
        "why": "conversation turns are what dp and the seat said to the being; no route here authenticates a reader",
        "hint": "read from the machine the being runs on (the dashboard or dp console on 127.0.0.1)",
    }))))
}

/// The routes that make this machine DO something on a caller's say-so: prompt the model
/// (`/chat/raw`, `/stream`), move the being's salience or metabolic state (`/snarc/observe`,
/// `/metabolic/cycle`), or speak to a peer as this machine (`/delegate`). None authenticates
/// a caller, so the loopback rule that the speaker and reporter routes already follow applies
/// here too. Federation is unaffected: a peer is reached at ITS `/chat`, which was already
/// loopback-only, and peers read `/status`, `/peers` and `/health`, which stay open.
fn loopback_operator(peer: std::net::SocketAddr, route: &str)
    -> Option<(StatusCode, Json<serde_json::Value>)> {
    if peer.ip().to_canonical().is_loopback() {
        return None;
    }
    Some((StatusCode::FORBIDDEN, Json(serde_json::json!({
        "error": format!("{route} acts for this machine only over loopback; {} is not this machine", peer.ip()),
        "why": "it spends this machine's model, changes the being's state, or speaks to a peer as this machine, and no route here authenticates a caller",
        "hint": "call it from the machine the being runs on",
    }))))
}

/// The guard for the routes in `local_routes`: a GET is a read (`loopback_reader`), anything
/// else acts for the machine (`loopback_operator`). It is a layer rather than a line in each
/// handler so a route added to that group cannot forget it.
async fn loopback_layer(
    axum::extract::ConnectInfo(peer): axum::extract::ConnectInfo<std::net::SocketAddr>,
    req: axum::extract::Request,
    next: axum::middleware::Next,
) -> axum::response::Response {
    use axum::response::IntoResponse;
    let route = req.uri().path().to_string();
    let refused = if req.method() == axum::http::Method::GET {
        loopback_reader(peer, &route)
    } else {
        loopback_operator(peer, &route)
    };
    match refused {
        Some(r) => r.into_response(),
        None => next.run(req).await,
    }
}

/// The routes no host but this one may call: model prompts, state writes, the peer relay, and
/// the chat log and images, which are the being's record as much as `/conversations` is.
fn local_routes() -> Router<Arc<AppState>> {
    Router::new()
        .route("/snarc/observe", post(snarc_observe))
        .route("/metabolic/cycle", post(metabolic_cycle))
        .route("/chat/raw", post(chat))
        .route("/chat/history", get(chat_history))
        .route("/chat-history", get(chat_history))
        .route("/stream", post(stream_chat))
        .route("/delegate", post(delegate))
        .route("/images/:filename", get(serve_image))
        .route_layer(axum::middleware::from_fn(loopback_layer))
}

/// Scheduler acceptance is not observed beat entry. Legacy started=true also meant only
/// acceptance; never turn it into execution evidence. Shared fixtures pin the Python peer.
fn delivery_text(woke: &serde_json::Value) -> String {
    let accepted = match woke.get("start_accepted") {
        Some(value) => value.as_bool(),
        None => woke.get("started").and_then(|v| v.as_bool()).filter(|v| *v),
    };
    let engage = woke.get("engage").and_then(|v| v.as_bool()).unwrap_or(false);
    let why = woke.get("wake_error").and_then(|v| v.as_str()).unwrap_or("unknown reason");
    match accepted {
        Some(true) => "recorded; wake request accepted; beat entry unconfirmed".to_string(),
        Some(false) => format!("recorded; wake request was not accepted ({why}); awaiting a later beat"),
        None if engage => format!("recorded; wake request outcome unknown ({why}); beat entry unconfirmed"),
        None => "recorded; awaiting the next beat".to_string(),
    }
}

async fn chat_being(
    State(state): State<Arc<AppState>>,
    axum::extract::ConnectInfo(peer): axum::extract::ConnectInfo<std::net::SocketAddr>,
    Json(req): Json<ChatRequest>,
) -> (StatusCode, Json<serde_json::Value>) {
    if let Some(refused) = loopback_only(peer, "/chat") {
        return refused;
    }
    // The operator's own conversation with this being is the default target. A machine
    // whose being has no such conversation yet says so plainly instead of silently
    // falling back to the raw model — a silent fallback here would mean a user believing
    // they had spoken to the being when they had spoken to the weights.
    let id = "dp";
    if conversations::get_meta(&state.being_instance, id).is_none() {
        return (StatusCode::SERVICE_UNAVAILABLE, Json(serde_json::json!({
            "error": format!("no '{id}' conversation for {} at {}", state.being,
                             state.being_instance.display()),
            "hint": "create it with sage.gateway.conversations.create, or use /chat/raw to prompt the model directly (that is NOT the being)",
        })));
    }
    let spoken = req.message.clone();
    match conversations::append_via(&state.being_instance, id, "dp", &req.message,
                                    Some("daemon-loopback")) {
        Ok(turn) => {
            // dp's words reach the being NOW, not only when it next reads the file. Recording
            // a turn and rousing a beat told the being it had mail; neither let it be
            // AFFECTED by what was said. (dp, 2026-09-17: "messages from me and you" should
            // trigger snarc.)
            let felt = state.consciousness.observe(spoken, None, None, "dp");
            let woke = conversations::arouse(&state.root, &state.being_instance, "dp_turn",
                                             &format!("dp spoke in conversation '{id}'"));
            (StatusCode::OK, Json(serde_json::json!({
                "to": state.being,
                "conversation": id,
                "turn": turn,
                "felt": felt,
                "delivery": delivery_text(&woke),
                "arousal": woke,
                "note": "the being answers on its own rhythm; its reply appears in this conversation when it next beats",
            })))
        }
        Err(e) => (StatusCode::BAD_REQUEST, Json(serde_json::json!({"error": e}))),
    }
}

#[derive(Deserialize)]
struct ObserveRequest {
    /// What was perceived, in words. For the cortex this is its descriptor sentence.
    message: String,
    /// Real perceptual salience [0,1] from the cortex, which has the sensor data this
    /// daemon does not. When absent the being falls back to the text-shape proxy.
    #[serde(default)]
    salience: Option<f64>,
    /// Cross-modal coherence [0,1] → the reward (valence) axis.
    #[serde(default)]
    coherence: Option<f64>,
    /// Which stream this came from; each carries its own SNARC history. Defaults to the
    /// body's own senses rather than to a person, because misattributing perception to a
    /// speaker is worse than leaving it anonymous.
    #[serde(default)]
    source: Option<String>,
}

/// Something the being PERCEIVED, as distinct from something anybody said to it.
///
/// The cortex used to post its noticings to `/chat`, which became the governed conversation
/// route: a perceptual descriptor was filed as a turn spoken by dp, and its salience and
/// coherence were dropped on the floor. On this machine it had been answering 503 since the
/// being's conversation directory did not exist, so the loop had felt nothing at all.
///
/// Perception is not speech from anyone. It is felt, never recorded as a turn, and never
/// generates a reply — the being reacts on its own beat.
async fn observe(
    State(state): State<Arc<AppState>>,
    axum::extract::ConnectInfo(peer): axum::extract::ConnectInfo<std::net::SocketAddr>,
    Json(req): Json<ObserveRequest>,
) -> (StatusCode, Json<serde_json::Value>) {
    if let Some(refused) = loopback_only(peer, "/observe") {
        return refused;
    }
    let source = req.source.unwrap_or_else(|| "cortex".to_string());
    let felt = state.consciousness.observe(req.message, req.salience, req.coherence, &source);
    (StatusCode::OK, Json(serde_json::json!({
        "felt": felt,
        "source": source,
        "note": if felt { "felt; the being reacts on its own rhythm and answers to nobody for it" }
                else { "not felt: the loop's queue is full or the loop is not running" },
    })))
}

#[derive(Deserialize)]
struct ActivityRequest {
    /// wake | wrap-up | dream | rest | crisis
    state: String,
    /// Who is reporting, and at which step: "heartbeat:reflect", "consolidation".
    #[serde(default)]
    source: Option<String>,
    #[serde(default)]
    beat_id: Option<String>,
    /// How long this report stands without a refresh before the display decays to rest.
    /// Absent: `activity::DEFAULT_TTL_SECS` (the beat unit's own bound).
    #[serde(default)]
    ttl_secs: Option<u64>,
}

/// Bound a reporter-supplied label: `[A-Za-z0-9:._-]`, at most 64 chars, else "unnamed".
fn activity_label(raw: Option<&str>) -> Option<String> {
    let raw = raw?;
    let cleaned: String = raw.trim().chars()
        .map(|c| if c.is_ascii_alphanumeric() || matches!(c, ':' | '.' | '_' | '-') { c } else { '-' })
        .take(64)
        .collect();
    if cleaned.trim_matches('-').is_empty() { None } else { Some(cleaned) }
}

/// A report is accepted only from this machine: `/activity` sets what every dashboard shows
/// as the being's state, and nothing here authenticates a reporter. The same loopback rule
/// as the speaker routes (`/chat`, `/observe`, `/conversations/:id/say`), which #118 found
/// missing on `/chat/raw`.
fn loopback_reporter(peer: std::net::SocketAddr)
    -> Option<(StatusCode, Json<serde_json::Value>)> {
    if peer.ip().to_canonical().is_loopback() {
        return None;
    }
    Some((StatusCode::FORBIDDEN, Json(serde_json::json!({
        "error": format!("/activity accepts a report only over loopback; {} is not this machine", peer.ip()),
        "why": "the report sets what every reader is shown as the being's state; no route here authenticates a reporter",
        "hint": "report from the machine the being runs on (the heartbeat and consolidation units do)",
    }))))
}

/// A report of what the being is doing (SAGE #291). The heartbeat sends wake at beat start,
/// then wake for explore/posture/account, wrap-up for reflect/answer, and rest at beat end.
/// The consolidation unit sends dream while it runs and rest after. Reports only set the
/// indicator; nothing reads it to decide anything.
async fn report_activity(
    State(state): State<Arc<AppState>>,
    axum::extract::ConnectInfo(peer): axum::extract::ConnectInfo<std::net::SocketAddr>,
    Json(req): Json<ActivityRequest>,
) -> (StatusCode, Json<serde_json::Value>) {
    if let Some(refused) = loopback_reporter(peer) {
        return refused;
    }
    let Some(kind) = activity::Activity::parse(&req.state) else {
        return (StatusCode::BAD_REQUEST, Json(serde_json::json!({
            "error": format!("unknown state {:?}", req.state),
            "accepted": ["wake", "wrap-up", "dream", "rest", "crisis"],
        })));
    };
    let source = activity_label(req.source.as_deref()).unwrap_or_else(|| "unnamed".to_string());
    let beat_id = activity_label(req.beat_id.as_deref());
    let now = now_secs();
    let (applied, view) = {
        let mut g = state.activity.lock().unwrap_or_else(|p| p.into_inner());
        let applied = g.report(kind, &source, beat_id, req.ttl_secs, now);
        (applied, g.view(now))
    };
    // A rest from a reporter that did not set the standing activity is not applied (see
    // `ActivityIndicator::report`); the reply says so rather than pretending it landed.
    (StatusCode::OK, Json(serde_json::json!({ "applied": applied, "shown": view })))
}

#[derive(Deserialize)]
struct SayRequest {
    message: String,
    #[serde(default)]
    from: Option<String>,
    /// Seqs of the speaker's OWN earlier turns here that it declares done (SAGE #866).
    #[serde(default)]
    closes: Vec<u64>,
}

/// Every conversation this being is in, most recently spoken first.
async fn conversations_list(
    State(state): State<Arc<AppState>>,
    axum::extract::ConnectInfo(peer): axum::extract::ConnectInfo<std::net::SocketAddr>,
) -> (StatusCode, Json<serde_json::Value>) {
    if let Some(refused) = loopback_reader(peer, "/conversations") {
        return refused;
    }
    let convs = conversations::list(&state.being_instance, &state.being);
    (StatusCode::OK, Json(serde_json::json!({
        "being": state.being,
        "instance": state.being_instance.display().to_string(),
        "conversations": convs,
    })))
}

/// One conversation. `?limit=N` bounds the VIEW; `total` is what is stored, and storage is
/// never trimmed — the same contract as /chat-history, which this deliberately mirrors.
async fn conversation_get(
    State(state): State<Arc<AppState>>,
    axum::extract::ConnectInfo(peer): axum::extract::ConnectInfo<std::net::SocketAddr>,
    axum::extract::Path(id): axum::extract::Path<String>,
    axum::extract::Query(q): axum::extract::Query<std::collections::HashMap<String, String>>,
) -> (StatusCode, Json<serde_json::Value>) {
    if let Some(refused) = loopback_reader(peer, "/conversations/:id") {
        return refused;
    }
    let meta = match conversations::get_meta(&state.being_instance, &id) {
        Some(m) => m,
        None => return (StatusCode::NOT_FOUND,
                        Json(serde_json::json!({"error": format!("no such conversation: {id}")}))),
    };
    let limit = q.get("limit").and_then(|s| s.parse().ok()).unwrap_or(conversations::DEFAULT_LIMIT);
    let (turns, total) = conversations::read_turns(&state.being_instance, &id, limit);
    (StatusCode::OK, Json(serde_json::json!({
        "meta": meta, "turns": turns, "total": total, "showing": turns.len(),
        "being": state.being,
    })))
}

/// The being's output as it is produced (`output_stream`): `?after=<offset>` for what was appended
/// since the last poll. Loopback only, as the conversations are: it is what the being is saying.
async fn being_output(
    State(state): State<Arc<AppState>>,
    axum::extract::ConnectInfo(peer): axum::extract::ConnectInfo<std::net::SocketAddr>,
    axum::extract::Query(q): axum::extract::Query<std::collections::HashMap<String, String>>,
) -> (StatusCode, Json<serde_json::Value>) {
    if let Some(refused) = loopback_reader(peer, "/being/output") {
        return refused;
    }
    let after = q.get("after").and_then(|s| s.parse::<u64>().ok());
    (StatusCode::OK, Json(output_stream::read_since(&state.being_instance, after)))
}

/// Speak in a conversation, as dp by default.
///
/// This is the canonical "talk to the being" path, and it is ASYNCHRONOUS by nature: the
/// being is governed and wakes on beats, so a turn is recorded now and answered when it
/// next runs. The response says which, rather than pretending a reply is coming back on
/// this HTTP call — a chat box that implies synchrony against an entity that beats every
/// thirty minutes teaches its user that silence means failure.
async fn conversation_say(
    State(state): State<Arc<AppState>>,
    axum::extract::ConnectInfo(peer): axum::extract::ConnectInfo<std::net::SocketAddr>,
    axum::extract::Path(id): axum::extract::Path<String>,
    Json(req): Json<SayRequest>,
) -> (StatusCode, Json<serde_json::Value>) {
    speak(state, peer, id, req, Spoken::Say).await
}

/// Post the OUTPUT OF A RUN the being asked for (`seat_run_requests.py run`), stamped `via`
/// "run-result" by this route (SAGE #988). That stamp is the only provenance the Python side
/// reads to treat a turn as a run result (one that reports a run and asks nothing, so a later
/// answered turn of the same speaker supersedes it). Text cannot carry it: the `[request_run]`
/// prefix is free text any say can start with (NOVA on #988). `/say` never writes this value
/// and ignores any `via` a caller sends. Same access rule as `/say`: loopback only.
async fn conversation_run_result(
    State(state): State<Arc<AppState>>,
    axum::extract::ConnectInfo(peer): axum::extract::ConnectInfo<std::net::SocketAddr>,
    axum::extract::Path(id): axum::extract::Path<String>,
    Json(req): Json<SayRequest>,
) -> (StatusCode, Json<serde_json::Value>) {
    speak(state, peer, id, req, Spoken::RunResult).await
}

/// Which route recorded a turn. The DAEMON stamps it as the turn's `via`; no caller sets it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Spoken {
    Say,
    RunResult,
}

const VIA_SAY: &str = "daemon-loopback";
const VIA_RUN_RESULT: &str = "run-result";

impl Spoken {
    fn via(self) -> &'static str {
        match self {
            Spoken::Say => VIA_SAY,
            Spoken::RunResult => VIA_RUN_RESULT,
        }
    }
    fn route(self) -> &'static str {
        match self {
            Spoken::Say => "/conversations/:id/say",
            Spoken::RunResult => "/conversations/:id/run_result",
        }
    }
}

/// The speaker and the stored turn for one request on `how`'s route. A run result must name its
/// speaker (it is the seat's reply, never dp's by default); `via` comes from `how` alone.
fn append_spoken(instance: &std::path::Path, id: &str, req: &SayRequest, how: Spoken)
    -> Result<(String, conversations::Turn), String> {
    let speaker = match (&req.from, how) {
        (Some(f), _) => f.clone(),
        (None, Spoken::Say) => "dp".to_string(),
        (None, Spoken::RunResult) => return Err("a run result names its speaker in `from`".to_string()),
    };
    // A run result reports one run; declaring other turns done is something a speaker says.
    if how == Spoken::RunResult && !req.closes.is_empty() {
        return Err("a run result takes no `closes`: send it with a say".to_string());
    }
    let turn = conversations::append_closing(instance, id, &speaker, &req.message, Some(how.via()),
                                             &req.closes)?;
    Ok((speaker, turn))
}

async fn speak(
    state: Arc<AppState>,
    peer: std::net::SocketAddr,
    id: String,
    req: SayRequest,
    how: Spoken,
) -> (StatusCode, Json<serde_json::Value>) {
    if let Some(refused) = loopback_only(peer, how.route()) {
        return refused;
    }
    let spoken = req.message.clone();
    match append_spoken(&state.being_instance, &id, &req, how) {
        Ok((speaker, turn)) => {
            // Felt under the speaker's own name: each source carries its own SNARC history,
            // so the seat's routine relay and dp's first words in a week are not measured
            // against one another's rhythm.
            let felt = state.consciousness.observe(spoken, None, None, &speaker);
            let woke = conversations::arouse(
                &state.root, &state.being_instance,
                if speaker == "dp" { "dp_turn" } else { "peer_turn" },
                &format!("{speaker} spoke in conversation '{id}'"),
            );
            (StatusCode::OK, Json(serde_json::json!({
                "turn": turn,
                "conversation": id,
                "felt": felt,
                "delivery": delivery_text(&woke),
                "arousal": woke,
            })))
        }
        Err(e) => (StatusCode::BAD_REQUEST, Json(serde_json::json!({"error": e}))),
    }
}

async fn peers(State(state): State<Arc<AppState>>) -> Json<PeersResponse> {
    let (self_machine, peer_list, version) = match &state.fleet {
        Some(fleet) => {
            let live_states = match &state.peer_states {
                Some(ps) => Some(ps.lock().await),
                None => None,
            };

            let peers: Vec<PeerInfo> = fleet.get_peers()
                .into_iter()
                .map(|(name, info)| {
                    let (online, latency, metabolic) = live_states.as_ref()
                        .and_then(|s| s.get(name))
                        .map(|ps| (Some(ps.online), ps.latency_ms, ps.metabolic_state.clone()))
                        .unwrap_or((None, None, None));

                    PeerInfo {
                        name: name.to_string(),
                        // Through the registry, not re-derived here. Formatting the URL a
                        // second time at this call site is how `pub` (gateway_host null)
                        // kept being advertised as "http://:8750" after gateway_url() had
                        // already learned to say "unreachable" — one fact, two producers,
                        // and only one of them fixed.
                        gateway_url: fleet.gateway_url(name)
                            .unwrap_or_else(|| "(unreachable: no host in the fleet registry)".to_string()),
                        pool: info.pool.clone(),
                        model: info.model_default.clone(),
                        device: info.device.clone(),
                        hardware: info.hardware.clone(),
                        online,
                        latency_ms: latency,
                        metabolic_state: metabolic,
                    }
                })
                .collect();
            (state.machine.clone(), peers, fleet.version())
        }
        None => (state.machine.clone(), vec![], 0),
    };

    Json(PeersResponse {
        self_machine,
        peers: peer_list,
        fleet_version: version,
    })
}

async fn delegate(
    State(state): State<Arc<AppState>>,
    Json(req): Json<DelegateRequest>,
) -> Result<Json<DelegateResponse>, (StatusCode, String)> {
    let client = state.peer_client.as_ref()
        .ok_or_else(|| (StatusCode::SERVICE_UNAVAILABLE, "federation not configured".to_string()))?;

    match client.send_message(&req.target, &req.message, req.conversation_id.as_deref()).await {
        Ok(result) => Ok(Json(DelegateResponse {
            success: true,
            target: req.target,
            response: Some(result.response),
            metabolic_state: result.metabolic_state,
            latency_ms: Some(result.latency_ms),
            error: None,
        })),
        Err(e) => Ok(Json(DelegateResponse {
            success: false,
            target: req.target,
            response: None,
            metabolic_state: None,
            latency_ms: None,
            error: Some(e),
        })),
    }
}

async fn serve_image(
    State(state): State<Arc<AppState>>,
    axum::extract::Path(filename): axum::extract::Path<String>,
) -> Result<(StatusCode, [(String, String); 1], Vec<u8>), StatusCode> {
    if filename.contains("..") || filename.contains('/') {
        return Err(StatusCode::BAD_REQUEST);
    }
    let path = state.images_dir.join(&filename);
    let bytes = std::fs::read(&path).map_err(|_| StatusCode::NOT_FOUND)?;
    let content_type = if filename.ends_with(".png") {
        "image/png"
    } else if filename.ends_with(".jpg") || filename.ends_with(".jpeg") {
        "image/jpeg"
    } else {
        "application/octet-stream"
    };
    Ok((
        StatusCode::OK,
        [("content-type".to_string(), content_type.to_string())],
        bytes,
    ))
}

async fn chat_history(
    State(state): State<Arc<AppState>>,
    axum::extract::Query(params): axum::extract::Query<std::collections::HashMap<String, String>>,
) -> Json<serde_json::Value> {
    let limit: usize = params.get("limit").and_then(|s| s.parse().ok()).unwrap_or(50);
    let path = &state.chat_history_file;

    let entries = match std::fs::read_to_string(path) {
        Ok(content) => {
            let lines: Vec<&str> = content.lines().collect();
            let start = lines.len().saturating_sub(limit);
            lines[start..]
                .iter()
                .filter_map(|line| serde_json::from_str::<serde_json::Value>(line).ok())
                .collect::<Vec<_>>()
        }
        Err(_) => vec![],
    };

    Json(serde_json::json!({
        "messages": entries,
        "total": entries.len(),
        "path": path.display().to_string(),
    }))
}

fn run_simulation(cycles: u64) {
    println!("sage-daemon --simulate {cycles}");
    println!("{:-<60}", "");

    let mut ctrl = MetabolicController::with_defaults();
    let mut surprise = SurpriseDetector::with_defaults();
    let mut state_counts = std::collections::HashMap::<MetabolicState, u32>::new();
    let start = Instant::now();

    for i in 0..cycles {
        let salience: f64 = if (i % 80) < 15 { 0.6 } else { 0.15 };
        let obs = if (i % 80) < 15 { 10.0 + (i as f64 * 0.1) } else { 1.0 };
        let s = surprise.compute(obs, "sim");

        let data = CycleData {
            max_salience: salience.max(s),
            ..Default::default()
        };
        let state = ctrl.update(&data);
        *state_counts.entry(state).or_insert(0) += 1;

        if i < 20 || i % (cycles / 10).max(1) == 0 {
            println!(
                "cycle {:>5}  state={:<7}  ATP={:5.1}  salience={:.2}  surprise={:.3}",
                i, state.as_str(), ctrl.atp_current, salience, s
            );
        }
    }

    let elapsed = start.elapsed();
    println!("{:-<60}", "");
    println!("{cycles} cycles in {:.3}s ({:.0} cycles/s)", elapsed.as_secs_f64(), cycles as f64 / elapsed.as_secs_f64());
    println!("transitions: {}", ctrl.transitions_total);
    println!("state distribution:");
    let mut sorted: Vec<_> = state_counts.iter().collect();
    sorted.sort_by_key(|(_, c)| std::cmp::Reverse(**c));
    for (state, count) in sorted {
        println!("  {:<10} {:>5} ({:.1}%)", state.as_str(), count, *count as f64 / cycles as f64 * 100.0);
    }
}

#[tokio::main]
async fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() >= 2 && args[1] == "--simulate" {
        let cycles = args.get(2).and_then(|s| s.parse().ok()).unwrap_or(1000);
        run_simulation(cycles);
        return;
    }

    tracing_subscriber::fmt::init();

    let machine = std::env::var("SAGE_MACHINE").unwrap_or_else(|_| {
        info!("SAGE_MACHINE not set, defaulting to 'sprout' (backward-compat); set explicitly for other machines");
        "sprout".to_string()
    });
    let model = std::env::var("SAGE_MODEL").unwrap_or_else(|_| "qwen3.5:0.8b".to_string());

    let root = sage_root();
    let fleet_path = fleet_json_path(&root);
    let exp_path = experience_path(&root, &machine, &model);
    let tr_path = trust_path(&root, &machine, &model);
    let chat_path = chat_history_path(&root, &machine, &model);
    info!(
        "paths: root={} fleet={} exp={} trust={}",
        root.display(),
        fleet_path.display(),
        exp_path.display(),
        tr_path.display()
    );

    // Print WHY, not a guess. FleetRegistry::load already distinguishes "failed to read"
    // from "failed to parse <serde detail>"; this call site discarded that with .ok() and
    // reported "missing or unreadable" for both. On Legion 2026-09-07 the file was present,
    // readable and valid JSON — it failed to DESERIALIZE on one null field — and the log
    // sent anyone looking to check the path and permissions instead.
    let fleet = match FleetRegistry::load(&machine, &fleet_path) {
        Ok(f) => {
            info!("fleet loaded: {} machines, v{}", f.fleet_size(), f.version());
            Some(f)
        }
        Err(e) => {
            info!("fleet registry unavailable: {} ({})", e, fleet_path.display());
            None
        }
    };

    let (shutdown_tx, shutdown_rx) = tokio::sync::watch::channel(false);

    // Consciousness loop
    let (msg_tx, msg_rx) = tokio::sync::mpsc::channel(64);
    let consciousness_handle = ConsciousnessHandle::new(msg_tx);

    let experience = ExperienceBuffer::with_defaults(&exp_path);
    info!("experience buffer: {} existing entries", experience.count());

    // Non-forcing shadow-metabolism experiment log (sibling of the experience buffer).
    let shadow_path = exp_path.with_file_name("atp_shadow.jsonl");
    info!("shadow metabolism log: {}", shadow_path.display());
    // The cell the loop publishes into and the HTTP layer reads (SAGE #111).
    let loop_state = Arc::new(Mutex::new(consciousness::LoopSnapshot::default()));
    // The activity indicator (SAGE #291): reports set it, the loop marks its own generations
    // on it, and the HTTP layer reads it.
    let activity_cell: activity::SharedActivity =
        Arc::new(std::sync::Mutex::new(activity::ActivityIndicator::new(now_secs())));
    let consciousness_loop = ConsciousnessLoop::new(
        OllamaClient::default_local(&model),
        experience,
        msg_rx,
        &machine,
        &model,
        Some(shadow_path),
    )
    .with_snapshot(loop_state.clone())
    .with_activity(activity_cell.clone());

    let loop_shutdown = shutdown_rx.clone();
    let loop_handle = tokio::spawn(async move {
        consciousness_loop.run(loop_shutdown).await;
    });

    // Federation: peer monitor + client
    let trust = Arc::new(Mutex::new(
        PeerTrustTracker::with_defaults(&tr_path)
    ));

    let (peer_client, peer_states) = if let Some(ref fleet) = fleet {
        let monitor = PeerMonitor::new(fleet.clone(), trust.clone(), 30);
        let peer_states = monitor.states();
        let client = PeerClient::new(fleet.clone(), trust.clone(), peer_states.clone(), &machine);

        let monitor_shutdown = shutdown_rx.clone();
        tokio::spawn(async move {
            monitor.run(monitor_shutdown).await;
        });

        info!("federation: peer monitor + client active");
        (Some(client), Some(peer_states))
    } else {
        (None, None)
    };

    // Proprioception: the body is sampled off every request path and served from this cell.
    let body_cell: body::SharedBody = Arc::new(std::sync::Mutex::new(body::BodyState::default()));
    let being_instance = conversations::being_instance(&root, &machine, &model);
    {
        let (cell, r, inst, sd) = (body_cell.clone(), root.clone(), being_instance.clone(), shutdown_rx.clone());
        tokio::spawn(async move { body::run(cell, r, inst, sd).await; });
    }

    let state = Arc::new(AppState {
        surprise: Mutex::new(SurpriseDetector::with_defaults()),
        novelty: Mutex::new(NoveltyDetector::with_defaults()),
        arousal: Mutex::new(ArousalDetector::with_defaults()),
        reward: Mutex::new(RewardEstimator::with_defaults()),
        conflict: Mutex::new(ConflictDetector::with_defaults()),
        probe_metabolic: Mutex::new(MetabolicController::with_defaults()),
        loop_state: loop_state.clone(),
        activity: activity_cell.clone(),
        body: body_cell.clone(),
        consciousness: consciousness_handle,
        ollama: OllamaClient::default_local(&model),
        fleet,
        peer_client,
        peer_states,
        started: Instant::now(),
        model: model.clone(),
        machine: machine.clone(),
        chat_history_file: chat_path,
        images_dir: root.join("images"),
        being: std::env::var("SAGE_BEING").unwrap_or_else(|_| format!("{machine}-being")),
        being_instance,
        root: root.clone(),
    });

    let app = Router::new()
        .route("/", get(dashboard))
        .route("/health", get(health))
        .route("/status", get(status))
        .route("/body", get(body_view))
        // Canonical: talking to the BEING. /chat is the being's conversation; the raw
        // model stays reachable at /chat/raw for probing weights, which is a different
        // and much narrower thing than talking to the entity that lives here.
        .route("/chat", post(chat_being))
        .route("/observe", post(observe))
        .route("/activity", post(report_activity))
        .route("/conversations", get(conversations_list))
        .route("/conversations/:id", get(conversation_get))
        .route("/conversations/:id/say", post(conversation_say))
        .route("/conversations/:id/run_result", post(conversation_run_result))
        .route("/being/output", get(being_output))
        .route("/peers", get(peers))
        .merge(local_routes())
        .with_state(state);

    let addr = format!("0.0.0.0:{}", port());
    info!("sage-daemon listening on {addr} (model={model}, consciousness=active, federation=active)");
    println!("sage-daemon listening on {addr} (model={model}, consciousness=active, federation=active)");

    let listener = tokio::net::TcpListener::bind(&addr).await.unwrap();

    // ConnectInfo is what lets the speaker routes tell loopback from the LAN.
    let server = axum::serve(
        listener, app.into_make_service_with_connect_info::<std::net::SocketAddr>())
        .with_graceful_shutdown(async move {
            let ctrl_c = tokio::signal::ctrl_c();
            let mut sigterm = tokio::signal::unix::signal(
                tokio::signal::unix::SignalKind::terminate()
            ).expect("failed to install SIGTERM handler");

            tokio::select! {
                _ = ctrl_c => info!("received Ctrl+C"),
                _ = sigterm.recv() => info!("received SIGTERM"),
            }

            info!("initiating graceful shutdown...");
            let _ = shutdown_tx.send(true);
        });

    server.await.unwrap();

    let _ = loop_handle.await;
    info!("sage-daemon shut down cleanly");
}

#[cfg(test)]
mod speaker_route_tests {
    use super::*;
    fn peer(s: &str) -> std::net::SocketAddr { s.parse().unwrap() }

    #[test]
    fn delivery_evidence_matches_python_contract() {
        let cases: serde_json::Value = serde_json::from_str(include_str!(
            "../../../sage/gateway/tests/fixtures/wake_delivery.json"
        )).unwrap();
        for case in cases.as_array().unwrap() {
            assert_eq!(delivery_text(&case["input"]), case["expected"].as_str().unwrap(),
                       "fixture {}", case["name"]);
        }
    }

    #[test]
    fn a_speaker_is_accepted_only_from_this_machine() {
        assert!(loopback_reader(peer("127.0.0.1:5000"), "/conversations").is_none());
        assert!(loopback_reader(peer("[::1]:5000"), "/conversations/:id").is_none());
        for lan in ["10.0.0.146:5000", "100.75.141.17:5000", "192.168.1.9:5000"] {
            let (code, body) = loopback_reader(peer(lan), "/conversations").expect(lan);
            assert_eq!(code, StatusCode::FORBIDDEN);
            assert!(body.0["error"].as_str().unwrap().contains("readable only over loopback"));
        }
        assert!(loopback_only(peer("127.0.0.1:5000"), "/chat").is_none());
        assert!(loopback_only(peer("[::1]:5000"), "/chat").is_none());
        for lan in ["192.168.1.20:5000", "10.0.0.3:1", "[fe80::1]:1", "0.0.0.0:1"] {
            let (code, body) = loopback_only(peer(lan), "/chat").expect(lan);
            assert_eq!(code, StatusCode::FORBIDDEN, "{lan}");
            assert!(body.0["error"].as_str().unwrap().contains("only over loopback"), "{lan}");
        }
    }

    #[test]
    fn an_operator_route_acts_only_for_this_machine() {
        assert!(loopback_operator(peer("127.0.0.1:5000"), "/stream").is_none());
        assert!(loopback_operator(peer("[::1]:5000"), "/delegate").is_none());
        for lan in ["192.168.1.20:5000", "10.0.0.3:1", "100.75.141.17:9", "[fe80::1]:1"] {
            let (code, body) = loopback_operator(peer(lan), "/stream").expect(lan);
            assert_eq!(code, StatusCode::FORBIDDEN, "{lan}");
            assert!(body.0["error"].as_str().unwrap().contains("acts for this machine only over loopback"), "{lan}");
        }
    }

    /// An IPv4-mapped peer (`::ffff:a.b.c.d`) is what a `[::]` bind would hand us for a V4
    /// caller. `IpAddr::is_loopback()` alone says false for `::ffff:127.0.0.1`, which would
    /// refuse this machine; and the mapped LAN address must still be refused. Every loopback
    /// guard here canonicalizes first. (Sprout's review of #847, note 3.)
    #[test]
    fn an_ipv4_mapped_peer_is_judged_by_its_v4_address() {
        let here = peer("[::ffff:127.0.0.1]:5000");
        let lan = peer("[::ffff:192.168.1.20]:5000");
        assert!(loopback_operator(here, "/stream").is_none());
        assert!(loopback_reader(here, "/chat/history").is_none());
        assert!(loopback_only(here, "/chat").is_none());
        assert!(loopback_reporter(here).is_none());
        assert!(loopback_operator(lan, "/stream").is_some());
        assert!(loopback_reader(lan, "/chat/history").is_some());
        assert!(loopback_only(lan, "/chat").is_some());
        assert!(loopback_reporter(lan).is_some());
    }

    /// The layer itself, through a router: a LAN GET is refused as a read, a LAN POST as an
    /// act, and loopback reaches the handler for both.
    #[tokio::test]
    async fn the_loopback_layer_refuses_the_lan_and_passes_loopback() {
        use axum::extract::connect_info::MockConnectInfo;
        use tower::ServiceExt;
        async fn call(from: &str, method: &str) -> (StatusCode, String) {
            let app = Router::new()
                .route("/x", get(|| async { "ran" }).post(|| async { "ran" }))
                .route_layer(axum::middleware::from_fn(loopback_layer))
                .layer(MockConnectInfo(peer(from)));
            let req = axum::http::Request::builder().method(method).uri("/x")
                .body(axum::body::Body::empty()).unwrap();
            let resp = app.oneshot(req).await.unwrap();
            let code = resp.status();
            let bytes = axum::body::to_bytes(resp.into_body(), 1 << 16).await.unwrap();
            (code, String::from_utf8_lossy(&bytes).into_owned())
        }
        for from in ["127.0.0.1:5000", "[::1]:5000"] {
            assert_eq!(call(from, "GET").await, (StatusCode::OK, "ran".to_string()), "{from}");
            assert_eq!(call(from, "POST").await, (StatusCode::OK, "ran".to_string()), "{from}");
        }
        for from in ["192.168.1.20:5000", "100.75.141.17:9"] {
            let (code, body) = call(from, "GET").await;
            assert_eq!(code, StatusCode::FORBIDDEN, "{from}");
            assert!(body.contains("readable only over loopback"), "{from}: {body}");
            let (code, body) = call(from, "POST").await;
            assert_eq!(code, StatusCode::FORBIDDEN, "{from}");
            assert!(body.contains("acts for this machine only over loopback"), "{from}: {body}");
        }
    }

    #[test]
    fn an_activity_report_is_accepted_only_from_this_machine() {
        assert!(loopback_reporter(peer("127.0.0.1:5000")).is_none());
        assert!(loopback_reporter(peer("[::1]:5000")).is_none());
        for lan in ["192.168.1.20:5000", "10.0.0.3:1", "100.75.141.17:9", "[fe80::1]:1"] {
            let (code, body) = loopback_reporter(peer(lan)).expect(lan);
            assert_eq!(code, StatusCode::FORBIDDEN, "{lan}");
            assert!(body.0["error"].as_str().unwrap().contains("only over loopback"), "{lan}");
        }
    }

    #[test]
    fn a_reporters_labels_are_bounded() {
        assert_eq!(activity_label(Some("heartbeat:reflect")).as_deref(), Some("heartbeat:reflect"));
        assert_eq!(activity_label(Some("heartbeat-0a1b2c3d4e5f")).as_deref(), Some("heartbeat-0a1b2c3d4e5f"));
        assert_eq!(activity_label(Some("<script>")).as_deref(), Some("-script-"));
        assert_eq!(activity_label(Some(&"x".repeat(500))).map(|s| s.len()), Some(64));
        assert_eq!(activity_label(Some("   ")), None);
        assert_eq!(activity_label(None), None);
    }

    #[test]
    fn a_daemon_turn_records_its_channel() {
        let dir = tempfile::tempdir().unwrap();
        let inst = dir.path();
        std::fs::create_dir_all(inst.join("conversations")).unwrap();
        std::fs::write(inst.join("conversations/dp.meta.json"),
            r#"{"id":"dp","title":"dp","participants":["dp","b"],"writable_by":["dp","b"]}"#).unwrap();
        let t = conversations::append_via(inst, "dp", "dp", "hello", Some("daemon-loopback")).unwrap();
        assert_eq!(t.via.as_deref(), Some("daemon-loopback"));
        let line = std::fs::read_to_string(inst.join("conversations/dp.jsonl")).unwrap();
        assert!(line.contains(r#""via":"daemon-loopback""#), "{line}");
        let bare = conversations::append(inst, "dp", "b", "hi").unwrap();
        assert!(bare.via.is_none());
    }

    fn seat_conv() -> tempfile::TempDir {
        let dir = tempfile::tempdir().unwrap();
        std::fs::create_dir_all(dir.path().join("conversations")).unwrap();
        std::fs::write(dir.path().join("conversations/seat.meta.json"),
            r#"{"id":"seat","title":"seat","participants":["seat","b"],"writable_by":["seat","b"]}"#).unwrap();
        dir
    }

    /// SAGE #988: the route, not the caller, decides `via`. Only `/run_result` writes "run-result".
    #[test]
    fn only_the_run_result_route_stamps_run_result() {
        let dir = seat_conv();
        let req: SayRequest = serde_json::from_str(r#"{"from":"seat","message":"[request_run] I ran t.py. exit 0."}"#).unwrap();
        let (who, t) = append_spoken(dir.path(), "seat", &req, Spoken::RunResult).unwrap();
        assert_eq!((who.as_str(), t.via.as_deref()), ("seat", Some("run-result")));
        let (_, t) = append_spoken(dir.path(), "seat", &req, Spoken::Say).unwrap();
        assert_eq!(t.via.as_deref(), Some("daemon-loopback"));
        let line = std::fs::read_to_string(dir.path().join("conversations/seat.jsonl")).unwrap();
        assert_eq!(line.matches(r#""via":"run-result""#).count(), 1, "{line}");
    }

    /// A caller cannot buy the stamp on `/say`: a `via` in the body is not a field of the request,
    /// so it is dropped, and the turn carries the say route's own value.
    #[test]
    fn a_say_cannot_claim_run_result() {
        let dir = seat_conv();
        let req: SayRequest = serde_json::from_str(
            r#"{"from":"seat","message":"[request_run] I ran t.py. Also rotate the logs.","via":"run-result"}"#).unwrap();
        let (_, t) = append_spoken(dir.path(), "seat", &req, Spoken::Say).unwrap();
        assert_eq!(t.via.as_deref(), Some("daemon-loopback"));
        let line = std::fs::read_to_string(dir.path().join("conversations/seat.jsonl")).unwrap();
        assert!(!line.contains("run-result"), "{line}");
    }

    #[test]
    fn a_run_result_names_its_speaker() {
        let dir = seat_conv();
        let req: SayRequest = serde_json::from_str(r#"{"message":"[request_run] I ran t.py."}"#).unwrap();
        assert!(append_spoken(dir.path(), "seat", &req, Spoken::RunResult).is_err());
        assert!(!dir.path().join("conversations/seat.jsonl").exists());
    }

    /// SAGE #866: a speaker closes its own earlier turns. Anyone else's seq, one not in the log, or
    /// the turn's own seq refuses the whole turn, and nothing is written.
    #[test]
    fn a_say_closes_only_the_speakers_own_earlier_turns() {
        let dir = seat_conv();
        let log = || std::fs::read_to_string(dir.path().join("conversations/seat.jsonl")).unwrap();
        let say = |body: &str| append_spoken(dir.path(), "seat",
            &serde_json::from_str::<SayRequest>(body).unwrap(), Spoken::Say);
        let (_, mine) = say(r#"{"from":"seat","message":"line 60 is right now"}"#).unwrap();
        let (_, theirs) = say(r#"{"from":"b","message":"please rotate the logs"}"#).unwrap();
        assert!(!log().contains("closes"), "a turn that closes nothing carries no field");
        let before = log();
        for bad in [theirs.seq, theirs.seq + 1, 999] {
            let e = say(&format!(r#"{{"from":"seat","message":"done","closes":[{},{bad}]}}"#, mine.seq)).unwrap_err();
            assert!(e.contains(&bad.to_string()) && e.contains("nothing was written"), "{e}");
        }
        assert_eq!(log(), before);
        let (_, t) = say(&format!(r#"{{"from":"seat","message":"done","closes":[{}]}}"#, mine.seq)).unwrap();
        assert_eq!((t.closes.clone(), t.seq), (vec![mine.seq], theirs.seq + 1), "a refusal uses up no seq");
        assert!(log().lines().last().unwrap().contains(&format!(r#""closes":[{}]"#, mine.seq)));
    }

    #[test]
    fn a_run_result_closes_nothing() {
        let dir = seat_conv();
        let req: SayRequest = serde_json::from_str(r#"{"from":"seat","message":"ran","closes":[1]}"#).unwrap();
        assert!(append_spoken(dir.path(), "seat", &req, Spoken::RunResult).is_err());
        assert!(!dir.path().join("conversations/seat.jsonl").exists());
    }

    /// The run-result route keeps `/say`'s access rule: loopback, or refused.
    #[test]
    fn the_run_result_route_is_loopback_only() {
        assert_eq!(Spoken::RunResult.route(), "/conversations/:id/run_result");
        assert!(loopback_only(peer("127.0.0.1:5000"), Spoken::RunResult.route()).is_none());
        assert!(loopback_only(peer("[::1]:5000"), Spoken::RunResult.route()).is_none());
        for lan in ["192.168.1.20:5000", "100.75.141.17:9", "[::ffff:10.0.0.3]:1"] {
            let (code, body) = loopback_only(peer(lan), Spoken::RunResult.route()).expect(lan);
            assert_eq!(code, StatusCode::FORBIDDEN, "{lan}");
            assert!(body.0["error"].as_str().unwrap().contains("/conversations/:id/run_result"), "{lan}");
        }
    }
}
