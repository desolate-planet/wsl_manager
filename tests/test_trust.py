"""Tool trust detection, the fix script, and certificate chain parsing and judging.

The chain fixtures in tests/data are real `chain_script` output captured against example.com and badssl.com.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from certsync import trust
from certsync.trust import (
    SYSTEM_BUNDLE,
    ChainCert,
    ChainReport,
    assess_tools,
    common_name,
    fix_script,
    judge_chain,
    parse_chain,
    parse_kv,
    same_name,
    split_url,
)
from tests.conftest import cert

DATA = Path(__file__).parent / "data"
GIT_SH = Path(r"C:\Program Files\Git\usr\bin\sh.exe")


def facts(**kw) -> dict[str, str]:
    base = {"bundle": "yes", "curl": "yes", "git": "yes", "git_cainfo": "", "python": "yes", "python_certifi": "",
            "requests_ca": "", "ssl_cert_file": "", "node": "no", "node_extra": "", "java": "no",
            "java_syncs": "no", "synced": "52", "java_ours": "0", "profile": "no"}
    base.update(kw)
    return base


def status_of(kv) -> dict[str, str]:
    return {t.tool: t.status for t in assess_tools(kv)}


# ---------------------------------------------------------------- tools

def test_parse_kv_ignores_noise():
    assert parse_kv("a=1\nwarning: noisy profile\nb = x=y\n") == {"a": "1", "b": "x=y"}


def test_plain_distro_is_all_ok_or_absent():
    assert status_of(facts()) == {"curl": "ok", "git": "ok", "python": "ok", "node": "absent", "java": "absent"}


def test_certifi_python_uses_its_own_list_until_pointed_at_the_system_store():
    kv = facts(python_certifi="/usr/lib/python3/dist-packages/certifi/cacert.pem")
    py = next(t for t in assess_tools(kv) if t.tool == "python")
    assert (py.status, py.fixable) == ("own", True)
    assert status_of({**kv, "requests_ca": SYSTEM_BUNDLE})["python"] == "ok"


def test_node_needs_extra_ca_certs():
    assert status_of(facts(node="yes"))["node"] == "own"
    assert status_of(facts(node="yes", node_extra=SYSTEM_BUNDLE))["node"] == "ok"


@pytest.mark.parametrize("kw, expected", [
    ({"java": "yes"}, "own"),
    ({"java": "yes", "java_ours": "51"}, "own"),               # one certificate short
    ({"java": "yes", "java_ours": "52"}, "ok"),
    ({"java": "yes", "java_syncs": "yes"}, "ok"),              # ca-certificates-java keeps it in sync itself
])
def test_java_keystore(kw, expected):
    assert status_of(facts(**kw))["java"] == expected


def test_git_with_its_own_ca_file_is_flagged_but_not_auto_fixed():
    g = next(t for t in assess_tools(facts(git_cainfo="/opt/corp/ca.pem")) if t.tool == "git")
    assert (g.status, g.fixable) == ("own", False) and "/opt/corp/ca.pem" in g.detail


def test_fixes_we_made_are_marked_for_undo():
    tools = {t.tool: t for t in assess_tools(facts(node="yes", node_extra=SYSTEM_BUNDLE, profile="yes"))}
    assert tools["node"].by_us and not tools["curl"].by_us


# ---------------------------------------------------------------- fix script

def test_fix_script_rejects_unknown_or_empty_selection():
    with pytest.raises(ValueError):
        fix_script({"curl"})
    with pytest.raises(ValueError):
        fix_script(set())


def test_fix_script_contents():
    s = fix_script({"python", "node", "java"})
    assert s.startswith("set -e\n")
    for var in ("REQUESTS_CA_BUNDLE", "SSL_CERT_FILE", "PIP_CERT", "NODE_EXTRA_CA_CERTS"):
        assert f"export {var}={SYSTEM_BUNDLE}" in s
    assert "keytool -importcert -noprompt -cacerts" in s and trust.JAVA_ALIAS in s
    assert "NODE_EXTRA" not in fix_script({"python"})


@pytest.mark.skipif(not GIT_SH.exists(), reason="needs Git for Windows' sh to run the script")
def test_fix_script_is_idempotent_and_keeps_other_lines(tmp_path, monkeypatch):
    profile = tmp_path / "wsl-certsync.sh"
    profile.write_text("export KEEP_ME=1\nexport NODE_EXTRA_CA_CERTS=/old/path\n")
    monkeypatch.setattr(trust, "PROFILE_FILE", profile.as_posix())
    env = {**os.environ, "PATH": f"{GIT_SH.parent};{os.environ['PATH']}"}
    for tools in ({"python", "node"}, {"python", "node"}, {"node"}):
        subprocess.run([str(GIT_SH), "-s"], input=fix_script(tools).encode(), check=True, env=env, timeout=30)
    lines = profile.read_text().splitlines()
    assert lines[0].startswith("# Written by WSL CertSync")
    assert lines.count("export KEEP_ME=1") == 1
    assert lines.count(f"export NODE_EXTRA_CA_CERTS={SYSTEM_BUNDLE}") == 1
    assert lines.count(f"export REQUESTS_CA_BUNDLE={SYSTEM_BUNDLE}") == 1
    assert "/old/path" not in profile.read_text()
    assert sum(line.startswith("# Written") for line in lines) == 1


# ---------------------------------------------------------------- names and URLs

@pytest.mark.parametrize("url, expected", [
    ("https://registry.corp.example/v2/", ("registry.corp.example", 443)),
    ("registry.corp.example:8443", ("registry.corp.example", 8443)),
    ("http://intranet", ("intranet", 443)),
])
def test_split_url(url, expected):
    assert split_url(url) == expected


@pytest.mark.parametrize("url", ["ftp://x.example", "https://", "https://bad host", "https://x.example;reboot"])
def test_split_url_rejects(url):
    with pytest.raises(ValueError):
        split_url(url)


def test_windows_and_openssl_spellings_of_a_name_match():
    windows = "CN=Corp Root CA G3, O=Example Corp, L=Leeds, S=West Yorkshire, C=GB"
    openssl = "CN=Corp Root CA G3,O=Example Corp,L=Leeds,ST=West Yorkshire,C=GB"
    assert same_name(windows, openssl)
    assert not same_name(windows, "CN=Other Root,O=Example Corp,C=GB")
    assert common_name(openssl) == "Corp Root CA G3"


# ---------------------------------------------------------------- real chains

def load(name: str) -> ChainReport:
    host = {"example": "example.com"}.get(name, f"{name}.badssl.com")
    return parse_chain(host, 443, (DATA / f"chain_{name}.txt").read_text(encoding="utf-8"))


def test_parse_real_chain():
    rep = load("example")
    assert (rep.verify_code, rep.verify_text, rep.error) == (0, "ok", "")
    assert [common_name(c.subject) for c in rep.certs][:2] == ["example.com", "Cloudflare TLS Issuing ECC CA 3"]
    assert all(len(c.sha1) == 40 and c.not_after.endswith("GMT") for c in rep.certs)
    assert same_name(rep.certs[0].issuer, rep.certs[1].subject)


@pytest.mark.parametrize("name, trusted, headline, problem_role", [
    ("example", True, "Trusted", None),
    ("expired", False, "Certificate has expired", "server"),
    ("wrong", False, "Certificate is for a different name", "server"),
    ("self-signed", False, "Server uses a self-signed certificate", "server"),
    ("untrusted-root", False, "Neither Windows nor this distro trusts the root", "root"),
])
def test_judge_real_chains(name, trusted, headline, problem_role):
    v = judge_chain(load(name), windows=[])
    assert (v.trusted, v.headline) == (trusted, headline)
    assert [n.role for n in v.nodes if n.problem] == ([problem_role] if problem_role else [])
    assert not v.can_sync


def test_root_trusted_by_windows_but_not_the_distro_can_be_synced():
    windows = [cert("7890C893", "CN=BadSSL Untrusted Root Certificate Authority, O=BadSSL, L=San Francisco, "
                                "S=California, C=US")]
    v = judge_chain(load("untrusted-root"), windows)
    assert v.headline == "Windows trusts this root, this distro does not" and v.can_sync
    root = v.nodes[-1]
    assert (root.role, root.in_windows, root.in_distro, root.problem) == ("root", True, False, True)


def test_root_not_sent_by_server_is_looked_up_by_issuer_name():
    rep = ChainReport("corp.example", 443, [ChainCert("CN=corp.example", "CN=Corp Root CA G3,O=Example Corp,C=GB")],
                      verify_code=20, verify_text="unable to get local issuer certificate")
    v = judge_chain(rep, [cert("AA", "CN=Corp Root CA G3, O=Example Corp, C=GB")])
    assert [n.role for n in v.nodes] == ["server", "root"] and v.can_sync
    assert v.nodes[-1].not_after == ""


def test_missing_openssl_is_explained():
    rep = parse_chain("x.example", 443, "error=openssl is not installed in this distro\n")
    v = judge_chain(rep, [])
    assert not v.trusted and "openssl" in v.advice and v.nodes == []


def test_unreachable_host():
    rep = parse_chain("x.example", 443, "verify=\nstderr=connect:errno=111\n")
    assert rep.error == "connect:errno=111"


@pytest.mark.skipif(not shutil.which("sh", path=str(GIT_SH.parent)), reason="needs Git for Windows' sh")
def test_chain_script_is_valid_shell():
    subprocess.run([str(GIT_SH), "-n"], input=trust.chain_script("example.com", 443).encode(), check=True)
    subprocess.run([str(GIT_SH), "-n"], input=trust.TOOLS_SCRIPT.encode(), check=True)
    subprocess.run([str(GIT_SH), "-n"], input=trust.UNDO_SCRIPT.encode(), check=True)
