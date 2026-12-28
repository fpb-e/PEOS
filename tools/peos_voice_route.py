"""Per-conversation input routing for a serialized, synthetic host.

Host callbacks are bound to one verified principal and conversation BEFORE routing.
Only the input adapter returns Origin members. It must not parse text, guess from
the response medium, or use a voice as proof of identity. No live hook is installed.
"""
from enum import Enum, auto


class Origin(Enum):
    TEXT = auto()
    VOICE = auto()
    VOICE_TRANSCRIPT = auto()
    UNKNOWN = auto()


class InputRouter:
    """Call before ordinary dispatch, including its clock and session refresh.

    The host maintains conversational context and applies the same evidence,
    privacy and response checks to the voice body. Only the ordinary path may
    add PEOS metadata or queue a confirmed final for a ledger supplement.
    The host supplies immutable, unique turn IDs. Route flags live in RAM only.
    """

    def __init__(self, *, authorized, origin_for, ordinary, voice_body, confirm_text):
        self._authorized = authorized
        self._origin_for = origin_for
        self._ordinary = ordinary
        self._voice_body = voice_body
        self._confirm_text = confirm_text
        self._voice = {}

    def _check(self, turn):
        if type(turn) is not str or not turn.strip():
            raise ValueError('turn identity required')
        if self._authorized() is not True:
            raise PermissionError('conversation access required')

    def dispatch(self, turn, text):
        self._check(turn)
        if type(text) is not str:
            raise ValueError('expected host input text')
        source = self._origin_for(turn)  # Missing metadata is None or UNKNOWN.
        voice = source is Origin.VOICE or source is Origin.VOICE_TRANSCRIPT
        if self._voice.setdefault(turn, voice) != voice:
            raise ValueError('input origin changed on retry')
        if not voice:
            return self._ordinary(turn, text)
        body = self._voice_body(turn, text)
        if type(body) is not str or not body.strip():
            raise ValueError('checked response body required')
        # No receipt, status label, clock, or synchronization classification.
        return dict(prepared_response=body, prefix='', receipt=None)

    def confirm(self, turn):
        """The host looks up the observed final by ID, never by recency."""
        self._check(turn)
        if turn not in self._voice:
            raise ValueError('unknown turn')
        if self._voice[turn]:
            return None
        return self._confirm_text(turn)

# PEOS reference runtime. The host supplies permissions and durable storage.
