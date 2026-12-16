"""Temporary compatibility import; no independent identity implementation.

Canonical source: uniimente-kernel adapters/bridge_identity.py (boundary
package >= 0.1.3). Isolated asymmetric sender identity over the SR-001 v2
transport. At intake this organ can verify that a message was signed by the
registered DALEOBANKS workload key, not merely by a holder of the shared key.
Requiring it on the live intake route waits on workload-key provisioning, a
founder-gated custody/credential act not performed here.
"""
from adapters.bridge_identity import *  # noqa: F403
from adapters.bridge_identity import attach_identity, verify_isolated, expected_spiffe_id  # noqa: F401
