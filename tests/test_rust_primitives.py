from __future__ import annotations

from lnprototestv2.rust_primitives import RustPrimitiveClient

_ONE_KEY_HEX = "0000000000000000000000000000000000000000000000000000000000000001"


def test_rust_primitive_helper_derives_public_key() -> None:
    client = RustPrimitiveClient()
    try:
        public_key = client.derive_public_key(_ONE_KEY_HEX)
    finally:
        client.shutdown()

    assert (
        public_key
        == "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"
    )


def test_rust_primitive_helper_derives_xonly_public_key() -> None:
    client = RustPrimitiveClient()
    try:
        public_key = client.derive_xonly_public_key(_ONE_KEY_HEX)
    finally:
        client.shutdown()

    assert (
        public_key == "79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"
    )


def test_rust_primitive_helper_derives_bolt2_keyset_material() -> None:
    client = RustPrimitiveClient()
    try:
        material = client.bolt2_keyset_material(
            funding_secret_key=f"{0x20:064x}",
            revocation_secret_key=f"{0x21:064x}",
            payment_secret_key=f"{0x22:064x}",
            delayed_payment_secret_key=f"{0x23:064x}",
            htlc_secret_key=f"{0x24:064x}",
            shachain_seed="22" * 32,
        )
    finally:
        client.shutdown()

    assert (
        material.funding_pubkey
        == "03d30199d74fb5a22d47b6e054e2f378cedacffcb89904a61d75d0dbd407143e65"
    )
    assert len(bytes.fromhex(material.first_per_commitment_point)) == 33
    assert len(bytes.fromhex(material.second_per_commitment_point)) == 33


def test_rust_primitive_helper_builds_funding_script() -> None:
    client = RustPrimitiveClient()
    try:
        material = client.funding_script(
            local_funding_pubkey=(
                "030000000000000000000000000000000000000000000000000000000000000001"
            ),
            remote_funding_pubkey=(
                "020000000000000000000000000000000000000000000000000000000000000001"
            ),
        )
    finally:
        client.shutdown()

    assert material.witness_script.startswith("522102")
    assert material.witness_script.endswith("52ae")
    assert material.script_pubkey.startswith("0020")


def test_rust_primitive_helper_derives_legacy_channel_id() -> None:
    client = RustPrimitiveClient()
    try:
        channel_id = client.legacy_channel_id(
            funding_txid=(
                "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"
            ),
            funding_output_index=513,
        )
    finally:
        client.shutdown()

    assert channel_id == (
        "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1c1e"
    )


def test_rust_primitive_helper_signs_digest() -> None:
    client = RustPrimitiveClient()
    try:
        signature = client.sign_digest(
            secret_key=_ONE_KEY_HEX,
            digest="11" * 32,
        )
    finally:
        client.shutdown()

    assert len(bytes.fromhex(signature)) == 64


def test_rust_primitive_helper_builds_mutual_close_tx() -> None:
    funding_txid = "00" * 32
    client = RustPrimitiveClient()
    try:
        tx = client.mutual_close_tx(
            funding_txid=funding_txid,
            funding_output_index=0,
            funding_satoshis=100_000,
            fee_satoshis=200,
            local_funding_secret_key=f"{0x10:064x}",
            remote_funding_secret_key=f"{0x20:064x}",
            destination_secret_key=f"{0x99:064x}",
        )
    finally:
        client.shutdown()

    assert tx.startswith("02000000000101" + funding_txid)
    assert tx.endswith("00000000")
