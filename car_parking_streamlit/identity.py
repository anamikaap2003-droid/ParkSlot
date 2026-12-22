"""Optional identity verification (Aadhaar or another ID).

What this module can and cannot do
----------------------------------
* It checks that an ID number is *well formed*.  For Aadhaar that means 12 digits, not starting with 0/1,
  with a valid Verhoeff check digit - this catches typos and random numbers.
* It can NOT prove that the number belongs to the person, or that it exists: that needs UIDAI's
  authentication service through a licensed AUA/KUA or an eKYC/DigiLocker provider.  Until such a provider
  is plugged in, the app uses *staff review*: the customer submits the ID, and staff/admin compare it with
  the physical card at the counter and mark it VERIFIED (method STAFF_IN_PERSON).
* The full ID number is never stored, logged or returned: only the document type and the last 4 characters.
  (Storing complete Aadhaar numbers is restricted under the Aadhaar Act / UIDAI rules.)

To add a real provider later, implement `verify_with_provider()` below and call it from
`services.submit_identity` - everything else (table, UI, review queue) stays the same.
"""
import re

ID_TYPES = {
    "AADHAAR": "Aadhaar (12 digits)",
    "DRIVING_LICENCE": "Driving licence",
    "VOTER_ID": "Voter ID (EPIC)",
    "PAN": "PAN",
    "PASSPORT": "Passport",
}

# ---- Verhoeff checksum (used by Aadhaar) ---------------------------------------------------------
_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


def verhoeff_valid(number: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


def verhoeff_check_digit(payload: str) -> str:
    """Check digit to append to `payload` (used by tests / demo data)."""
    inv = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]
    c = 0
    for i, ch in enumerate(reversed(payload)):
        c = _D[c][_P[(i + 1) % 8][int(ch)]]
    return str(inv[c])


# ---- format rules ------------------------------------------------------------------------------
_RULES = {
    "PAN": (re.compile(r"[A-Z]{3}[ABCFGHLJPT][A-Z][0-9]{4}[A-Z]"), "PAN looks like ABCPE1234F (the 4th letter is the holder type, e.g. P for an individual)."),
    "VOTER_ID": (re.compile(r"[A-Z]{3}[0-9]{7}"), "Voter ID (EPIC) looks like ABC1234567."),
    "PASSPORT": (re.compile(r"[A-Z][0-9]{7}"), "Passport number looks like A1234567."),
    "DRIVING_LICENCE": (re.compile(r"[A-Z]{2}[0-9]{2}(19|20)[0-9]{2}[0-9]{7}"),
                        "Driving licence looks like KL1120190001234 (state, RTO, year, 7 digits)."),
}


class IdentityError(ValueError):
    """The ID number is not well formed (message is safe to show)."""


def normalise(id_type: str, number: str) -> str:
    return re.sub(r"[\s\-/]+", "", (number or "")).upper()


def validate_format(id_type: str, number: str) -> str:
    """Return the normalised number, or raise IdentityError."""
    if id_type not in ID_TYPES:
        raise IdentityError("Choose an ID type.")
    n = normalise(id_type, number)
    if id_type == "AADHAAR":
        if not re.fullmatch(r"[2-9][0-9]{11}", n):
            raise IdentityError("An Aadhaar number has 12 digits and does not start with 0 or 1.")
        if not verhoeff_valid(n):
            raise IdentityError("That Aadhaar number fails the checksum - please re-check the digits.")
        return n
    pattern, hint = _RULES[id_type]
    if not pattern.fullmatch(n):
        raise IdentityError(hint)
    return n


def last4(number: str) -> str:
    return number[-4:]


def mask(id_type: str, id_last4: str) -> str:
    """Display form that never reveals more than the last 4 characters."""
    if id_type == "AADHAAR":
        return f"XXXX XXXX {id_last4}"
    return f"••••{id_last4}"


def verify_with_provider(id_type: str, number: str, name: str):  # pragma: no cover - extension point
    """Hook for a licensed eKYC / DigiLocker / UIDAI AUA provider. Return True/False, or None if not configured."""
    return None
