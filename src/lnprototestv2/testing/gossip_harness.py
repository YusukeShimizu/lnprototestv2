"""Helpers for constructing third-party BOLT7 gossip test channels."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from lnprototestv2.codecs import bolt7
from lnprototestv2.core import MessageCodec, ProtocolError, Runner
from lnprototestv2.rust_primitives import RustPrimitiveClient

_REGTEST_CHAIN_HASH = bytes.fromhex(
    "06226e46111a0b59caaf126043eb5bbf28c34f3a5e332a1fc7b2b73cf188910f"
)
_LOCAL_NODE_SECRET = f"{0x02:064x}"
_REMOTE_NODE_SECRET = f"{0x03:064x}"
_LOCAL_FUNDING_SECRET = f"{0x10:064x}"
_REMOTE_FUNDING_SECRET = f"{0x20:064x}"
_CLOSE_DESTINATION_SECRET = f"{0x99:064x}"
_FUNDING_SATOSHIS = 100_000
_CLOSING_FEE_SATOSHIS = 200
_DUMMY_FUNDING_TXID_DISPLAY = "11" * 32
_NODE_COUNT = 2
_MINIMUM_LIVE_FUNDING_HEIGHT = 102


@dataclass(frozen=True)
class GossipChannel:
    """A funded third-party channel plus signed BOLT7 messages for it."""

    short_channel_id: bytes
    short_channel_id_display: str
    funding_txid: str
    funding_txid_display: str
    funding_output_index: int
    funding_satoshis: int
    node_id_1: bytes
    node_id_2: bytes
    bitcoin_key_1: bytes
    bitcoin_key_2: bytes
    close_tx: str
    announcement_fields: dict[str, object]
    update_fields: dict[str, object]


@runtime_checkable
class _LiveGossipChain(Protocol):
    def block_height(self) -> int: ...

    def mine_blocks(self, count: int) -> None: ...

    def fund_witness_script(
        self,
        *,
        witness_script: str,
        script_pubkey: str,
        amount_satoshis: int,
    ) -> tuple[str, int]: ...

    def broadcast_raw_transaction(self, tx_hex: str) -> str: ...

    def transaction_position(self, txid: str) -> tuple[int, int]: ...


@runtime_checkable
class _DummyGossipNode(Protocol):
    def forget_gossip_channel(self, short_channel_id: bytes) -> None: ...


def prepare_gossip_channel(runner: Runner) -> GossipChannel:
    """Create a confirmed third-party 02<->03 gossip channel for a runner."""
    primitive = RustPrimitiveClient()
    try:
        material = _gossip_key_material(primitive)
        funding = _prepare_funding(runner, primitive, material)
        announcement_fields = _signed_channel_announcement(
            runner.codec,
            primitive,
            material,
            funding.short_channel_id,
        )
        update_fields = _signed_channel_update(
            runner.codec,
            primitive,
            material,
            funding.short_channel_id,
        )
        node_1 = material.nodes[0]
        node_2 = material.nodes[1]
        return GossipChannel(
            short_channel_id=funding.short_channel_id,
            short_channel_id_display=funding.short_channel_id_display,
            funding_txid=funding.funding_txid,
            funding_txid_display=funding.funding_txid_display,
            funding_output_index=funding.funding_output_index,
            funding_satoshis=_FUNDING_SATOSHIS,
            node_id_1=node_1.node_id,
            node_id_2=node_2.node_id,
            bitcoin_key_1=node_1.funding_pubkey,
            bitcoin_key_2=node_2.funding_pubkey,
            close_tx=funding.close_tx,
            announcement_fields=announcement_fields,
            update_fields=update_fields,
        )
    finally:
        primitive.shutdown()


def spend_gossip_channel_and_wait_for_forget(
    runner: Runner,
    channel: GossipChannel,
    *,
    delay_blocks: int = 12,
) -> None:
    """Spend a gossip funding output and advance past the BOLT7 forget delay."""
    if isinstance(runner.node, _DummyGossipNode):
        runner.chain.mine_blocks(delay_blocks + 1)
        runner.node.forget_gossip_channel(channel.short_channel_id)
        return
    if not isinstance(runner.chain, _LiveGossipChain):
        message = "runner chain cannot broadcast a gossip close transaction"
        raise ProtocolError(message)
    runner.chain.broadcast_raw_transaction(channel.close_tx)
    runner.chain.mine_blocks(delay_blocks + 1)


def encode_short_channel_id(
    block_height: int,
    tx_index: int,
    output_index: int,
) -> bytes:
    """Encode a BOLT short_channel_id from block, tx, and output indexes."""
    value = (block_height << 40) | (tx_index << 16) | output_index
    return value.to_bytes(8, byteorder="big")


@dataclass(frozen=True)
class _NodeMaterial:
    node_secret: str
    funding_secret: str
    node_id: bytes
    funding_pubkey: bytes


@dataclass(frozen=True)
class _GossipKeyMaterial:
    nodes: tuple[_NodeMaterial, _NodeMaterial]
    local_node: _NodeMaterial
    remote_node: _NodeMaterial


@dataclass(frozen=True)
class _FundingMaterial:
    short_channel_id: bytes
    short_channel_id_display: str
    funding_txid: str
    funding_txid_display: str
    funding_output_index: int
    close_tx: str


def _gossip_key_material(primitive: RustPrimitiveClient) -> _GossipKeyMaterial:
    local = _node_material(
        primitive,
        node_secret=_LOCAL_NODE_SECRET,
        funding_secret=_LOCAL_FUNDING_SECRET,
    )
    remote = _node_material(
        primitive,
        node_secret=_REMOTE_NODE_SECRET,
        funding_secret=_REMOTE_FUNDING_SECRET,
    )
    nodes = tuple(sorted((local, remote), key=lambda item: item.node_id))
    if len(nodes) != _NODE_COUNT:
        message = "expected exactly two gossip nodes"
        raise AssertionError(message)
    return _GossipKeyMaterial(
        nodes=(nodes[0], nodes[1]),
        local_node=local,
        remote_node=remote,
    )


def _node_material(
    primitive: RustPrimitiveClient,
    *,
    node_secret: str,
    funding_secret: str,
) -> _NodeMaterial:
    return _NodeMaterial(
        node_secret=node_secret,
        funding_secret=funding_secret,
        node_id=bytes.fromhex(primitive.derive_public_key(node_secret)),
        funding_pubkey=bytes.fromhex(primitive.derive_public_key(funding_secret)),
    )


def _prepare_funding(
    runner: Runner,
    primitive: RustPrimitiveClient,
    material: _GossipKeyMaterial,
) -> _FundingMaterial:
    if isinstance(runner.chain, _LiveGossipChain):
        return _prepare_live_funding(runner.chain, primitive, material)
    return _prepare_dummy_funding(primitive, material)


def _prepare_live_funding(
    chain: _LiveGossipChain,
    primitive: RustPrimitiveClient,
    material: _GossipKeyMaterial,
) -> _FundingMaterial:
    if chain.block_height() < _MINIMUM_LIVE_FUNDING_HEIGHT:
        chain.mine_blocks(_MINIMUM_LIVE_FUNDING_HEIGHT - chain.block_height())
    funding_script = primitive.funding_script(
        local_funding_pubkey=material.local_node.funding_pubkey.hex(),
        remote_funding_pubkey=material.remote_node.funding_pubkey.hex(),
    )
    funding_txid_display, funding_output_index = chain.fund_witness_script(
        witness_script=funding_script.witness_script,
        script_pubkey=funding_script.script_pubkey,
        amount_satoshis=_FUNDING_SATOSHIS,
    )
    chain.mine_blocks(6)
    block_height, tx_index = chain.transaction_position(funding_txid_display)
    funding_txid = _display_txid_to_wire_order(funding_txid_display)
    short_channel_id = encode_short_channel_id(
        block_height,
        tx_index,
        funding_output_index,
    )
    close_tx = primitive.mutual_close_tx(
        funding_txid=funding_txid,
        funding_output_index=funding_output_index,
        funding_satoshis=_FUNDING_SATOSHIS,
        fee_satoshis=_CLOSING_FEE_SATOSHIS,
        local_funding_secret_key=material.local_node.funding_secret,
        remote_funding_secret_key=material.remote_node.funding_secret,
        destination_secret_key=_CLOSE_DESTINATION_SECRET,
    )
    return _FundingMaterial(
        short_channel_id=short_channel_id,
        short_channel_id_display=_short_channel_id_display(
            block_height,
            tx_index,
            funding_output_index,
        ),
        funding_txid=funding_txid,
        funding_txid_display=funding_txid_display,
        funding_output_index=funding_output_index,
        close_tx=close_tx,
    )


def _prepare_dummy_funding(
    primitive: RustPrimitiveClient,
    material: _GossipKeyMaterial,
) -> _FundingMaterial:
    funding_txid = _display_txid_to_wire_order(_DUMMY_FUNDING_TXID_DISPLAY)
    close_tx = primitive.mutual_close_tx(
        funding_txid=funding_txid,
        funding_output_index=0,
        funding_satoshis=_FUNDING_SATOSHIS,
        fee_satoshis=_CLOSING_FEE_SATOSHIS,
        local_funding_secret_key=material.local_node.funding_secret,
        remote_funding_secret_key=material.remote_node.funding_secret,
        destination_secret_key=_CLOSE_DESTINATION_SECRET,
    )
    return _FundingMaterial(
        short_channel_id=encode_short_channel_id(103, 1, 0),
        short_channel_id_display="103x1x0",
        funding_txid=funding_txid,
        funding_txid_display=_DUMMY_FUNDING_TXID_DISPLAY,
        funding_output_index=0,
        close_tx=close_tx,
    )


def _signed_channel_announcement(
    codec: MessageCodec,
    primitive: RustPrimitiveClient,
    material: _GossipKeyMaterial,
    short_channel_id: bytes,
) -> dict[str, object]:
    node_1 = material.nodes[0]
    node_2 = material.nodes[1]
    fields: dict[str, object] = {
        "node_signature_1": bytes(64),
        "node_signature_2": bytes(64),
        "bitcoin_signature_1": bytes(64),
        "bitcoin_signature_2": bytes(64),
        "features": b"",
        "chain_hash": _REGTEST_CHAIN_HASH,
        "short_channel_id": short_channel_id,
        "node_id_1": node_1.node_id,
        "node_id_2": node_2.node_id,
        "bitcoin_key_1": node_1.funding_pubkey,
        "bitcoin_key_2": node_2.funding_pubkey,
    }
    payload = codec.encode(bolt7.ChannelAnnouncement.from_fields(fields))
    digest = _sha256d(payload[2 + 256 :]).hex()
    fields["node_signature_1"] = bytes.fromhex(
        primitive.sign_digest(secret_key=node_1.node_secret, digest=digest)
    )
    fields["node_signature_2"] = bytes.fromhex(
        primitive.sign_digest(secret_key=node_2.node_secret, digest=digest)
    )
    fields["bitcoin_signature_1"] = bytes.fromhex(
        primitive.sign_digest(secret_key=node_1.funding_secret, digest=digest)
    )
    fields["bitcoin_signature_2"] = bytes.fromhex(
        primitive.sign_digest(secret_key=node_2.funding_secret, digest=digest)
    )
    return fields


def _signed_channel_update(
    codec: MessageCodec,
    primitive: RustPrimitiveClient,
    material: _GossipKeyMaterial,
    short_channel_id: bytes,
) -> dict[str, object]:
    direction = 0 if material.local_node == material.nodes[0] else 1
    fields: dict[str, object] = {
        "signature": bytes(64),
        "chain_hash": _REGTEST_CHAIN_HASH,
        "short_channel_id": short_channel_id,
        "timestamp": int(time.time()),
        "message_flags": b"\x01",
        "channel_flags": bytes([direction]),
        "cltv_expiry_delta": 144,
        "htlc_minimum_msat": 0,
        "fee_base_msat": 1000,
        "fee_proportional_millionths": 10,
        "htlc_maximum_msat": 2_000_000,
    }
    payload = codec.encode(bolt7.ChannelUpdate.from_fields(fields))
    digest = _sha256d(payload[2 + 64 :]).hex()
    fields["signature"] = bytes.fromhex(
        primitive.sign_digest(secret_key=material.local_node.node_secret, digest=digest)
    )
    return fields


def _sha256d(payload: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(payload).digest()).digest()


def _display_txid_to_wire_order(txid: str) -> str:
    return bytes.fromhex(txid)[::-1].hex()


def _short_channel_id_display(
    block_height: int,
    tx_index: int,
    output_index: int,
) -> str:
    return f"{block_height}x{tx_index}x{output_index}"
