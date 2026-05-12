from __future__ import annotations

from typing import Any

from codecgen.normalize_bolt_schema import normalize_csv


def test_normalizer_collapses_bolt1_length_prefixed_fields() -> None:
    schema = _normalize_bolt1(_BOLT1_CSV)
    messages = _messages_by_name(schema)

    assert messages["init"]["fields"] == [
        {"name": "globalfeatures", "wire": "bytevec", "length": "gflen", "default": ""},
        {"name": "features", "wire": "bytevec", "length": "flen", "default": ""},
        {
            "name": "tlvs",
            "wire": "tlv_stream",
            "stream": "init_tlvs",
            "optional": True,
            "default": "",
        },
    ]
    assert messages["ping"]["fields"] == [
        {"name": "num_pong_bytes", "wire": "u16"},
        {"name": "ignored", "wire": "bytevec", "length": "byteslen", "default": ""},
    ]
    assert messages["pong"]["fields"] == [
        {"name": "ignored", "wire": "bytevec", "length": "byteslen", "default": ""},
    ]


def test_normalizer_keeps_bolt1_error_and_warning_channel_id_semantics() -> None:
    schema = _normalize_bolt1(_BOLT1_CSV)
    messages = _messages_by_name(schema)
    expected_fields = [
        {
            "name": "channel_id",
            "wire": "bytes",
            "source_type": "channel_id",
            "length": 32,
        },
        {"name": "data", "wire": "bytevec", "length": "len", "default": ""},
    ]

    assert messages["error"]["fields"] == expected_fields
    assert messages["warning"]["fields"] == expected_fields


def test_normalizer_keeps_only_referenced_tlv_streams() -> None:
    schema = _normalize_bolt1(_BOLT1_CSV)

    assert schema["tlv_streams"] == [
        {
            "name": "init_tlvs",
            "types": [
                {
                    "name": "networks",
                    "type": 1,
                    "fields": [
                        {
                            "name": "chains",
                            "wire": "vector",
                            "item_type": "chain_hash",
                            "count": "...",
                        }
                    ],
                }
            ],
        }
    ]


def test_normalizer_supports_small_bolt2_allowlisted_subset() -> None:
    schema = normalize_csv(
        _BOLT2_CSV,
        bolt="02-peer-protocol",
        source_repo="repo",
        source_revision="rev",
        source_file="02-peer-protocol.md",
        include_messages=("channel_ready", "channel_reestablish"),
    )
    messages = _messages_by_name(schema)

    assert list(messages) == ["channel_ready", "channel_reestablish"]
    assert messages["channel_ready"]["fields"][-1] == {
        "name": "tlvs",
        "wire": "tlv_stream",
        "stream": "channel_ready_tlvs",
        "optional": True,
        "default": "",
    }
    assert messages["channel_reestablish"]["fields"][-1] == {
        "name": "tlvs",
        "wire": "tlv_stream",
        "stream": "channel_reestablish_tlvs",
        "optional": True,
        "default": "",
    }
    assert [stream["name"] for stream in schema["tlv_streams"]] == [
        "channel_ready_tlvs",
        "channel_reestablish_tlvs",
    ]


def test_normalizer_resolves_symbolic_bolt4_failure_codes() -> None:
    schema = normalize_csv(
        "msgtype,temporary_node_failure,NODE|2\n"
        "msgtype,invalid_onion_version,BADONION|PERM|4\n",
        bolt="04-onion-routing",
        source_repo="repo",
        source_revision="rev",
        source_file="04-onion-routing.md",
    )
    messages = _messages_by_name(schema)

    assert messages["temporary_node_failure"]["type"] == 0x2002
    assert messages["invalid_onion_version"]["type"] == 0xC004


def test_normalizer_keeps_counted_signature_vectors_as_opaque_bytes() -> None:
    schema = normalize_csv(
        "msgtype,commitment_signed,132\n"
        "msgdata,commitment_signed,channel_id,channel_id,\n"
        "msgdata,commitment_signed,num_htlcs,u16,\n"
        "msgdata,commitment_signed,htlc_signature,signature,num_htlcs\n",
        bolt="02-peer-protocol",
        source_repo="repo",
        source_revision="rev",
        source_file="02-peer-protocol.md",
    )
    messages = _messages_by_name(schema)

    assert messages["commitment_signed"]["fields"][-1] == {
        "name": "htlc_signature",
        "wire": "fixed_vector",
        "source_type": "signature",
        "count": "num_htlcs",
        "item_length": 64,
    }


def test_normalizer_supports_bigsize_fields() -> None:
    schema = normalize_csv(
        "msgtype,example,999\nmsgdata,example,short_channel_id,bigsize,\n",
        bolt="07-routing-gossip",
        source_repo="repo",
        source_revision="rev",
        source_file="07-routing-gossip.md",
    )
    messages = _messages_by_name(schema)

    assert messages["example"]["fields"] == [
        {"name": "short_channel_id", "wire": "bigsize"}
    ]


def _normalize_bolt1(csv_text: str) -> dict[str, Any]:
    return normalize_csv(
        csv_text,
        bolt="01-messaging",
        source_repo="repo",
        source_revision="rev",
        source_file="01-messaging.md",
    )


def _messages_by_name(schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {message["name"]: message for message in schema["messages"]}


_BOLT1_CSV = """\
msgtype,init,16
msgdata,init,gflen,u16,
msgdata,init,globalfeatures,byte,gflen
msgdata,init,flen,u16,
msgdata,init,features,byte,flen
msgdata,init,tlvs,init_tlvs,
tlvtype,init_tlvs,networks,1
tlvdata,init_tlvs,networks,chains,chain_hash,...
tlvtype,n1,example,1
tlvdata,n1,example,data,byte,...
msgtype,error,17
msgdata,error,channel_id,channel_id,
msgdata,error,len,u16,
msgdata,error,data,byte,len
msgtype,warning,1
msgdata,warning,channel_id,channel_id,
msgdata,warning,len,u16,
msgdata,warning,data,byte,len
msgtype,ping,18
msgdata,ping,num_pong_bytes,u16,
msgdata,ping,byteslen,u16,
msgdata,ping,ignored,byte,byteslen
msgtype,pong,19
msgdata,pong,byteslen,u16,
msgdata,pong,ignored,byte,byteslen
"""

_BOLT2_CSV = """\
msgtype,channel_ready,36
msgdata,channel_ready,channel_id,channel_id,
msgdata,channel_ready,second_per_commitment_point,point,
msgdata,channel_ready,tlvs,channel_ready_tlvs,
tlvtype,channel_ready_tlvs,short_channel_id,1
tlvdata,channel_ready_tlvs,short_channel_id,alias,short_channel_id,
msgtype,channel_reestablish,136
msgdata,channel_reestablish,channel_id,channel_id,
msgdata,channel_reestablish,next_commitment_number,u64,
msgdata,channel_reestablish,next_revocation_number,u64,
msgdata,channel_reestablish,your_last_per_commitment_secret,byte,32
msgdata,channel_reestablish,my_current_per_commitment_point,point,
tlvtype,channel_reestablish_tlvs,next_funding,1
tlvdata,channel_reestablish_tlvs,next_funding,next_funding_txid,sha256,
tlvdata,channel_reestablish_tlvs,next_funding,retransmit_flags,byte,
"""
