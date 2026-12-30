"""Which tools in a distro actually use the synced certificates, and why a TLS connection is or is not trusted.

Pure functions only: the scripts that gather the facts are built here, run by ``backend``, and their output is
parsed and judged here.
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .backend import DEST_DIR

SYSTEM_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"
PROFILE_FILE = "/etc/profile.d/wsl-certsync.sh"
TOOLS = ("curl", "git", "python", "node", "java")
FIXABLE = ("python", "node", "java")
JAVA_ALIAS = "wsl-certsync-"
JAVA_STOREPASS = "changeit"   # the JDK default; a changed password makes the fix fail with a clear error

# ---------------------------------------------------------------- tools

TOOLS_SCRIPT = f"""
B={SYSTEM_BUNDLE}
have() {{ command -v "$1" >/dev/null 2>&1 && echo yes || echo no; }}
echo "bundle=$([ -s "$B" ] && echo yes || echo no)"
echo "curl=$(have curl)"
echo "git=$(have git)"
echo "git_cainfo=$(git config --get http.sslCAInfo 2>/dev/null)"
PY=$(command -v python3 2>/dev/null)
echo "python=$([ -n "$PY" ] && echo yes || echo no)"
[ -n "$PY" ] && echo "python_certifi=$("$PY" -c 'import certifi; print(certifi.where())' 2>/dev/null)"
echo "requests_ca=${{REQUESTS_CA_BUNDLE:-}}"
echo "ssl_cert_file=${{SSL_CERT_FILE:-}}"
echo "node=$(have node)"
echo "node_extra=${{NODE_EXTRA_CA_CERTS:-}}"
echo "java=$(have keytool)"
echo "java_syncs=$([ -x /etc/ca-certificates/update.d/jks-keystore ] && echo yes || echo no)"
echo "synced=$(ls {DEST_DIR}/*.crt 2>/dev/null | wc -l)"
command -v keytool >/dev/null 2>&1 && \\
  echo "java_ours=$(keytool -list -cacerts -storepass {JAVA_STOREPASS} 2>/dev/null | grep -ci '^{JAVA_ALIAS}')"
