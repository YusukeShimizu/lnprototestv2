use std::io::{Read, Write};
use std::net::{Shutdown, TcpStream, ToSocketAddrs};
use std::time::Duration;

use chacha20poly1305::aead::{Aead, KeyInit, Payload};
use chacha20poly1305::{ChaCha20Poly1305, Key, Nonce};
use hmac::{Hmac, Mac};
use rand::rngs::OsRng;
use secp256k1::{ecdh::SharedSecret, PublicKey, Secp256k1, SecretKey};
use sha2::{Digest, Sha256};
use thiserror::Error;

type HmacSha256 = Hmac<Sha256>;
type KeyBytes = [u8; 32];
type HandshakeKeys = (KeyBytes, KeyBytes, KeyBytes);
type ActThreeOutput = ([u8; ACT_THREE_SIZE], KeyBytes, KeyBytes, KeyBytes);

const PROTOCOL_NAME: &[u8] = b"Noise_XK_secp256k1_ChaChaPoly_SHA256";
const PROLOGUE: &[u8] = b"lightning";
const ACT_ONE_SIZE: usize = 50;
const ACT_TWO_SIZE: usize = 50;
const ACT_THREE_SIZE: usize = 66;
const TAG_SIZE: usize = 16;
const ENCRYPTED_LEN_SIZE: usize = 18;
const KEY_ROTATION_INTERVAL: u64 = 1000;

