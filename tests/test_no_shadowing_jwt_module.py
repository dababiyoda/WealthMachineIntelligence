"""Supersedes tests/test_jwt_stub_cannot_authenticate.py (630a535, in history).

That file guarded an inert root `jwt.py` stub which shadowed PyJWT under
`COPY . .` and had once authenticated every bearer token. Main removed the stub
(e865a82). The effect still worth guarding: nothing at the import root may
shadow the real `jwt` package again.
"""
import os

import jwt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_no_root_module_shadows_pyjwt():
    assert not os.path.exists(os.path.join(ROOT, "jwt.py"))
    assert not os.path.isdir(os.path.join(ROOT, "jwt"))
    assert hasattr(jwt, "PyJWTError"), "imported jwt is not PyJWT"
