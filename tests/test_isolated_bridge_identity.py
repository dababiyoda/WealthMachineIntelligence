"""Peer conformance (intake side): WealthMachine verifies an isolated sender.

The shared key lets any holder claim any identity. With the kernel's
isolated-identity layer, intake can tell DALEOBANKS's own workload key from
anyone else holding the shared secret — including WealthMachine itself.
"""
import pytest

from identity.pki import CertificateAuthority
from src.services import bridge_identity
from src.services.bridge_security import BridgeSecurityError, NonceCache, build_headers, SIGNING_KEY_ENV

BODY = b'{"id":"OPP-CONFORMANCE","schema_version":"1.1"}'


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv(SIGNING_KEY_ENV, "synthetic-conformance-key")


@pytest.fixture(scope="module")
def ca():
    return CertificateAuthority()


def test_intake_admits_daleobanks_signed_with_its_own_key(ca):
    dale, _ = ca.issue(bridge_identity.expected_spiffe_id("daleobanks"))
    headers = bridge_identity.attach_identity(
        build_headers(BODY, identity="daleobanks", schema_version="1.1"), BODY, dale)
    admitted = bridge_identity.verify_isolated(
        headers, BODY, nonce_cache=NonceCache(), trust_bundle_pem=ca.trust_bundle,
        expected_sender="daleobanks", expected_recipient="wealthmachine")
    assert admitted["identity_isolated"] == "true"


def test_a_shared_key_holder_cannot_impersonate_daleobanks_at_intake(ca):
    """The exact attack the ruling named: WMI holds the shared key, so with
    HMAC alone it could forge a daleobanks message. Its own certificate
    cannot carry that claim."""
    wmi, _ = ca.issue(bridge_identity.expected_spiffe_id("wealthmachine"))
    headers = build_headers(BODY, identity="daleobanks", schema_version="1.1")
    with pytest.raises(BridgeSecurityError, match="may not speak as"):
        bridge_identity.attach_identity(headers, BODY, wmi)


def test_a_foreign_ca_cannot_mint_daleobanks(ca):
    rogue = CertificateAuthority(common_name="Rogue")
    fake, _ = rogue.issue(bridge_identity.expected_spiffe_id("daleobanks"))
    headers = bridge_identity.attach_identity(
        build_headers(BODY, identity="daleobanks", schema_version="1.1"), BODY, fake)
    with pytest.raises(BridgeSecurityError, match="isolated identity refused"):
        bridge_identity.verify_isolated(headers, BODY, nonce_cache=NonceCache(),
                                        trust_bundle_pem=ca.trust_bundle)