#[derive(Debug, Error)]
pub enum BrontideError {
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
    #[error("secp256k1 error: {0}")]
    Secp(#[from] secp256k1::Error),
    #[error("invalid hex: {0}")]
    Hex(#[from] hex::FromHexError),
    #[error("invalid act two length {0}")]
    ActTwoLength(usize),
    #[error("invalid handshake version {0}")]
    HandshakeVersion(u8),
    #[error("cipher authentication failed")]
    Cipher,
    #[error("no message before timeout")]
    NoMessage,
    #[error("message length exceeds BOLT8 maximum")]
    MessageTooLong,
}

pub struct BrontideStream {
    stream: TcpStream,
    send_key: [u8; 32],
    recv_key: [u8; 32],
    send_chaining_key: [u8; 32],
    recv_chaining_key: [u8; 32],
    send_nonce: u64,
    recv_nonce: u64,
}

impl BrontideStream {
    pub fn connect<A: ToSocketAddrs>(
        addr: A,
        local_secret_hex: &str,
        remote_pubkey_hex: &str,
    ) -> Result<Self, BrontideError> {
        let mut stream = TcpStream::connect(addr)?;
        let local_secret = secret_from_hex(local_secret_hex)?;
        let remote_pubkey = public_from_hex(remote_pubkey_hex)?;
        let (send_key, recv_key, chaining_key) =
            initiate_handshake(&mut stream, &local_secret, &remote_pubkey, None)?;
        Ok(Self {
            stream,
            send_key,
            recv_key,
            send_chaining_key: chaining_key,
            recv_chaining_key: chaining_key,
            send_nonce: 0,
            recv_nonce: 0,
        })
    }

    pub fn send_message(&mut self, payload: &[u8]) -> Result<(), BrontideError> {
        if payload.len() > u16::MAX.into() {
            return Err(BrontideError::MessageTooLong);
        }
        self.rotate_send_key_if_needed();
        let len = u16::try_from(payload.len())
            .map_err(|_| BrontideError::MessageTooLong)?
            .to_be_bytes();
        let encrypted_len = encrypt_with_ad(&self.send_key, self.send_nonce, &[], &len)?;
        self.send_nonce += 1;
        self.rotate_send_key_if_needed();
        let encrypted_payload = encrypt_with_ad(&self.send_key, self.send_nonce, &[], payload)?;
        self.send_nonce += 1;
        self.stream.write_all(&encrypted_len)?;
        self.stream.write_all(&encrypted_payload)?;
        self.stream.flush()?;
        Ok(())
    }

    pub fn recv_message(&mut self, timeout_seconds: Option<f64>) -> Result<Vec<u8>, BrontideError> {
        let previous_timeout = self.stream.read_timeout()?;
        self.stream
            .set_read_timeout(timeout_seconds.map(Duration::from_secs_f64))?;
        let result = self.recv_message_inner();
        self.stream.set_read_timeout(previous_timeout)?;
        result
    }

    pub fn close(&mut self) -> Result<(), BrontideError> {
        self.stream.shutdown(Shutdown::Both)?;
        Ok(())
    }

    fn recv_message_inner(&mut self) -> Result<Vec<u8>, BrontideError> {
        self.rotate_recv_key_if_needed();
        let encrypted_len = read_exact_timeout_aware(&mut self.stream, ENCRYPTED_LEN_SIZE)?;
        let len = decrypt_with_ad(&self.recv_key, self.recv_nonce, &[], &encrypted_len)?;
        self.recv_nonce += 1;
        let payload_len = usize::from(u16::from_be_bytes([len[0], len[1]]));
        self.rotate_recv_key_if_needed();
        let encrypted_payload = read_exact_timeout_aware(&mut self.stream, payload_len + TAG_SIZE)?;
        let payload = decrypt_with_ad(&self.recv_key, self.recv_nonce, &[], &encrypted_payload)?;
        self.recv_nonce += 1;
        Ok(payload)
    }

    fn rotate_send_key_if_needed(&mut self) {
        if self.send_nonce < KEY_ROTATION_INTERVAL {
            return;
        }
        let (ck, key) = hkdf(&self.send_chaining_key, &self.send_key);
        self.send_chaining_key = ck;
        self.send_key = key;
        self.send_nonce = 0;
    }

    fn rotate_recv_key_if_needed(&mut self) {
        if self.recv_nonce < KEY_ROTATION_INTERVAL {
            return;
        }
        let (ck, key) = hkdf(&self.recv_chaining_key, &self.recv_key);
        self.recv_chaining_key = ck;
        self.recv_key = key;
        self.recv_nonce = 0;
    }
}

pub fn initiate_handshake<W: Read + Write>(
    stream: &mut W,
    local_secret: &SecretKey,
    remote_pubkey: &PublicKey,
    fixed_ephemeral_secret: Option<SecretKey>,
) -> Result<HandshakeKeys, BrontideError> {
    let secp = Secp256k1::new();
    let local_pubkey = PublicKey::from_secret_key(&secp, local_secret);
    let mut state = HandshakeState::new(remote_pubkey);
    let ephemeral_secret = fixed_ephemeral_secret.unwrap_or_else(|| SecretKey::new(&mut OsRng));
    let act_one = state.write_act_one(&ephemeral_secret)?;
    stream.write_all(&act_one)?;
    let mut act_two = [0_u8; ACT_TWO_SIZE];
    stream.read_exact(&mut act_two)?;
    state.read_act_two(&ephemeral_secret, &act_two)?;
    let (act_three, send_key, recv_key, chaining_key) =
        state.write_act_three(local_secret, &local_pubkey)?;
    stream.write_all(&act_three)?;
    Ok((send_key, recv_key, chaining_key))
}

struct HandshakeState {
    chaining_key: [u8; 32],
    handshake_hash: [u8; 32],
    temp_key: Option<[u8; 32]>,
    remote_static_pubkey: PublicKey,
    remote_ephemeral_pubkey: Option<PublicKey>,
}

impl HandshakeState {
    fn new(remote_static_pubkey: &PublicKey) -> Self {
        let protocol_digest = sha256(PROTOCOL_NAME);
        let handshake_hash = sha256_join(&protocol_digest, PROLOGUE);
        let handshake_hash = sha256_join(&handshake_hash, &remote_static_pubkey.serialize());
        Self {
            chaining_key: protocol_digest,
            handshake_hash,
            temp_key: None,
            remote_static_pubkey: *remote_static_pubkey,
            remote_ephemeral_pubkey: None,
        }
    }

    fn write_act_one(
        &mut self,
        ephemeral_secret: &SecretKey,
    ) -> Result<[u8; ACT_ONE_SIZE], BrontideError> {
        let secp = Secp256k1::new();
        let ephemeral_pubkey = PublicKey::from_secret_key(&secp, ephemeral_secret);
        let ephemeral_pubkey_bytes = ephemeral_pubkey.serialize();
        self.mix_hash(&ephemeral_pubkey_bytes);
        let ss = ecdh(ephemeral_secret, &self.remote_static_pubkey);
        let (chaining_key, temp_key) = hkdf(&self.chaining_key, &ss);
        self.chaining_key = chaining_key;
        self.temp_key = Some(temp_key);
        let tag = self.encrypt_and_hash(&temp_key, 0, &[])?;
        let mut out = [0_u8; ACT_ONE_SIZE];
        out[0] = 0;
        out[1..34].copy_from_slice(&ephemeral_pubkey_bytes);
        out[34..].copy_from_slice(&tag);
        Ok(out)
    }

    fn read_act_two(
        &mut self,
        ephemeral_secret: &SecretKey,
        act_two: &[u8],
    ) -> Result<(), BrontideError> {
        if act_two.len() != ACT_TWO_SIZE {
            return Err(BrontideError::ActTwoLength(act_two.len()));
        }
        if act_two[0] != 0 {
            return Err(BrontideError::HandshakeVersion(act_two[0]));
        }
        let remote_ephemeral = PublicKey::from_slice(&act_two[1..34])?;
        self.mix_hash(&remote_ephemeral.serialize());
        let ss = ecdh(ephemeral_secret, &remote_ephemeral);
        let (chaining_key, temp_key) = hkdf(&self.chaining_key, &ss);
        self.chaining_key = chaining_key;
        decrypt_with_ad(&temp_key, 0, &self.handshake_hash, &act_two[34..])?;
        self.mix_hash(&act_two[34..]);
        self.temp_key = Some(temp_key);
        self.remote_ephemeral_pubkey = Some(remote_ephemeral);
        Ok(())
    }

    fn write_act_three(
        &mut self,
        local_secret: &SecretKey,
        local_pubkey: &PublicKey,
    ) -> Result<ActThreeOutput, BrontideError> {
        let temp_key = self.temp_key.ok_or(BrontideError::Cipher)?;
        let c = self.encrypt_and_hash(&temp_key, 1, &local_pubkey.serialize())?;
        let remote_ephemeral = self.remote_ephemeral_pubkey.ok_or(BrontideError::Cipher)?;
        let ss = ecdh(local_secret, &remote_ephemeral);
        let (chaining_key, temp_key) = hkdf(&self.chaining_key, &ss);
        self.chaining_key = chaining_key;
        let tag = encrypt_with_ad(&temp_key, 0, &self.handshake_hash, &[])?;
        let (send_key, recv_key) = hkdf(&self.chaining_key, &[]);
        let mut out = [0_u8; ACT_THREE_SIZE];
        out[0] = 0;
        out[1..50].copy_from_slice(&c);
        out[50..].copy_from_slice(&tag);
        Ok((out, send_key, recv_key, self.chaining_key))
    }

    fn encrypt_and_hash(
        &mut self,
        key: &[u8; 32],
        nonce: u64,
        plaintext: &[u8],
    ) -> Result<Vec<u8>, BrontideError> {
        let ciphertext = encrypt_with_ad(key, nonce, &self.handshake_hash, plaintext)?;
        self.mix_hash(&ciphertext);
        Ok(ciphertext)
    }

    fn mix_hash(&mut self, data: &[u8]) {
        self.handshake_hash = sha256_join(&self.handshake_hash, data);
    }
}

fn read_exact_timeout_aware(stream: &mut TcpStream, len: usize) -> Result<Vec<u8>, BrontideError> {
    let mut buf = vec![0_u8; len];
    match stream.read_exact(&mut buf) {
        Ok(()) => Ok(buf),
        Err(err)
            if matches!(
                err.kind(),
                std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
            ) =>
        {
            Err(BrontideError::NoMessage)
        }
        Err(err) => Err(BrontideError::Io(err)),
    }
}

fn secret_from_hex(value: &str) -> Result<SecretKey, BrontideError> {
    let bytes = hex::decode(value)?;
    Ok(SecretKey::from_slice(&bytes)?)
}

fn public_from_hex(value: &str) -> Result<PublicKey, BrontideError> {
    let bytes = hex::decode(value)?;
    Ok(PublicKey::from_slice(&bytes)?)
}

fn ecdh(secret: &SecretKey, public: &PublicKey) -> [u8; 32] {
    SharedSecret::new(public, secret).secret_bytes()
}

fn hkdf(salt: &[u8; 32], ikm: &[u8]) -> ([u8; 32], [u8; 32]) {
    let mut extract = <HmacSha256 as Mac>::new_from_slice(salt).expect("HMAC accepts any key size");
    extract.update(ikm);
    let prk = extract.finalize().into_bytes();

    let mut expand_one =
        <HmacSha256 as Mac>::new_from_slice(&prk).expect("HMAC accepts any key size");
    expand_one.update(&[1]);
    let t1 = expand_one.finalize().into_bytes();

    let mut expand_two =
        <HmacSha256 as Mac>::new_from_slice(&prk).expect("HMAC accepts any key size");
    expand_two.update(&t1);
    expand_two.update(&[2]);
    let t2 = expand_two.finalize().into_bytes();

    (t1.into(), t2.into())
}

fn encrypt_with_ad(
    key: &[u8; 32],
    nonce: u64,
    associated_data: &[u8],
    plaintext: &[u8],
) -> Result<Vec<u8>, BrontideError> {
    let cipher = ChaCha20Poly1305::new(Key::from_slice(key));
    cipher
        .encrypt(
            Nonce::from_slice(&bolt8_nonce(nonce)),
            Payload {
                msg: plaintext,
                aad: associated_data,
            },
        )
        .map_err(|_| BrontideError::Cipher)
}

fn decrypt_with_ad(
    key: &[u8; 32],
    nonce: u64,
    associated_data: &[u8],
    ciphertext: &[u8],
) -> Result<Vec<u8>, BrontideError> {
    let cipher = ChaCha20Poly1305::new(Key::from_slice(key));
    cipher
        .decrypt(
            Nonce::from_slice(&bolt8_nonce(nonce)),
            Payload {
                msg: ciphertext,
                aad: associated_data,
            },
        )
        .map_err(|_| BrontideError::Cipher)
}

fn bolt8_nonce(nonce: u64) -> [u8; 12] {
    let mut out = [0_u8; 12];
    out[4..].copy_from_slice(&nonce.to_le_bytes());
    out
}

fn sha256(data: &[u8]) -> [u8; 32] {
    Sha256::digest(data).into()
}

fn sha256_join(left: &[u8], right: &[u8]) -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(left);
    hasher.update(right);
    hasher.finalize().into()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[derive(Default)]
    struct MemoryStream {
        read: Vec<u8>,
        written: Vec<u8>,
    }

    impl Read for MemoryStream {
        fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
            if self.read.is_empty() {
                return Ok(0);
            }
            let count = buf.len().min(self.read.len());
            buf[..count].copy_from_slice(&self.read[..count]);
            self.read.drain(..count);
            Ok(count)
        }
    }

