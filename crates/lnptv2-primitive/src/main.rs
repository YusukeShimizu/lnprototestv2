use std::io::{self, BufRead, Write};

use ripemd::Ripemd160;
use secp256k1::{Keypair, Message, PublicKey, Scalar, Secp256k1, SecretKey, XOnlyPublicKey};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};

const SIGHASH_ALL: u32 = 1;
const MAX_COMMITMENT_SECRET_INDEX: u64 = 0xffff_ffff_ffff;
const LEGACY_COMMITMENT_WEIGHT: u64 = 724;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let stdin = io::stdin();
    let mut stdout = io::stdout().lock();
    let server = Server::new();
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

struct Server {
    secp: Secp256k1<secp256k1::All>,
}

impl Server {
    fn new() -> Self {
        Self {
            secp: Secp256k1::new(),
        }
    }

    fn handle(&self, request: &Value) -> Value {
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

    fn dispatch(&self, request: &Value) -> Result<Map<String, Value>, PrimitiveError> {
        let cmd = required_str(request, "cmd")?;
        match cmd {
            "derive_public_key" => self.derive_public_key(request),
            "derive_xonly_public_key" => self.derive_xonly_public_key(request),
            "bolt2_keyset_material" => self.bolt2_keyset_material(request),
            "funding_script" => self.funding_script(request),
            "legacy_channel_id" => self.legacy_channel_id(request),
            "sign_digest" => self.sign_digest(request),
            "mutual_close_tx" => self.mutual_close_tx(request),
            "funding_created_signature" => self.funding_created_signature(request),
            "closing_signed_signature" => self.closing_signed_signature(request),
            "shutdown" => Ok(Map::new()),
            other => Err(PrimitiveError::bad_request(format!(
                "unknown command {other:?}",
            ))),
        }
    }

    fn derive_public_key(&self, request: &Value) -> Result<Map<String, Value>, PrimitiveError> {
        let secret_key = secret_key(request)?;
        let public_key = PublicKey::from_secret_key(&self.secp, &secret_key);
        let mut response = Map::new();
        response.insert("public_key".to_owned(), json!(public_key.to_string()));
        Ok(response)
    }

    fn derive_xonly_public_key(
        &self,
        request: &Value,
    ) -> Result<Map<String, Value>, PrimitiveError> {
        let secret_key = secret_key(request)?;
        let keypair = Keypair::from_secret_key(&self.secp, &secret_key);
        let (xonly_public_key, parity) = XOnlyPublicKey::from_keypair(&keypair);
        let mut response = Map::new();
        response.insert(
            "xonly_public_key".to_owned(),
            json!(xonly_public_key.to_string()),
        );
        response.insert(
            "parity".to_owned(),
            json!(format!("{parity:?}").to_lowercase()),
        );
        Ok(response)
    }

    fn bolt2_keyset_material(&self, request: &Value) -> Result<Map<String, Value>, PrimitiveError> {
        let funding_secret_key = secret_key_for_field(request, "funding_secret_key")?;
        let revocation_secret_key = secret_key_for_field(request, "revocation_secret_key")?;
        let payment_secret_key = secret_key_for_field(request, "payment_secret_key")?;
        let delayed_payment_secret_key =
            secret_key_for_field(request, "delayed_payment_secret_key")?;
        let htlc_secret_key = secret_key_for_field(request, "htlc_secret_key")?;
        let shachain_seed = fixed_bytes::<32>(required_str(request, "shachain_seed")?)?;

        let mut response = Map::new();
        response.insert(
            "funding_pubkey".to_owned(),
            json!(public_key_hex(&self.secp, &funding_secret_key)),
        );
        response.insert(
            "revocation_basepoint".to_owned(),
            json!(public_key_hex(&self.secp, &revocation_secret_key)),
        );
        response.insert(
            "payment_basepoint".to_owned(),
            json!(public_key_hex(&self.secp, &payment_secret_key)),
        );
        response.insert(
            "delayed_payment_basepoint".to_owned(),
            json!(public_key_hex(&self.secp, &delayed_payment_secret_key)),
        );
        response.insert(
            "htlc_basepoint".to_owned(),
            json!(public_key_hex(&self.secp, &htlc_secret_key)),
        );
        response.insert(
            "first_per_commitment_point".to_owned(),
            json!(per_commitment_point_hex(&self.secp, &shachain_seed, 0)?),
        );
        response.insert(
            "second_per_commitment_point".to_owned(),
            json!(per_commitment_point_hex(&self.secp, &shachain_seed, 1)?),
        );
        Ok(response)
    }

    fn funding_script(&self, request: &Value) -> Result<Map<String, Value>, PrimitiveError> {
        let local_funding_pubkey =
            public_key_bytes(required_str(request, "local_funding_pubkey")?)?;
        let remote_funding_pubkey =
            public_key_bytes(required_str(request, "remote_funding_pubkey")?)?;
        let (first, second) = if local_funding_pubkey <= remote_funding_pubkey {
            (local_funding_pubkey, remote_funding_pubkey)
        } else {
            (remote_funding_pubkey, local_funding_pubkey)
        };
        let witness_script = multisig_2_of_2_script(&first, &second);
        let script_hash = sha256(&witness_script);
        let mut script_pubkey = Vec::with_capacity(34);
        script_pubkey.extend_from_slice(&[0x00, 0x20]);
        script_pubkey.extend_from_slice(&script_hash);

        let mut response = Map::new();
        response.insert(
            "witness_script".to_owned(),
            json!(hex::encode(witness_script)),
        );
        response.insert(
            "script_pubkey".to_owned(),
            json!(hex::encode(script_pubkey)),
        );
        Ok(response)
    }

    fn legacy_channel_id(&self, request: &Value) -> Result<Map<String, Value>, PrimitiveError> {
        let mut txid = fixed_bytes::<32>(required_str(request, "funding_txid")?)?;
        let output_index = required_u16(request, "funding_output_index")?;
        txid[31] ^= (output_index & 0xff) as u8;
        txid[30] ^= (output_index >> 8) as u8;

        let mut response = Map::new();
        response.insert("channel_id".to_owned(), json!(hex::encode(txid)));
        Ok(response)
    }

    fn sign_digest(&self, request: &Value) -> Result<Map<String, Value>, PrimitiveError> {
        let secret_key = secret_key_for_field(request, "secret_key")?;
        let digest = fixed_bytes::<32>(required_str(request, "digest")?)?;
        let message = Message::from_digest_slice(&digest)?;
        let signature = self
            .secp
            .sign_ecdsa(&message, &secret_key)
            .serialize_compact();

        let mut response = Map::new();
        response.insert("signature".to_owned(), json!(hex::encode(signature)));
        Ok(response)
    }

    fn mutual_close_tx(&self, request: &Value) -> Result<Map<String, Value>, PrimitiveError> {
        let funding_txid = fixed_bytes::<32>(required_str(request, "funding_txid")?)?;
        let funding_output_index = required_u32(request, "funding_output_index")?;
        let funding_satoshis = required_u64(request, "funding_satoshis")?;
        let fee_satoshis = required_u64(request, "fee_satoshis")?;
        let local_funding_secret_key = secret_key_for_field(request, "local_funding_secret_key")?;
        let remote_funding_secret_key = secret_key_for_field(request, "remote_funding_secret_key")?;
        let destination_secret_key = secret_key_for_field(request, "destination_secret_key")?;
        let local_funding_pubkey =
            PublicKey::from_secret_key(&self.secp, &local_funding_secret_key).serialize();
        let remote_funding_pubkey =
            PublicKey::from_secret_key(&self.secp, &remote_funding_secret_key).serialize();
        let (
            first_funding_pubkey,
            first_funding_secret_key,
            second_funding_pubkey,
            second_funding_secret_key,
        ) = if local_funding_pubkey <= remote_funding_pubkey {
            (
                local_funding_pubkey,
                local_funding_secret_key,
                remote_funding_pubkey,
                remote_funding_secret_key,
            )
        } else {
            (
                remote_funding_pubkey,
                remote_funding_secret_key,
                local_funding_pubkey,
                local_funding_secret_key,
            )
        };
        let witness_script = multisig_2_of_2_script(&first_funding_pubkey, &second_funding_pubkey);
        let output_value = funding_satoshis
            .checked_sub(fee_satoshis)
            .ok_or_else(|| PrimitiveError::bad_request("closing fee exceeds funding amount"))?;
        let destination_pubkey =
            PublicKey::from_secret_key(&self.secp, &destination_secret_key).serialize();
        let outputs = vec![TxOut {
            value: output_value,
            script_pubkey: p2wpkh_script(&destination_pubkey),
        }];
        let sequence = 0xffff_ffff;
        let lock_time = 0;
        let sighash = commitment_sighash(
            &funding_txid,
            funding_output_index,
            sequence,
            lock_time,
            funding_satoshis,
            &witness_script,
            &outputs,
        );
        let message = Message::from_digest_slice(&sighash)?;
        let first_signature = self
            .secp
            .sign_ecdsa(&message, &first_funding_secret_key)
            .serialize_der()
            .to_vec();
        let second_signature = self
            .secp
            .sign_ecdsa(&message, &second_funding_secret_key)
            .serialize_der()
            .to_vec();
        let tx = serialize_segwit_transaction(
            &funding_txid,
            funding_output_index,
            sequence,
            lock_time,
            &outputs,
            &[
                Vec::new(),
                signature_with_sighash_all(first_signature),
                signature_with_sighash_all(second_signature),
                witness_script,
            ],
        );

        let mut response = Map::new();
        response.insert("tx".to_owned(), json!(hex::encode(tx)));
        Ok(response)
    }

    fn funding_created_signature(
        &self,
        request: &Value,
    ) -> Result<Map<String, Value>, PrimitiveError> {
        let funding_txid = fixed_bytes::<32>(required_str(request, "funding_txid")?)?;
        let funding_output_index = required_u32(request, "funding_output_index")?;
        let funding_satoshis = required_u64(request, "funding_satoshis")?;
        let local_amount_msat = required_u64(request, "local_amount_msat")?;
        let remote_dust_limit_satoshis = required_u64(request, "remote_dust_limit_satoshis")?;
        let feerate_per_kw = required_u64(request, "feerate_per_kw")?;
        let local_funding_secret_key = secret_key_for_field(request, "local_funding_secret_key")?;
        let local_payment_secret_key = secret_key_for_field(request, "local_payment_secret_key")?;
        let local_funding_pubkey =
            public_key_bytes(required_str(request, "local_funding_pubkey")?)?;
        let remote_funding_pubkey =
            public_key_bytes(required_str(request, "remote_funding_pubkey")?)?;
        let local_payment_basepoint =
            public_key_bytes(required_str(request, "local_payment_basepoint")?)?;
        let remote_payment_basepoint =
            public_key_bytes(required_str(request, "remote_payment_basepoint")?)?;
        let remote_per_commitment_point =
            public_key_bytes(required_str(request, "remote_per_commitment_point")?)?;
        let option_static_remotekey = optional_bool(request, "option_static_remotekey")?;

        let (first_funding_pubkey, second_funding_pubkey) =
            if local_funding_pubkey <= remote_funding_pubkey {
                (local_funding_pubkey, remote_funding_pubkey)
            } else {
                (remote_funding_pubkey, local_funding_pubkey)
            };
        let witness_script = multisig_2_of_2_script(&first_funding_pubkey, &second_funding_pubkey);
        let to_remote_pubkey = if option_static_remotekey {
            local_payment_basepoint
        } else {
            tweaked_payment_pubkey(
                &self.secp,
                &local_payment_secret_key,
                &local_payment_basepoint,
                &remote_per_commitment_point,
            )?
        };
        let output_value = remote_commitment_to_remote_value(
            local_amount_msat,
            feerate_per_kw,
            remote_dust_limit_satoshis,
        );
        let outputs = match output_value {
            Some(value) => vec![TxOut {
                value,
                script_pubkey: p2wpkh_script(&to_remote_pubkey),
            }],
            None => Vec::new(),
        };
        let obscured =
            obscured_commitment_number(&local_payment_basepoint, &remote_payment_basepoint, 0);
        let sequence = 0x8000_0000 | ((obscured >> 24) as u32);
        let lock_time = 0x2000_0000 | ((obscured as u32) & 0x00ff_ffff);
        let sighash = commitment_sighash(
            &funding_txid,
            funding_output_index,
            sequence,
            lock_time,
            funding_satoshis,
            &witness_script,
            &outputs,
        );
        let message = Message::from_digest_slice(&sighash)?;
        let signature = self
            .secp
            .sign_ecdsa(&message, &local_funding_secret_key)
            .serialize_compact();

        let mut response = Map::new();
        response.insert("signature".to_owned(), json!(hex::encode(signature)));
        Ok(response)
    }

    fn closing_signed_signature(
        &self,
        request: &Value,
    ) -> Result<Map<String, Value>, PrimitiveError> {
        let funding_txid = fixed_bytes::<32>(required_str(request, "funding_txid")?)?;
        let funding_output_index = required_u32(request, "funding_output_index")?;
        let funding_satoshis = required_u64(request, "funding_satoshis")?;
        let fee_satoshis = required_u64(request, "fee_satoshis")?;
        let local_funding_secret_key = secret_key_for_field(request, "local_funding_secret_key")?;
        let local_funding_pubkey =
            public_key_bytes(required_str(request, "local_funding_pubkey")?)?;
        let remote_funding_pubkey =
            public_key_bytes(required_str(request, "remote_funding_pubkey")?)?;
        let local_shutdown_scriptpubkey =
            hex::decode(required_str(request, "local_shutdown_scriptpubkey")?)?;
        let (first_funding_pubkey, second_funding_pubkey) =
            if local_funding_pubkey <= remote_funding_pubkey {
                (local_funding_pubkey, remote_funding_pubkey)
            } else {
                (remote_funding_pubkey, local_funding_pubkey)
            };
        let witness_script = multisig_2_of_2_script(&first_funding_pubkey, &second_funding_pubkey);
        let output_value = funding_satoshis
            .checked_sub(fee_satoshis)
            .ok_or_else(|| PrimitiveError::bad_request("closing fee exceeds funding amount"))?;
        let outputs = vec![TxOut {
            value: output_value,
            script_pubkey: local_shutdown_scriptpubkey,
        }];
        let sighash = commitment_sighash(
            &funding_txid,
            funding_output_index,
            0xffff_ffff,
            0,
            funding_satoshis,
            &witness_script,
            &outputs,
        );
        let message = Message::from_digest_slice(&sighash)?;
        let signature = self
            .secp
            .sign_ecdsa(&message, &local_funding_secret_key)
            .serialize_compact();

        let mut response = Map::new();
        response.insert("signature".to_owned(), json!(hex::encode(signature)));
        Ok(response)
    }
}

#[derive(Debug)]
struct PrimitiveError {
    kind: String,
    message: String,
}

impl PrimitiveError {
    fn bad_request(message: impl Into<String>) -> Self {
        Self {
            kind: "bad_request".to_owned(),
            message: message.into(),
        }
    }
}

impl From<hex::FromHexError> for PrimitiveError {
    fn from(value: hex::FromHexError) -> Self {
        Self {
            kind: "bad_request".to_owned(),
            message: value.to_string(),
        }
    }
}

impl From<secp256k1::Error> for PrimitiveError {
    fn from(value: secp256k1::Error) -> Self {
        Self {
            kind: "primitive".to_owned(),
            message: value.to_string(),
        }
    }
}

impl From<secp256k1::scalar::OutOfRangeError> for PrimitiveError {
    fn from(value: secp256k1::scalar::OutOfRangeError) -> Self {
        Self {
            kind: "primitive".to_owned(),
            message: value.to_string(),
        }
    }
}

fn secret_key(request: &Value) -> Result<SecretKey, PrimitiveError> {
    secret_key_for_field(request, "secret_key")
}

fn secret_key_for_field(request: &Value, field: &str) -> Result<SecretKey, PrimitiveError> {
    let secret_key_hex = required_str(request, field)?;
    let bytes = hex::decode(secret_key_hex)?;
    let secret_key = SecretKey::from_slice(&bytes)?;
    Ok(secret_key)
}

fn public_key_hex(secp: &Secp256k1<secp256k1::All>, secret_key: &SecretKey) -> String {
    PublicKey::from_secret_key(secp, secret_key).to_string()
}

fn public_key_bytes(value: &str) -> Result<[u8; 33], PrimitiveError> {
    let bytes = fixed_bytes::<33>(value)?;
    PublicKey::from_slice(&bytes)?;
    Ok(bytes)
}

fn fixed_bytes<const N: usize>(value: &str) -> Result<[u8; N], PrimitiveError> {
    let bytes = hex::decode(value)?;
    bytes.try_into().map_err(|bytes: Vec<u8>| {
        PrimitiveError::bad_request(format!("expected {N} bytes, got {}", bytes.len()))
    })
}

fn required_u16(value: &Value, field: &str) -> Result<u16, PrimitiveError> {
    let number = required_u64(value, field)?;
    u16::try_from(number)
        .map_err(|_| PrimitiveError::bad_request(format!("{field:?} must fit in u16")))
}

fn required_u32(value: &Value, field: &str) -> Result<u32, PrimitiveError> {
    let number = required_u64(value, field)?;
    u32::try_from(number)
        .map_err(|_| PrimitiveError::bad_request(format!("{field:?} must fit in u32")))
}

fn required_u64(value: &Value, field: &str) -> Result<u64, PrimitiveError> {
    value
        .get(field)
        .and_then(Value::as_u64)
        .ok_or_else(|| PrimitiveError::bad_request(format!("missing integer field {field:?}")))
}

fn optional_bool(value: &Value, field: &str) -> Result<bool, PrimitiveError> {
    value
        .get(field)
        .map(|value| {
            value
                .as_bool()
                .ok_or_else(|| PrimitiveError::bad_request(format!("{field:?} must be a bool")))
        })
        .unwrap_or(Ok(false))
}

fn required_str<'a>(value: &'a Value, field: &str) -> Result<&'a str, PrimitiveError> {
    value
        .get(field)
        .and_then(Value::as_str)
        .ok_or_else(|| PrimitiveError::bad_request(format!("missing string field {field:?}")))
}

