"""Phase 0 smoke test verifying package import and version."""

import incidentiq


def test_package_exposes_version() -> None:
    assert incidentiq.__version__ == "0.1.0"
