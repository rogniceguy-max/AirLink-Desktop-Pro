//! Reusable Rust ADB TCP wire protocol core (`127.0.0.1:5037`).
//!
//! Designed with zero external runtime dependencies in its core library so it can
//! be embedded both as a Python extension (`--features python` via `maturin`)
//! and directly inside a future Tauri v2 backend without rewriting any protocol code.

use std::fs::File;
use std::io::{self, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::Path;
use std::time::{Duration, UNIX_EPOCH};

pub const SYNC_DATA_MAX: usize = 64 * 1024;

#[derive(Debug)]
pub enum AdbError {
    Io(io::Error),
    Protocol(String),
}

impl From<io::Error> for AdbError {
    fn from(err: io::Error) -> Self {
        Self::Io(err)
    }
}

impl std::fmt::Display for AdbError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Io(e) => write!(f, "ADB I/O error: {e}"),
            Self::Protocol(msg) => write!(f, "ADB protocol error: {msg}"),
        }
    }
}

impl std::error::Error for AdbError {}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SyncStat {
    pub mode: u32,
    pub size: u32,
    pub mtime: u32,
}

#[derive(Debug, Clone)]
pub struct AdbClient {
    pub host: String,
    pub port: u16,
}

impl Default for AdbClient {
    fn default() -> Self {
        Self {
            host: "127.0.0.1".to_string(),
            port: 5037,
        }
    }
}

impl AdbClient {
    pub fn new(host: impl Into<String>, port: u16) -> Self {
        Self {
            host: host.into(),
            port,
        }
    }

    fn connect_stream(&self, timeout: Duration) -> Result<TcpStream, AdbError> {
        let addr: SocketAddr = format!("{}:{}", self.host, self.port)
            .parse()
            .map_err(|e| AdbError::Protocol(format!("invalid address: {e}")))?;
        let stream = TcpStream::connect_timeout(&addr, timeout)?;
        stream.set_read_timeout(Some(timeout))?;
        stream.set_write_timeout(Some(timeout))?;
        Ok(stream)
    }

    pub fn host_command(&self, cmd: &str, timeout: Duration) -> Result<String, AdbError> {
        let mut stream = self.connect_stream(timeout)?;
        send_packet(&mut stream, cmd)?;
        read_status(&mut stream)?;
        read_length_prefixed(&mut stream)
    }

    pub fn devices_raw(&self, long_format: bool, timeout: Duration) -> Result<String, AdbError> {
        let cmd = if long_format {
            "host:devices-l"
        } else {
            "host:devices"
        };
        self.host_command(cmd, timeout)
    }

    pub fn mdns_services_raw(&self, timeout: Duration) -> Result<String, AdbError> {
        self.host_command("host:mdns:services", timeout)
    }

    pub fn connect_device(&self, addr: &str, timeout: Duration) -> Result<String, AdbError> {
        self.host_command(&format!("host:connect:{addr}"), timeout)
    }

    fn open_service(&self, serial: &str, service: &str, timeout: Duration) -> Result<TcpStream, AdbError> {
        let mut stream = self.connect_stream(timeout)?;
        let transport = if serial.is_empty() {
            "host:transport-any".to_string()
        } else {
            format!("host:transport:{serial}")
        };
        send_packet(&mut stream, &transport)?;
        read_status(&mut stream)?;
        send_packet(&mut stream, service)?;
        read_status(&mut stream)?;
        Ok(stream)
    }

    pub fn shell(&self, serial: &str, cmd: &str, timeout: Duration) -> Result<String, AdbError> {
        let mut stream = self.open_service(serial, &format!("shell:{cmd}"), timeout)?;
        let mut raw = Vec::new();
        stream.read_to_end(&mut raw)?;
        Ok(String::from_utf8_lossy(&raw).replace("\r\n", "\n"))
    }

    pub fn sync_stat(&self, serial: &str, remote_path: &str, timeout: Duration) -> Result<Option<SyncStat>, AdbError> {
        let mut stream = self.open_service(serial, "sync:", timeout)?;
        let path_bytes = remote_path.as_bytes();
        stream.write_all(b"STAT")?;
        stream.write_all(&(path_bytes.len() as u32).to_le_bytes())?;
        stream.write_all(path_bytes)?;

        let mut hdr = [0u8; 16];
        stream.read_exact(&mut hdr)?;
        let _ = stream.write_all(b"QUIT\0\0\0\0");

        if &hdr[0..4] != b"STAT" {
            return Err(AdbError::Protocol("unexpected STAT response".to_string()));
        }
        let mode = u32::from_le_bytes(hdr[4..8].try_into().unwrap());
        let size = u32::from_le_bytes(hdr[8..12].try_into().unwrap());
        let mtime = u32::from_le_bytes(hdr[12..16].try_into().unwrap());
        if mode == 0 && size == 0 && mtime == 0 {
            return Ok(None);
        }
        Ok(Some(SyncStat { mode, size, mtime }))
    }