echo "profile=$([ -f {PROFILE_FILE} ] && echo yes || echo no)"
"""


@dataclass
class ToolTrust:
    """Whether one tool trusts the certificates synced from Windows."""

    tool: str
    status: str            # ok | own (uses its own store, not wired up) | absent
    detail: str
    fixable: bool = False
    by_us: bool = False      # OK because of a WSL CertSync fix (Undo applies)


def parse_kv(text: str) -> dict[str, str]:
    """``key=value`` lines into a dict; other lines are ignored."""
    out = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def assess_tools(kv: dict[str, str]) -> list[ToolTrust]:
    """Judge each tool from the facts `TOOLS_SCRIPT` printed. Absent tools are included, so the UI can say so."""
    yes = lambda k: kv.get(k) == "yes"  # noqa: E731
    ours = yes("profile")
    bundle_env = {kv.get("requests_ca"), kv.get("ssl_cert_file")} & {SYSTEM_BUNDLE}
    out = []

    if not yes("curl"):
        out.append(ToolTrust("curl", "absent", "not installed"))
    else:
        out.append(ToolTrust("curl", "ok", "uses the system store"))

    if not yes("git"):
        out.append(ToolTrust("git", "absent", "not installed"))
    elif kv.get("git_cainfo") and kv["git_cainfo"] != SYSTEM_BUNDLE:
        out.append(ToolTrust("git", "own", f"http.sslCAInfo points at {kv['git_cainfo']}; change it by hand"))
    else:
        out.append(ToolTrust("git", "ok", "uses the system store"))

    if not yes("python"):
        out.append(ToolTrust("python", "absent", "not installed"))
    elif bundle_env:
        out.append(ToolTrust("python", "ok", "REQUESTS_CA_BUNDLE points at the system store", by_us=ours))
    elif kv.get("python_certifi"):
        out.append(ToolTrust("python", "own", "pip and requests use certifi's own list", fixable=True))
    else:
        out.append(ToolTrust("python", "ok", "uses the system store (no certifi)"))

    if not yes("node"):
        out.append(ToolTrust("node", "absent", "not installed"))
    elif kv.get("node_extra"):
        out.append(ToolTrust("node", "ok", f"NODE_EXTRA_CA_CERTS={kv['node_extra']}", by_us=ours))
    else:
        out.append(ToolTrust("node", "own", "Node uses its built-in CA list", fixable=True))

    synced = int(kv.get("synced") or 0)
    imported = int(kv.get("java_ours") or 0)
    if not yes("java"):
        out.append(ToolTrust("java", "absent", "not installed"))
    elif yes("java_syncs"):
        out.append(ToolTrust("java", "ok", "ca-certificates-java keeps the keystore in sync"))
    elif synced and imported >= synced:
        out.append(ToolTrust("java", "ok", f"{imported} certificates imported into the keystore", by_us=True))
    else:
        out.append(ToolTrust("java", "own", f"keystore has {imported} of {synced} synced certificates", fixable=True))
    return out


def fix_script(tools: set[str]) -> str:
    """Root shell script that wires the chosen tools to the system store. Safe to run again.

    Python and Node get environment variables in ``PROFILE_FILE``, which login shells read. Java gets the synced
    certificates imported into its keystore under ``wsl-certsync-<thumbprint>`` aliases.
    """
    bad = set(tools) - set(FIXABLE)
    if bad or not tools:
        raise ValueError(f"cannot fix: {sorted(bad) or 'nothing selected'}")
    lines = ["set -e"]
    env = []
    if "python" in tools:
        env += [f"export REQUESTS_CA_BUNDLE={SYSTEM_BUNDLE}", f"export SSL_CERT_FILE={SYSTEM_BUNDLE}",
                f"export PIP_CERT={SYSTEM_BUNDLE}"]
    if "node" in tools:
        env += [f"export NODE_EXTRA_CA_CERTS={SYSTEM_BUNDLE}"]
    if env:
        keep = f"grep -v -e '^# Written by WSL CertSync' {_grep_exclusions(env)} {PROFILE_FILE} 2>/dev/null || true"
        lines += [f"OLD=$({keep})",
                  f"{{ echo '# Written by WSL CertSync. Delete this file to undo.'; "
                  f"[ -n \"$OLD\" ] && echo \"$OLD\"; printf '%s\\n' {' '.join(shlex.quote(e) for e in env)}; }}"
                  f" > {PROFILE_FILE}.tmp",
                  f"mv {PROFILE_FILE}.tmp {PROFILE_FILE}", f"chmod 644 {PROFILE_FILE}"]
    if "java" in tools:
        lines += [f"for f in {DEST_DIR}/*.crt; do",
                  '  [ -e "$f" ] || continue',
                  f'  a="{JAVA_ALIAS}$(basename "$f" .crt)"',
                  f'  keytool -delete -cacerts -storepass {JAVA_STOREPASS} -alias "$a" >/dev/null 2>&1 || true',
                  f'  keytool -importcert -noprompt -cacerts -storepass {JAVA_STOREPASS} -alias "$a" -file "$f"'
                  " >/dev/null",
                  "done"]
    return "\n".join(lines) + "\n"


def _grep_exclusions(env: list[str]) -> str:
    """grep -e options that drop earlier lines setting the same variables, so re-running does not duplicate them."""
    names = [e.split()[1].split("=")[0] for e in env]
    return " ".join(f"-e {shlex.quote('^export ' + n + '=')}" for n in names)


UNDO_SCRIPT = f"""
rm -f {PROFILE_FILE}
if command -v keytool >/dev/null 2>&1; then
  keytool -list -cacerts -storepass {JAVA_STOREPASS} 2>/dev/null | sed -n 's/^\\({JAVA_ALIAS}[^,]*\\),.*/\\1/p' |
  while read -r a; do keytool -delete -cacerts -storepass {JAVA_STOREPASS} -alias "$a" >/dev/null 2>&1 || true; done
