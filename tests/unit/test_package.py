import relayforge


def test_package_version_is_declared() -> None:
    assert relayforge.__version__ == "0.0.0"