fn per_commitment_point_hex(
    secp: &Secp256k1<secp256k1::All>,
    shachain_seed: &[u8; 32],
    commitment_number: u64,
) -> Result<String, PrimitiveError> {
    let secret = per_commitment_secret(shachain_seed, commitment_number)?;
    Ok(public_key_hex(secp, &secret))
}

fn per_commitment_secret(
    shachain_seed: &[u8; 32],
    commitment_number: u64,
) -> Result<SecretKey, PrimitiveError> {
    if commitment_number > MAX_COMMITMENT_SECRET_INDEX {
        return Err(PrimitiveError::bad_request(
            "commitment number must fit in 48 bits",
        ));
    }
    let index = MAX_COMMITMENT_SECRET_INDEX - commitment_number;
    let mut secret = *shachain_seed;
    for bit in (0..=47).rev() {
        if (index & (1_u64 << bit)) != 0 {
            secret[(bit / 8) as usize] ^= 1 << (bit % 8);
            secret = sha256(&secret);
        }
    }
    Ok(SecretKey::from_slice(&secret)?)
}

fn multisig_2_of_2_script(first_pubkey: &[u8; 33], second_pubkey: &[u8; 33]) -> Vec<u8> {
    let mut script = Vec::with_capacity(71);
    script.push(0x52);
    script.push(0x21);
    script.extend_from_slice(first_pubkey);
    script.push(0x21);
    script.extend_from_slice(second_pubkey);
    script.push(0x52);
    script.push(0xae);
    script
}