fi
"""


# ---------------------------------------------------------------- certificate chain

@dataclass
class ChainCert:
    """One certificate the server presented."""

    subject: str
    issuer: str
    sha1: str = ""
    not_after: str = ""

    @property
    def self_signed(self) -> bool:
        """True for a root certificate, whose issuer is itself."""
        return same_name(self.subject, self.issuer)


@dataclass
class ChainReport:
    """What a TLS handshake from inside a distro showed."""

    host: str
    port: int
    certs: list[ChainCert] = field(default_factory=list)   # as served, server certificate first
    verify_code: int | None = None
    verify_text: str = ""
    root_in_distro: str = ""     # SHA1 of the distro's copy of the root, "" if it has none
    error: str = ""


@dataclass
class ChainNode:
    """One link drawn in the chain viewer."""

    role: str                    # server | intermediate | root
    subject: str
    issuer: str = ""
    not_after: str = ""
    in_windows: bool | None = None   # None: not applicable (only the root is looked up)
    in_distro: bool | None = None
    problem: bool = False


@dataclass
class ChainVerdict:
    """Plain-language answer for the chain viewer."""

    trusted: bool
    headline: str
    advice: str
    nodes: list[ChainNode]
    can_sync: bool = False       # the root is trusted by Windows but missing in the distro


def split_url(url: str) -> tuple[str, int]:
    """Host and port from an https URL (or a bare host[:port]). Raises ValueError for anything unsafe."""
    parts = urlsplit(url if "://" in url else f"https://{url}")
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise ValueError("enter an https:// address")
    host, port = parts.hostname, parts.port or 443
    if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host):
        raise ValueError("invalid host name")
    return host, port


def chain_script(host: str, port: int) -> str:
    """Script that does a TLS handshake with openssl and prints every certificate it was given.

    It goes through the distro's https_proxy when one is set, so it sees the same chain the tools see.
    """
    return f"""H={shlex.quote(host)}; P={int(port)}
O=$(command -v openssl 2>/dev/null)
if [ -z "$O" ] || [ ! -x "$O" ]; then
  echo "error=openssl is not installed in this distro (apt install openssl, or dnf install openssl)"; exit 0
