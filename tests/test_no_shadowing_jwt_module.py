"""Supersedes tests/test_jwt_stub_cannot_authenticate.py (630a535, in history).

That file guarded an inert root `jwt.py` stub which shadowed real JWT code under
`COPY . .` and had once authenticated every bearer token. Main removed the stub
(e865a82). The effect still worth guarding: nothing at the import root may
shadow a JWT package again. WMI verifies tokens with python-jose (`jose`), so
both names are checked, and whichever is importable must not resolve to the
repository root.
"""
import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_no_root_module_shadows_a_jwt_package():
    for name in ("jwt", "jose"):
        assert not os.path.exists(os.path.join(ROOT, f"{name}.py")), name
        assert not os.path.isdir(os.path.join(ROOT, name)), name


def test_importable_jwt_packages_do_not_come_from_the_repository():
    for name in ("jwt", "jose"):
        spec = importlib.util.find_spec(name)
        if spec is None or spec.origin is None:
            continue
        assert not os.path.abspath(spec.origin).startswith(ROOT + os.sep), spec.origin


def test_wmi_token_verification_uses_jose():
    assert importlib.util.find_spec("jose") is not None
