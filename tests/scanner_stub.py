"""A small stand-in for qontinui-dev-notes' scripts/personal-data-scan.py, for the offline suites.

weekly/snapshot.py redacts by that scanner's own answer, read at a commit of the dev-notes checkout. That repository
is private, so CI cannot read it, and this public one may not carry it or its allowlist. This file gives the functions
snapshot.py calls, with the same meaning, over a simpler address grammar; the suites publish it, with an allowlist of
one made-up address, into the throwaway repositories they read. SNAPTEST_SCANNER=<path> puts the real script there
instead, which is how the suites are checked against it.
"""
import gzip
import hashlib
import re

LOCAL = rb"[A-Za-z0-9._%+-]*[A-Za-z0-9_+-]"
DOMAIN = rb"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"
PLAIN = re.compile(rb"(" + LOCAL + rb")@(" + DOMAIN + rb")")
ENCODED = re.compile(rb"([A-Za-z0-9._+-]*[A-Za-z0-9_+-])%(?:25)*40(" + DOMAIN + rb")")
RESERVED = ("example", "test", "invalid", "localhost")


def address_matches(text, pct40=False):
    """(local, domain, start, end, whether the @ was an encoded one) for each address."""
    for match in PLAIN.finditer(text):
        yield match.group(1), match.group(2), match.start(), match.end(), False
    if pct40:
        for match in ENCODED.finditer(text):
            yield match.group(1), match.group(2), match.start(), match.end(), True


def address_domain(domain):
    """The domain up to its last label that can be a top-level one, or None when none can."""
    labels = domain.split(".")
    while len(labels) > 1:
        if re.fullmatch(r"[a-z]{2,}", labels[-1]):
            return ".".join(labels)
        labels.pop()
    return None


def is_code_token(local, matched_domain):
    return matched_domain.endswith((b".py", b".rs"))


def domain_is_reserved(domain):
    labels = domain.split(".")
    return labels[-1] in RESERVED or ".".join(labels[-2:]) in ("example.com", "example.org", "example.net")


def parse_allowlist(text, source):
    return {line.split()[0] for line in text.splitlines() if line.strip() and not line.startswith("#")}


def decompress_cap():
    return 1 << 28


class Coverage:
    binary = members_not_read = 0


class Tally:
    def __init__(self, allow, max_findings):
        self.allow, self.third_party = allow, []

    def scan_text(self, text, path, line_no, commit):
        for local, matched, _, _, _ in address_matches(text, pct40=True):
            domain = address_domain(matched.decode("ascii").lower())
            if domain is None or is_code_token(local, matched) or domain_is_reserved(domain):
                continue
            address = local.lower() + b"@" + domain.encode("ascii")
            if hashlib.sha256(address).hexdigest() not in self.allow:
                self.third_party.append((address, (path, line_no, commit)))


def read_blob(tally, cov, data, path, commit, cap):
    tally.scan_text(gzip.decompress(data) if path.endswith(".gz") else data, path, 1, commit)