fi
PX=${{https_proxy:-${{HTTPS_PROXY:-}}}}; PX=${{PX#*://}}; PX=${{PX%%/*}}; PX=${{PX##*@}}
D=$(mktemp -d)
if [ -n "$PX" ]; then set -- -proxy "$PX"; else set --; fi
echo | timeout 12 "$O" s_client -connect "$H:$P" -servername "$H" -verify_hostname "$H" -showcerts "$@" \\
  >"$D/out" 2>"$D/err"
echo "verify=$(sed -n 's/^ *Verify return code: \\([0-9]*\\) (\\(.*\\))/\\1 \\2/p' "$D/out" | head -n 1)"
awk -v d="$D" '/-----BEGIN CERTIFICATE-----/{{n++; f=d"/c"n".pem"}} f{{print > f}}
  /-----END CERTIFICATE-----/{{f=""}}' "$D/out"
i=1; L=""
while [ -e "$D/c$i.pem" ]; do
  echo "cert"
  "$O" x509 -in "$D/c$i.pem" -noout -subject -issuer -fingerprint -sha1 -enddate -nameopt RFC2253 2>/dev/null
  L="$D/c$i.pem"; i=$((i + 1))
done
if [ -n "$L" ]; then
  h=$("$O" x509 -in "$L" -noout -issuer_hash 2>/dev/null)
  for r in /etc/ssl/certs/"$h".*; do
    [ -e "$r" ] && echo "rootfp=$("$O" x509 -in "$r" -noout -fingerprint -sha1)"
  done
fi
[ -s "$D/err" ] && echo "stderr=$(grep -v '^depth=\\|^verify' "$D/err" | tail -n 1)"
rm -rf "$D"
"""


def parse_chain(host: str, port: int, text: str) -> ChainReport:
    """Turn `chain_script` output into a ChainReport."""
    rep = ChainReport(host, port)
    cur: ChainCert | None = None
    stderr = ""
    for line in text.splitlines():
        line = line.strip()
        low = line.lower()
        if line == "cert":
            cur = ChainCert("", "")
            rep.certs.append(cur)
        elif low.startswith("error="):
            rep.error = line[6:]
        elif low.startswith("verify="):
            m = re.match(r"(\d+)\s*(.*)", line[7:])
            if m:
                rep.verify_code, rep.verify_text = int(m.group(1)), m.group(2)
        elif low.startswith("rootfp="):
            rep.root_in_distro = rep.root_in_distro or _hex(line.rsplit("=", 1)[-1])
        elif low.startswith("stderr="):
            stderr = line[7:]
        elif cur is not None and low.startswith("subject="):
            cur.subject = line[8:].strip()
        elif cur is not None and low.startswith("issuer="):
            cur.issuer = line[7:].strip()
        elif cur is not None and "fingerprint=" in low:
            cur.sha1 = _hex(line.split("=", 1)[1])
        elif cur is not None and low.startswith("notafter="):
            cur.not_after = line[9:].strip()
    if not rep.certs and not rep.error:
        rep.error = stderr or "no certificate came back (is the address reachable from this distro?)"
    return rep


def _hex(fp: str) -> str:
    return fp.replace(":", "").strip().upper()


_ALIASES = {"S": "ST", "E": "EMAILADDRESS"}


def name_parts(dn: str) -> frozenset[tuple[str, str]]:
    """A distinguished name as a set of (KEY, value) pairs, so OpenSSL and Windows spellings compare equal."""
    parts = set()
    for piece in re.split(r"(?<!\\),", dn):
        if "=" in piece:
            k, v = piece.split("=", 1)
            k = k.strip().upper()
            parts.add((_ALIASES.get(k, k), v.strip().strip('"').lower()))
    return frozenset(parts)


def same_name(a: str, b: str) -> bool:
    """Whether two distinguished names refer to the same entity (all parts equal, else same CN)."""
    pa, pb = name_parts(a), name_parts(b)
    if pa and pa == pb:
        return True
    cn = lambda p: {v for k, v in p if k == "CN"}  # noqa: E731
    return bool(cn(pa)) and cn(pa) == cn(pb)


def common_name(dn: str) -> str:
    """The CN of a distinguished name, or the whole name if it has none."""
    for k, v in name_parts(dn):
        if k == "CN":
            m = re.search(r"CN=([^,]+)", dn, re.I)
            return m.group(1).strip() if m else v
    return dn


def judge_chain(rep: ChainReport, windows: list) -> ChainVerdict:
    """Explain a handshake: which link is missing, and whether Windows already trusts it.

    `windows` is the list of Windows root certificates (anything with ``thumbprint`` and ``subject``).
    """
    if rep.error:
        return ChainVerdict(False, "Could not inspect the connection", rep.error, [])
    nodes = []
    certs = list(rep.certs)
    served_root = certs.pop() if certs and certs[-1].self_signed and len(rep.certs) > 1 else None
    for i, c in enumerate(certs):
        nodes.append(ChainNode("server" if i == 0 else "intermediate", c.subject, c.issuer, c.not_after))
    root_subject = served_root.subject if served_root else (certs[-1].issuer if certs else "")
    win = next((w for w in windows if (rep.root_in_distro and w.thumbprint == rep.root_in_distro)
                or same_name(w.subject, root_subject)), None)
    code = rep.verify_code
    root = ChainNode("root", root_subject, root_subject, served_root.not_after if served_root else "",
                     in_windows=win is not None, in_distro=bool(rep.root_in_distro) or code == 0)
    nodes.append(root)

    if code == 0:
        return ChainVerdict(True, "Trusted", f"This distro trusts {rep.host}.", nodes)
    if code in (10,):
        nodes[0].problem = True
        return ChainVerdict(False, "Certificate has expired", "The server's certificate is out of date. Syncing will "
                            "not help; the certificate has to be renewed, or the clock in WSL is wrong.", nodes)
    if code == 18:   # the server's own certificate is self-signed: no root to sync
        nodes[0].problem = True
        nodes.pop()
        return ChainVerdict(False, "Server uses a self-signed certificate",
                            f"{rep.host} signed its own certificate. No certificate store will trust it unless that "
                            "exact certificate is added, which is usually a sign of a test or misconfigured server.",
                            nodes)
    if code == 62:
        nodes[0].problem = True
        return ChainVerdict(False, "Certificate is for a different name",
                            f"The certificate does not cover {rep.host}.", nodes)
    if not root.in_distro:
        root.problem = True
        if root.in_windows:
            return ChainVerdict(False, "Windows trusts this root, this distro does not",
                                f"'{common_name(root_subject)}' is in the Windows store but not in the distro. "
                                "Syncing will copy it across.", nodes, can_sync=True)
        return ChainVerdict(False, "Neither Windows nor this distro trusts the root",
                            f"'{common_name(root_subject)}' is not in either store. If this is a company "
                            "certificate, it has not been installed on this PC yet.", nodes)
    return ChainVerdict(False, "Not trusted",
                        f"openssl reported: {rep.verify_text or 'verification failed'} (code {code}).", nodes)