    pub fn sync_send(
        &self,
        serial: &str,
        local_path: &Path,
        remote_path: &str,
        mode: u32,
        timeout: Duration,
    ) -> Result<u64, AdbError> {
        let mut file = File::open(local_path)?;
        let mtime = file
            .metadata()?
            .modified()
            .ok()
            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
            .map(|d| d.as_secs() as u32)
            .unwrap_or(0);

        let mut stream = self.open_service(serial, "sync:", timeout)?;
        let spec = format!("{remote_path},{mode}");
        stream.write_all(b"SEND")?;
        stream.write_all(&(spec.len() as u32).to_le_bytes())?;
        stream.write_all(spec.as_bytes())?;

        let mut buf = vec![0u8; SYNC_DATA_MAX];
        let mut total = 0u64;
        loop {
            let n = file.read(&mut buf)?;
            if n == 0 {
                break;
            }
            stream.write_all(b"DATA")?;
            stream.write_all(&(n as u32).to_le_bytes())?;
            stream.write_all(&buf[..n])?;
            total += n as u64;
        }
        stream.write_all(b"DONE")?;
        stream.write_all(&mtime.to_le_bytes())?;

        let mut resp = [0u8; 8];
        stream.read_exact(&mut resp)?;
        let _ = stream.write_all(b"QUIT\0\0\0\0");

        if &resp[0..4] == b"OKAY" {
            return Ok(total);
        }
        if &resp[0..4] == b"FAIL" {
            let msg_len = u32::from_le_bytes(resp[4..8].try_into().unwrap()) as usize;
            let mut msg = vec![0u8; msg_len];
            stream.read_exact(&mut msg)?;
            return Err(AdbError::Protocol(String::from_utf8_lossy(&msg).into_owned()));
        }
        Err(AdbError::Protocol("unexpected sync SEND response".to_string()))
    }
}

pub fn encode_packet(payload: &str) -> Vec<u8> {
    let raw = payload.as_bytes();
    let header = format!("{:04x}", raw.len());
    let mut out = Vec::with_capacity(4 + raw.len());
    out.extend_from_slice(header.as_bytes());
    out.extend_from_slice(raw);
    out
}

fn send_packet(stream: &mut TcpStream, payload: &str) -> Result<(), AdbError> {
    stream.write_all(&encode_packet(payload))?;
    Ok(())
}

fn read_status(stream: &mut TcpStream) -> Result<(), AdbError> {
    let mut status = [0u8; 4];
    stream.read_exact(&mut status)?;
    match &status {
        b"OKAY" => Ok(()),
        b"FAIL" => {
            let msg = read_length_prefixed(stream)?;
            Err(AdbError::Protocol(msg))
        }
        _ => Err(AdbError::Protocol(format!("unexpected status: {status:?}"))),
    }
}

fn read_length_prefixed(stream: &mut TcpStream) -> Result<String, AdbError> {
    let mut len_buf = [0u8; 4];
    stream.read_exact(&mut len_buf)?;
    let len_str = std::str::from_utf8(&len_buf)
        .map_err(|_| AdbError::Protocol("invalid hex length header".to_string()))?;
    let len = usize::from_str_radix(len_str, 16)
        .map_err(|_| AdbError::Protocol(format!("invalid hex length: {len_str}")))?;
    if len == 0 {
        return Ok(String::new());
    }
    let mut body = vec![0u8; len];
    stream.read_exact(&mut body)?;
    Ok(String::from_utf8_lossy(&body).into_owned())
}

#[cfg(feature = "python")]
mod py_bindings {
    use super::*;
    use pyo3::exceptions::PyRuntimeError;
    use pyo3::prelude::*;

    #[pyfunction]
    fn devices_raw(host: &str, port: u16, long_format: bool) -> PyResult<String> {
        let client = AdbClient::new(host, port);
        client
            .devices_raw(long_format, Duration::from_secs(4))
            .map_err(|e| PyRuntimeError::new_err(e.to_string()))
    }

    #[pyfunction]
    fn shell(host: &str, port: u16, serial: &str, cmd: &str, timeout_ms: u64) -> PyResult<String> {
        let client = AdbClient::new(host, port);
        client
            .shell(serial, cmd, Duration::from_millis(timeout_ms))
            .map_err(|e| PyRuntimeError::new_err(e.to_string()))
    }

    #[pymodule]
    fn airlink_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
        m.add_function(wrap_pyfunction!(devices_raw, m)?)?;
        m.add_function(wrap_pyfunction!(shell, m)?)?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;
    use std::thread;

    #[test]
    fn test_encode_packet() {
        assert_eq!(encode_packet("host:devices-l"), b"000ehost:devices-l");
    }

    #[test]
    fn test_mock_adb_devices_and_shell() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();

        let handle = thread::spawn(move || {
            // 1. Handle host:devices-l
            let (mut s1, _) = listener.accept().unwrap();
            let mut req = [0u8; 18];
            s1.read_exact(&mut req).unwrap();
            assert_eq!(&req, b"000ehost:devices-l");
            let payload = b"192.168.1.10:5555\tdevice product:xiaomi\n";
            s1.write_all(b"OKAY").unwrap();
            s1.write_all(format!("{:04x}", payload.len()).as_bytes()).unwrap();
            s1.write_all(payload).unwrap();

            // 2. Handle transport + shell
            let (mut s2, _) = listener.accept().unwrap();
            let mut t_req = [0u8; 36];
            s2.read_exact(&mut t_req).unwrap();
            assert_eq!(&t_req, b"0020host:transport:192.168.1.10:5555");
            s2.write_all(b"OKAY").unwrap();
            let mut sh_req = [0u8; 18];
            s2.read_exact(&mut sh_req).unwrap();
            assert_eq!(&sh_req, b"000eshell:echo ok!");
            s2.write_all(b"OKAY").unwrap();
            s2.write_all(b"ok!\r\n").unwrap();
        });

        let client = AdbClient::new("127.0.0.1", port);
        let devs = client.devices_raw(true, Duration::from_secs(2)).unwrap();
        assert!(devs.contains("192.168.1.10:5555"));

        let out = client
            .shell("192.168.1.10:5555", "echo ok!", Duration::from_secs(2))
            .unwrap();
        assert_eq!(out, "ok!\n");
        handle.join().unwrap();
    }
}
