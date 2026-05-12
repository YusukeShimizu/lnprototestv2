use std::collections::HashMap;
use std::io::{self, BufRead, Write};

use lnptv2_bolt8_transport::brontide::{BrontideError, BrontideStream};
use serde_json::{json, Map, Value};

struct Server {
    sessions: HashMap<String, BrontideStream>,
    next_session_id: u64,
}

impl Server {
    fn new() -> Self {
        Self {
            sessions: HashMap::new(),
            next_session_id: 1,
        }
    }

    fn handle(&mut self, request: &Value) -> Value {
        let id = request.get("id").cloned().unwrap_or(Value::Null);
        match self.dispatch(request) {
            Ok(mut response) => {
                response.insert("id".to_owned(), id);
                response.insert("ok".to_owned(), json!(true));
                Value::Object(response)
            }
            Err(error) => json!({
                "id": id,
                "ok": false,
                "kind": error.kind,
                "error": error.message,
            }),
        }
    }

    fn dispatch(&mut self, request: &Value) -> Result<Map<String, Value>, WireError> {
        let cmd = required_str(request, "cmd")?;
        match cmd {
            "connect" => self.connect(request),
            "send_raw" => self.send_raw(request),
            "recv_raw" => self.recv_raw(request),
            "expect_no_message" => self.expect_no_message(request),
            "close" => self.close(request),
            "shutdown" => Ok(Map::new()),
            other => Err(WireError::bad_request(format!("unknown command {other:?}"))),
        }
    }

    fn connect(&mut self, request: &Value) -> Result<Map<String, Value>, WireError> {
        let host = required_str(request, "host")?;
        let port = required_u16(request, "port")?;
        let local_privkey = required_str(request, "local_privkey")?;
        let remote_pubkey = required_str(request, "remote_pubkey")?;
        let stream = BrontideStream::connect((host, port), local_privkey, remote_pubkey)?;
        let session_id = self.next_session_id.to_string();
        self.next_session_id += 1;
        self.sessions.insert(session_id.clone(), stream);
        let mut response = Map::new();
        response.insert("session_id".to_owned(), json!(session_id));
        Ok(response)
    }

    fn send_raw(&mut self, request: &Value) -> Result<Map<String, Value>, WireError> {
        let session_id = required_str(request, "session_id")?;
        let payload_hex = required_str(request, "payload_hex")?;
        let payload = hex::decode(payload_hex)?;
        self.session(session_id)?.send_message(&payload)?;
        Ok(Map::new())
    }

    fn recv_raw(&mut self, request: &Value) -> Result<Map<String, Value>, WireError> {
        let session_id = required_str(request, "session_id")?;
        let timeout_seconds = optional_f64(request, "timeout_seconds")?;
        let payload = self.session(session_id)?.recv_message(timeout_seconds)?;
        let mut response = Map::new();
        response.insert("payload_hex".to_owned(), json!(hex::encode(payload)));
        Ok(response)
    }

    fn expect_no_message(&mut self, request: &Value) -> Result<Map<String, Value>, WireError> {
        match self.recv_raw(request) {
            Ok(_) => Err(WireError {
                kind: "unexpected_message".to_owned(),
                message: "expected no message, received raw payload".to_owned(),
            }),
            Err(error) if error.kind == "no_message" => Ok(Map::new()),
            Err(error) => Err(error),
        }
    }

    fn close(&mut self, request: &Value) -> Result<Map<String, Value>, WireError> {
        let session_id = required_str(request, "session_id")?;
        if let Some(mut session) = self.sessions.remove(session_id) {
            let _ = session.close();
        }
        Ok(Map::new())
    }

    fn session(&mut self, session_id: &str) -> Result<&mut BrontideStream, WireError> {
        self.sessions
            .get_mut(session_id)
            .ok_or_else(|| WireError::bad_request(format!("unknown session {session_id:?}")))
    }
}

#[derive(Debug)]
struct WireError {
    kind: String,
    message: String,
}

impl WireError {
    fn bad_request(message: impl Into<String>) -> Self {
        Self {
            kind: "bad_request".to_owned(),
            message: message.into(),
        }
    }
}

impl From<BrontideError> for WireError {
    fn from(value: BrontideError) -> Self {
        let kind = match value {
            BrontideError::NoMessage => "no_message",
            _ => "transport",
        };
        Self {
            kind: kind.to_owned(),
            message: value.to_string(),
        }
    }
}

impl From<hex::FromHexError> for WireError {
    fn from(value: hex::FromHexError) -> Self {
        Self {
            kind: "bad_request".to_owned(),
            message: value.to_string(),
        }
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let stdin = io::stdin();
    let mut stdout = io::stdout().lock();
    let mut server = Server::new();
    for line in stdin.lock().lines() {
        let line = line?;
        if line.trim().is_empty() {
            continue;
        }
        let request: Value = match serde_json::from_str(&line) {
            Ok(request) => request,
            Err(error) => {
                writeln!(
                    stdout,
                    "{}",
                    json!({"id": Value::Null, "ok": false, "kind": "bad_json", "error": error.to_string()}),
                )?;
                stdout.flush()?;
                continue;
            }
        };
        let shutdown = request.get("cmd").and_then(Value::as_str) == Some("shutdown");
        let response = server.handle(&request);
        writeln!(stdout, "{response}")?;
        stdout.flush()?;
        if shutdown {
            break;
        }
    }
    Ok(())
}

fn required_str<'a>(value: &'a Value, field: &str) -> Result<&'a str, WireError> {
    value
        .get(field)
        .and_then(Value::as_str)
        .ok_or_else(|| WireError::bad_request(format!("missing string field {field:?}")))
}

fn required_u16(value: &Value, field: &str) -> Result<u16, WireError> {
    let value = value
        .get(field)
        .and_then(Value::as_u64)
        .ok_or_else(|| WireError::bad_request(format!("missing integer field {field:?}")))?;
    u16::try_from(value).map_err(|_| WireError::bad_request(format!("{field:?} must fit in u16")))
}

fn optional_f64(value: &Value, field: &str) -> Result<Option<f64>, WireError> {
    value
        .get(field)
        .map(|value| {
            value
                .as_f64()
                .ok_or_else(|| WireError::bad_request(format!("{field:?} must be a number")))
        })
        .transpose()
}