fn tweaked_payment_pubkey(
    secp: &Secp256k1<secp256k1::All>,
    local_payment_secret_key: &SecretKey,
    local_payment_basepoint: &[u8; 33],
    remote_per_commitment_point: &[u8; 33],
) -> Result<[u8; 33], PrimitiveError> {
    let mut tweak_material = Vec::with_capacity(66);
    tweak_material.extend_from_slice(remote_per_commitment_point);
    tweak_material.extend_from_slice(local_payment_basepoint);
    let tweak = Scalar::from_be_bytes(sha256(&tweak_material))?;
    let tweaked_secret = (*local_payment_secret_key).add_tweak(&tweak)?;
    Ok(PublicKey::from_secret_key(secp, &tweaked_secret).serialize())
}

fn remote_commitment_to_remote_value(
    local_amount_msat: u64,
    feerate_per_kw: u64,
    remote_dust_limit_satoshis: u64,
) -> Option<u64> {
    let commitment_fee = feerate_per_kw * LEGACY_COMMITMENT_WEIGHT / 1000;
    let value = local_amount_msat / 1000;
    let value = value.checked_sub(commitment_fee)?;
    (value >= remote_dust_limit_satoshis).then_some(value)
}

fn obscured_commitment_number(
    opener_payment_basepoint: &[u8; 33],
    non_opener_payment_basepoint: &[u8; 33],
    commitment_number: u64,
) -> u64 {
    let mut material = Vec::with_capacity(66);
    material.extend_from_slice(opener_payment_basepoint);
    material.extend_from_slice(non_opener_payment_basepoint);
    let digest = sha256(&material);
    let obscurer = u64::from_be_bytes([
        0, 0, digest[26], digest[27], digest[28], digest[29], digest[30], digest[31],
    ]);
    commitment_number ^ obscurer
}

