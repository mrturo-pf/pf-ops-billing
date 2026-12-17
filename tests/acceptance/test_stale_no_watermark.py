"""An export with no rows in the window is stale, names no date, and shows no amount."""

from __future__ import annotations

import re
from typing import Any

from billing_support import RID, build_env, text_of


def test_empty_export_window_renders_stale_note_without_amount() -> None:
    """No rows means no watermark: the Stale export section has the note only."""
    env: Any = build_env(rows=[])
    response = env.post(headers={"X-Request-ID": RID})
    assert response.status_code == 200, response.text
    text = text_of(env.mailer.sent[0].message)
    stale = next(b for b in text.split("\n\n") if b.startswith("Stale export"))
    assert stale.splitlines() == ["Stale export", "- no export rows in the window"]
    assert "last export" not in text
    # No amount, date, hour count or currency anywhere in the section.
    assert not re.search(r"\d", stale), stale
    for token in ("CLP", "USD", "$", "peso"):
        assert token.lower() not in stale.lower(), stale
