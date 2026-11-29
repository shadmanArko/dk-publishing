"""Cards in the Telegram hand-over group (ADR 0027). Its own short connection per call, like the
sent log: the publisher must not hold a transaction while it talks to Telegram."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import psycopg

from dk_publishing.application.ports import HandoverCard

COLUMNS = (
    "tenant_id, variant_id::text, platform, chat_id, message_id, thread_id, html, sent_at, "
    "posted_at, posted_by"
)


def _card(row: tuple[Any, ...]) -> HandoverCard:
    return HandoverCard(
        tenant_id=row[0],
        variant_id=row[1],
        platform=row[2],
        chat_id=row[3],
        message_id=int(row[4]),
        thread_id=None if row[5] is None else int(row[5]),
        html=row[6],
        sent_at=row[7],
        posted_at=row[8],
        posted_by=row[9],
    )


class PostgresHandoverCards:
    def __init__(self, conninfo: str) -> None:
        self._conninfo = conninfo

    def record(self, card: HandoverCard) -> None:
        """A card sent again (after a crash) replaces the older one: its buttons are live."""
        with psycopg.connect(self._conninfo) as conn:
            conn.execute(
                """INSERT INTO publishing.handover_cards
                     (tenant_id, variant_id, platform, chat_id, message_id, thread_id, html,
                      sent_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (tenant_id, variant_id) DO UPDATE SET
                     chat_id = EXCLUDED.chat_id, message_id = EXCLUDED.message_id,
                     thread_id = EXCLUDED.thread_id, html = EXCLUDED.html,
                     sent_at = EXCLUDED.sent_at""",
                (
                    card.tenant_id,
                    card.variant_id,
                    card.platform,
                    card.chat_id,
                    card.message_id,
                    card.thread_id,
                    card.html,
                    card.sent_at,
                ),
            )

    def get(self, tenant_id: str, variant_id: str) -> HandoverCard | None:
        with psycopg.connect(self._conninfo) as conn:
            row = conn.execute(
                f"""SELECT {COLUMNS} FROM publishing.handover_cards
                    WHERE tenant_id = %s AND variant_id::text = %s""",
                (tenant_id, variant_id),
            ).fetchone()
        return None if row is None else _card(row)

    def set_posted(
        self, tenant_id: str, variant_id: str, by: str | None, at: datetime | None
    ) -> HandoverCard | None:
        with psycopg.connect(self._conninfo) as conn:
            row = conn.execute(
                f"""UPDATE publishing.handover_cards SET posted_by = %s, posted_at = %s
                    WHERE tenant_id = %s AND variant_id::text = %s RETURNING {COLUMNS}""",
                (by, at, tenant_id, variant_id),
            ).fetchone()
        return None if row is None else _card(row)

    def posted(self, tenant_id: str, variant_ids: list[str]) -> dict[str, HandoverCard]:
        """The cards of these posts, for the review page."""
        if not variant_ids:
            return {}
        with psycopg.connect(self._conninfo) as conn:
            rows = conn.execute(
                f"""SELECT {COLUMNS} FROM publishing.handover_cards
                    WHERE tenant_id = %s AND variant_id::text = ANY(%s)""",
                (tenant_id, variant_ids),
            ).fetchall()
        return {r[1]: _card(r) for r in rows}