#[derive(Clone)]
struct TxOut {
    value: u64,
    script_pubkey: Vec<u8>,
}

fn p2wpkh_script(pubkey: &[u8; 33]) -> Vec<u8> {
    let pubkey_hash = hash160(pubkey);
    let mut script = Vec::with_capacity(22);
    script.push(0x00);
    script.push(0x14);
    script.extend_from_slice(&pubkey_hash);
    script
}

fn signature_with_sighash_all(mut signature: Vec<u8>) -> Vec<u8> {
    signature.push(SIGHASH_ALL as u8);
    signature
}

fn serialize_segwit_transaction(
    funding_txid: &[u8; 32],
    funding_output_index: u32,
    sequence: u32,
    lock_time: u32,
    outputs: &[TxOut],
    witness_stack: &[Vec<u8>],
) -> Vec<u8> {
    let mut tx = Vec::new();
    tx.extend_from_slice(&2_i32.to_le_bytes());
    tx.extend_from_slice(&[0x00, 0x01]);
    encode_varint(1, &mut tx);
    tx.extend_from_slice(funding_txid);
    tx.extend_from_slice(&funding_output_index.to_le_bytes());
    encode_varint(0, &mut tx);
    tx.extend_from_slice(&sequence.to_le_bytes());
    encode_varint(outputs.len() as u64, &mut tx);
    for output in outputs {
        tx.extend_from_slice(&output.value.to_le_bytes());
        encode_varint(output.script_pubkey.len() as u64, &mut tx);
        tx.extend_from_slice(&output.script_pubkey);
    }
    encode_varint(witness_stack.len() as u64, &mut tx);
    for item in witness_stack {
        encode_varint(item.len() as u64, &mut tx);
        tx.extend_from_slice(item);
    }
    tx.extend_from_slice(&lock_time.to_le_bytes());
    tx
}

