from __future__ import annotations

from codecgen.pipeline import load_manifest
from lnprototestv2.codecs.generated import registry
from lnprototestv2.codecs.runtime import decode_bigsize, encode_bigsize


def test_manifest_lists_all_pinned_bolt_source_files() -> None:
    manifest = load_manifest()

    assert [target.source_file for target in manifest.targets] == [
        "00-introduction.md",
        "01-messaging.md",
        "02-peer-protocol.md",
        "03-transactions.md",
        "04-onion-routing.md",
        "05-onchain.md",
        "07-routing-gossip.md",
        "08-transport.md",
        "09-features.md",
        "10-dns-bootstrap.md",
        "11-payment-encoding.md",
        "12-offer-encoding.md",
    ]


def test_generated_registry_routes_lightning_bolts_but_excludes_onion_failures() -> (
    None
):
    assert "init" in registry.LIGHTNING_MESSAGE_NAMES
    assert "open_channel" in registry.LIGHTNING_MESSAGE_NAMES
    assert "channel_update" in registry.LIGHTNING_MESSAGE_NAMES

    assert "temporary_node_failure" in registry.ONION_FAILURE_MESSAGE_NAMES
    assert "temporary_node_failure" not in registry.LIGHTNING_MESSAGE_NAMES
    assert 0x2002 in registry.ONION_FAILURE_MESSAGE_TYPES
    assert 0x2002 not in registry.LIGHTNING_MESSAGE_TYPES


def test_bigsize_runtime_round_trips_boundary_values() -> None:
    for value in (0, 252, 253, 65_535, 65_536, 2**32, 2**64 - 1):
        encoded = encode_bigsize(value, field_name="short_channel_id")
        decoded, offset = decode_bigsize(encoded, 0, field_name="short_channel_id")

        assert decoded == value
        assert offset == len(encoded)
