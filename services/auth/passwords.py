"""Password policy (NIST SP 800-63B style) and e-mail normalisation helpers.

* length 10..72 **bytes** in UTF-8 (bcrypt silently/loudly breaks beyond 72 bytes);
* no composition rules ("one uppercase + one digit" is not recommended by NIST);
* reject well-known / trivially guessable passwords.

The blocklist is a small local list of the most common passwords that satisfy
the minimum length plus a few structural heuristics. It is intentionally
behind a single function so it can be swapped for a top-10k file or the HIBP
k-anonymity API without touching callers.
"""
from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator, EmailStr

MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_BYTES = 72

_COMMON_PASSWORDS = frozenset(
    {
        "1234567890", "12345678901", "123456789012", "1234567890123", "0123456789",
        "0987654321", "9876543210", "1029384756", "1q2w3e4r5t", "1q2w3e4r5t6y",
        "1qaz2wsx3edc", "qwertyuiop", "qwertyuiop1", "qwerty1234", "qwerty12345",
        "qwerty123456", "asdfghjkl1", "asdfghjkl", "zxcvbnm123", "q1w2e3r4t5",
        "q1w2e3r4t5y6", "password1", "password12", "password123", "password1234",
        "password12345", "password123456", "passw0rd123", "passwordpassword",
        "password01", "password11", "password99", "p@ssw0rd123", "p@ssword123",
        "iloveyou12", "iloveyou123", "iloveyou1234", "letmein123", "letmein1234",
        "welcome123", "welcome1234", "welcome12345", "admin12345", "admin123456",
        "administrator", "adminadmin", "adminpassword", "changeme123", "changemenow",
        "trustno1234", "monkey1234", "dragon1234", "sunshine123", "football123",
        "baseball123", "superman123", "princess123", "starwars123", "abc1234567",
        "abcd123456", "abcde12345", "abcdefghij", "abcdefghijk", "abcdefg123",
        "aaaaaaaaaa", "1111111111", "0000000000", "1212121212", "1234512345",
        "123123123123", "123123123", "123456123456", "147258369", "1472583690",
        "159753456", "987654321", "qazwsxedc", "qazwsxedcrfv",
        "zaq12wsxcde3", "mypassword1", "mypassword123", "ontime12345", "ontimeontime",
        "secret1234", "secret12345", "test123456", "test1234567", "testtesttest",
        "user123456", "usernamepassword", "master1234", "hello12345", "hello123456",
        "freedom123", "whatever123", "internet123", "computer123", "batman1234",
    }
)


def _is_sequential(value: str) -> bool:
    """True for runs like ``abcdefghij`` / ``9876543210`` (constant step of ±1)."""
    if len(value) < 2:
        return False
    steps = {ord(b) - ord(a) for a, b in zip(value, value[1:], strict=False)}
    return steps in ({1}, {-1}, {0})


def validate_password(value: str) -> str:
    if len(value) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long")
    if len(value.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password must be at most {MAX_PASSWORD_BYTES} bytes long (UTF-8)")
    lowered = value.lower()
    if lowered in _COMMON_PASSWORDS or _is_sequential(lowered):
        raise ValueError("Password is too common or too easy to guess")
    return value


def normalize_email(value: str) -> str:
    return value.strip().lower()


Password = Annotated[str, AfterValidator(validate_password)]
NormalizedEmail = Annotated[EmailStr, AfterValidator(normalize_email)]
