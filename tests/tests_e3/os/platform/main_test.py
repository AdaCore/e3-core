"""Tests for e3.os.platform."""

import logging

import pytest

import e3.os.platform

# CPU architecture bits
BITS_64 = 64


def test_system_info() -> None:
    """Compute SystemInfo and test the cache system."""
    s = e3.os.platform.SystemInfo
    s.reset_cache()
    platform_name = s.platform()
    os_version = s.os_version()
    assert s._platform == platform_name  # noqa: SLF001
    s._platform = "foo"  # noqa: SLF001
    assert s.platform() == "foo"
    s.reset_cache()
    assert s._platform is None  # noqa: SLF001
    assert s._os_version is None  # noqa: SLF001
    assert s.os_version() == os_version


@pytest.mark.parametrize(
    ("override", "expected_hostname"),
    [
        pytest.param(None, "foo", id="unset"),
        pytest.param("", "foo", id="empty"),
        pytest.param("bar", "bar", id="non-empty"),
    ],
)
def test_hostname(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    override: str | None,
    expected_hostname: str,
) -> None:
    """Test hostname detection and the E3_HOSTNAME override."""
    monkeypatch.delenv("E3_HOSTNAME", raising=False)
    s = e3.os.platform.SystemInfo
    try:
        s.reset_cache()
        hostname = s.hostname()
        s.reset_cache()
        assert s.hostname() == hostname
        real_uname = s.uname
        s.reset_cache()
        s.uname = e3.os.platform.Uname(
            system=real_uname.system,
            node="foo.example.net",
            release=real_uname.release,
            version=real_uname.version,
            machine=real_uname.machine,
            processor=real_uname.processor,
        )
        if override is not None:
            monkeypatch.setenv("E3_HOSTNAME", override)
        logger_name = "e3.os.platform"
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger=logger_name):
            assert s.hostname() == (expected_hostname, "example.net")
        records = [record for record in caplog.records if record.name == logger_name]
        if override == "":
            assert len(records) == 1
            assert records[0].levelno == logging.WARNING
            assert "E3_HOSTNAME is empty" in records[0].message
        else:
            assert not records
    finally:
        #  reset hostname() to the default value
        s.reset_cache()


def test_os_version_opensuse() -> None:
    """Test that openSUSE Tumbleweed (rolling release) is distinguished from SLES."""
    s = e3.os.platform.SystemInfo
    try:
        s.reset_cache()
        s.uname = e3.os.platform.Uname(
            system="Linux",
            node="localhost",
            release="6.12.6-1-default",
            version="#1 SMP PREEMPT_DYNAMIC",
            machine="x86_64",
            processor="x86_64",
        )
        s.ld_info = {
            "name": "openSUSE Tumbleweed",
            "major_version": "20260308",
            "version": "20260308",
        }
        version, kernel_version = s.os_version()
        assert version == "opensuse20260308"
        assert kernel_version == "6.12.6-1-default"
    finally:
        s.reset_cache()


def test_os_version_opensuse_leap() -> None:
    """Test that openSUSE Leap (stable release) is detected as opensuse."""
    s = e3.os.platform.SystemInfo
    try:
        s.reset_cache()
        s.uname = e3.os.platform.Uname(
            system="Linux",
            node="localhost",
            release="5.14.21-150600.23.47-default",
            version="#1 SMP PREEMPT_DYNAMIC",
            machine="x86_64",
            processor="x86_64",
        )
        s.ld_info = {
            "name": "openSUSE Leap",
            "major_version": "15",
            "version": "15.6",
        }
        version, kernel_version = s.os_version()
        assert version == "opensuse15"
        assert kernel_version == "5.14.21-150600.23.47-default"
    finally:
        s.reset_cache()


def test_os_version_sles() -> None:
    """Test that SLES is still detected as suse."""
    s = e3.os.platform.SystemInfo
    try:
        s.reset_cache()
        s.uname = e3.os.platform.Uname(
            system="Linux",
            node="localhost",
            release="5.14.21-150500.55.83-default",
            version="#1 SMP PREEMPT_DYNAMIC",
            machine="x86_64",
            processor="x86_64",
        )
        s.ld_info = {
            "name": "SUSE Linux Enterprise Server",
            "major_version": "15",
            "version": "15.5",
        }
        version, _kernel_version = s.os_version()
        assert version == "suse15"
    finally:
        s.reset_cache()


def test_cpu() -> None:
    """Simple test for CPU."""
    cpu = e3.os.platform.CPU.get("x86_64")
    assert cpu.as_dict()["bits"] == BITS_64


def test_os() -> None:
    """Simple test for OS."""
    os = e3.os.platform.OS.get("linux")
    assert os.as_dict()["dllext"] == ".so"

    e3.os.platform.KNOWLEDGE_BASE.os_info["vxworks"] = (
        e3.os.platform.KNOWLEDGE_BASE.os_info["linux"]
    )

    os = e3.os.platform.OS.get("vxworks", mode="rtp")
    assert os.as_dict()["exeext"] == ".vxe"
    os = e3.os.platform.OS.get("vxworks", version="6.8", mode="rtp")
    assert os.as_dict()["kernel_version"] == e3.os.platform.UNKNOWN