fn commitment_sighash(
    funding_txid: &[u8; 32],
    funding_output_index: u32,
    sequence: u32,
    lock_time: u32,
    funding_satoshis: u64,
    witness_script: &[u8],
    outputs: &[TxOut],
) -> [u8; 32] {
    let mut outpoint = Vec::with_capacity(36);
    outpoint.extend_from_slice(funding_txid);
    outpoint.extend_from_slice(&funding_output_index.to_le_bytes());
    let hash_prevouts = sha256d(&outpoint);
    let hash_sequence = sha256d(&sequence.to_le_bytes());

    let mut serialized_outputs = Vec::new();
    for output in outputs {
        serialized_outputs.extend_from_slice(&output.value.to_le_bytes());
        encode_varint(output.script_pubkey.len() as u64, &mut serialized_outputs);
        serialized_outputs.extend_from_slice(&output.script_pubkey);
    }
    let hash_outputs = sha256d(&serialized_outputs);

    let mut script_code = Vec::new();
    encode_varint(witness_script.len() as u64, &mut script_code);
    script_code.extend_from_slice(witness_script);

    let mut preimage = Vec::new();
    preimage.extend_from_slice(&2_i32.to_le_bytes());
    preimage.extend_from_slice(&hash_prevouts);
    preimage.extend_from_slice(&hash_sequence);
    preimage.extend_from_slice(&outpoint);
    preimage.extend_from_slice(&script_code);
    preimage.extend_from_slice(&funding_satoshis.to_le_bytes());
    preimage.extend_from_slice(&sequence.to_le_bytes());
    preimage.extend_from_slice(&hash_outputs);
    preimage.extend_from_slice(&lock_time.to_le_bytes());
    preimage.extend_from_slice(&SIGHASH_ALL.to_le_bytes());
    sha256d(&preimage)
}