    impl Write for MemoryStream {
        fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
            self.written.extend_from_slice(buf);
            Ok(buf.len())
        }

        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    #[test]
    fn initiator_handshake_matches_bolt8_vector() {
        let local_secret =
            secret_from_hex("1111111111111111111111111111111111111111111111111111111111111111")
                .expect("local secret");
        let remote_pubkey =
            public_from_hex("028d7500dd4c12685d1f568b4c2b5048e8534b873319f3a8daa612b469132ec7f7")
                .expect("remote pubkey");
        let eph_secret =
            secret_from_hex("1212121212121212121212121212121212121212121212121212121212121212")
                .expect("ephemeral secret");
        let mut stream = MemoryStream {
            read: hex::decode("0002466d7fcae563e5cb09a0d1870bb580344804617879a14949cf22285f1bae3f276e2470b93aac583c9ef6eafca3f730ae").expect("act two"),
            written: Vec::new(),
        };

        let (send_key, recv_key, _) =
            initiate_handshake(&mut stream, &local_secret, &remote_pubkey, Some(eph_secret))
                .expect("handshake");

        assert_eq!(
            hex::encode(&stream.written[..ACT_ONE_SIZE]),
            "00036360e856310ce5d294e8be33fc807077dc56ac80d95d9cd4ddbd21325eff73f70df6086551151f58b8afe6c195782c6a",
        );
        assert_eq!(
            hex::encode(&stream.written[ACT_ONE_SIZE..]),
            "00b9e3a702e93e3a9948c2ed6e5fd7590a6e1c3a0344cfc9d5b57357049aa22355361aa02e55a8fc28fef5bd6d71ad0c38228dc68b1c466263b47fdf31e560e139ba",
        );
        assert_eq!(
            hex::encode(send_key),
            "969ab31b4d288cedf6218839b27a3e2140827047f2c0f01bf5c04435d43511a9",
        );
        assert_eq!(
            hex::encode(recv_key),
            "bb9020b8965f4df047e07f955f3c4b88418984aadc5cdb35096b9ea8fa5c3442",
        );
    }
}
