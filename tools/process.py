"""Run bounded commands; replay only recognized transient service failures."""

import re
import subprocess
import sys

from .network import TransientError, retry

PERMANENT = re.compile(r"unauthorized|authentication required|denied|certificate|checksum|manifest unknown|not found|invalid argument|permission", re.I)
TRANSIENT = re.compile(r"\b(408|425|429|500|502|503|504)\b|unexpected EOF|connection (reset|refused|closed)|timed? out|TLS handshake timeout|temporary failure|no such host|Hash Sum mismatch|File has unexpected size", re.I)
HARD_FAILURE = re.compile(r"unauthorized|authentication required|denied|certificate|checksum|invalid argument|permission", re.I)


def transient_failure(message, expected_manifest=None):
    if HARD_FAILURE.search(message):
        return False
    known_manifest = expected_manifest and (
        expected_manifest in message or "@" in expected_manifest and expected_manifest.split("@", 1)[1] in message)
    if known_manifest and ("manifest unknown" in message.lower() or "MANIFEST_UNKNOWN" in message
                           or "not found" in message.lower()):
        # A known just-pushed reference may not be visible on every registry replica yet.
        return True
    return not PERMANENT.search(message) and bool(TRANSIENT.search(message))


def run(*arguments, timeout=120, transient=False, budget=900, delay=30, input=None, env=None,
        expected_manifest=None):
    def attempt(remaining):
        try:
            result = subprocess.run(arguments, input=input, env=env, capture_output=True,
                                    text=True, timeout=min(timeout, remaining), check=False)
        except subprocess.TimeoutExpired as error:
            if transient:
                raise TransientError("Remote command timed out") from error
            raise
        if result.returncode:
            message = result.stderr + result.stdout
            if transient and transient_failure(message, expected_manifest):
                raise TransientError("Remote command failed transiently: " + message[-4000:])
            raise subprocess.CalledProcessError(result.returncode, arguments, result.stdout, result.stderr)
        return result.stdout
    try:
        if transient:
            return retry(attempt, attempts=5, budget=budget, delay=delay)
        return attempt(timeout)
    except subprocess.CalledProcessError as error:
        print((error.stderr or "Command failed")[-4000:], file=sys.stderr)
        raise