fn encode_varint(value: u64, target: &mut Vec<u8>) {
    if value < 0xfd {
        target.push(value as u8);
    } else if value <= 0xffff {
        target.push(0xfd);
        target.extend_from_slice(&(value as u16).to_le_bytes());
    } else if value <= 0xffff_ffff {
        target.push(0xfe);
        target.extend_from_slice(&(value as u32).to_le_bytes());
    } else {
        target.push(0xff);
        target.extend_from_slice(&value.to_le_bytes());
    }
}

fn sha256(data: &[u8]) -> [u8; 32] {
    Sha256::digest(data).into()
}

fn sha256d(data: &[u8]) -> [u8; 32] {
    sha256(&sha256(data))
}

fn hash160(data: &[u8]) -> [u8; 20] {
    let sha = Sha256::digest(data);
    Ripemd160::digest(sha).into()
}

#[cfg(test)]
mod tests {
    use super::*;

    const ONE_SECRET: &str = "0000000000000000000000000000000000000000000000000000000000000001";

    #[test]
    fn derives_compressed_public_key() {
        let request = json!({"cmd": "derive_public_key", "secret_key": ONE_SECRET});
        let response = Server::new().dispatch(&request).expect("derive public key");

        assert_eq!(
            response["public_key"],
            json!("0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"),
        );
    }

