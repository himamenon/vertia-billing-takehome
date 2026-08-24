"""
API key lifecycle. The plaintext key exists in memory for exactly one request (the
creation response) and is never written to the database or logs.

Format: vk_live_<32 url-safe random bytes>. We store:
  - key_prefix: first 12 chars (e.g. "vk_live_ab3f") — safe to show in the ops UI
    so a human can recognize *which* key something is without ever seeing the secret.
  - key_hash: sha256 hex digest of the FULL key — this is what verification compares
    against. A stolen database dump gives an attacker hashes, not usable keys.

Why sha256 and not bcrypt/argon2 here: bcrypt/argon2 are for low-entropy secrets
(human passwords) where slow hashing defends against brute force. This is a
256-bit random token — the entropy itself is the defense, and every API request
needs to verify a key, so we want a fast, constant-time comparison, not a
deliberately slow KDF. This is called out explicitly in DESIGN.md as a
non-default choice.
"""
import hashlib
import hmac
import secrets

KEY_PREFIX = "vk_live_"


def generate_api_key() -> tuple[str, str, str]:
    """Returns (plaintext_key, key_prefix, key_hash). Caller must show plaintext_key
    to the user exactly once and persist only key_prefix + key_hash."""
    plaintext = KEY_PREFIX + secrets.token_urlsafe(32)
    return plaintext, plaintext[:12], hash_api_key(plaintext)


def hash_api_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def verify_api_key(plaintext: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_api_key(plaintext), stored_hash)