    #[test]
    fn derives_xonly_public_key() {
        let request = json!({"cmd": "derive_xonly_public_key", "secret_key": ONE_SECRET});
        let response = Server::new().dispatch(&request).expect("derive xonly key");

        assert_eq!(
            response["xonly_public_key"],
            json!("79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"),
        );
    }

    #[test]
    fn derives_bolt2_keyset_material() {
        let request = json!({
            "cmd": "bolt2_keyset_material",
            "funding_secret_key": "0000000000000000000000000000000000000000000000000000000000000020",
            "revocation_secret_key": "0000000000000000000000000000000000000000000000000000000000000021",
            "payment_secret_key": "0000000000000000000000000000000000000000000000000000000000000022",
            "delayed_payment_secret_key": "0000000000000000000000000000000000000000000000000000000000000023",
            "htlc_secret_key": "0000000000000000000000000000000000000000000000000000000000000024",
            "shachain_seed": "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
        });
        let response = Server::new()
            .dispatch(&request)
            .expect("derive BOLT2 material");

        assert_eq!(
            response["funding_pubkey"],
            json!("03d30199d74fb5a22d47b6e054e2f378cedacffcb89904a61d75d0dbd407143e65"),
        );
        assert_eq!(
            response["first_per_commitment_point"],
            json!("0288a618cb6027c3218a37cbe9e882379f17d87d03f6e99d0b60292478d2aded06"),
        );
    }

    #[test]
    fn builds_funding_script_with_sorted_keys() {
        let request = json!({
            "cmd": "funding_script",
            "local_funding_pubkey": "030000000000000000000000000000000000000000000000000000000000000001",
            "remote_funding_pubkey": "020000000000000000000000000000000000000000000000000000000000000001",
        });
        let response = Server::new()
            .dispatch(&request)
            .expect("build funding script");

        assert_eq!(
            response["witness_script"],
            json!("52210200000000000000000000000000000000000000000000000000000000000000012103000000000000000000000000000000000000000000000000000000000000000152ae"),
        );
        assert_eq!(
            response["script_pubkey"],
            json!("00206121eace9660bd28c6302bb225867adbd422c9e657498bb80198485a0c479a4e"),
        );
    }

    #[test]
    fn derives_legacy_channel_id() {
        let request = json!({
            "cmd": "legacy_channel_id",
            "funding_txid": "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f",
            "funding_output_index": 513,
        });
        let response = Server::new().dispatch(&request).expect("derive channel id");

        assert_eq!(
            response["channel_id"],
            json!("000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1c1e"),
        );
    }

    #[test]
    fn signs_digest_with_compact_signature() {
        let request = json!({
            "cmd": "sign_digest",
            "secret_key": ONE_SECRET,
            "digest": "1111111111111111111111111111111111111111111111111111111111111111",
        });
        let response = Server::new().dispatch(&request).expect("sign digest");
        let signature = response["signature"].as_str().expect("signature");

        assert_eq!(signature.len(), 128);
    }

    #[test]
    fn builds_mutual_close_tx() {
        let request = json!({
            "cmd": "mutual_close_tx",
            "funding_txid": "0000000000000000000000000000000000000000000000000000000000000000",
            "funding_output_index": 0,
            "funding_satoshis": 100000,
            "fee_satoshis": 200,
            "local_funding_secret_key": "0000000000000000000000000000000000000000000000000000000000000010",
            "remote_funding_secret_key": "0000000000000000000000000000000000000000000000000000000000000020",
            "destination_secret_key": "0000000000000000000000000000000000000000000000000000000000000099",
        });
        let response = Server::new()
            .dispatch(&request)
            .expect("build mutual close");
        let tx = response["tx"].as_str().expect("tx");

        assert!(tx.starts_with("02000000000101"));
        assert!(tx.ends_with("00000000"));
    }
}
