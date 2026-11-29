-- The Telegram hand-over group (ADR 0027): one card per post handed to the group, so a tap on
-- "I posted it" can mark it and redraw it for everybody. Expand-only.
CREATE TABLE publishing.handover_cards (
    tenant_id  text        NOT NULL,
    variant_id uuid        NOT NULL,
    platform   text        NOT NULL,
    chat_id    text        NOT NULL,
    message_id bigint      NOT NULL,   -- the message carrying the buttons
    thread_id  bigint,                 -- the platform's forum topic; NULL = the main chat
    html       text        NOT NULL,   -- the card as sent, to redraw it
    sent_at    timestamptz NOT NULL,
    posted_at  timestamptz,
    posted_by  text,
    CONSTRAINT pk_handover_cards PRIMARY KEY (tenant_id, variant_id),
    CONSTRAINT fk_handover_cards_variant FOREIGN KEY (tenant_id, variant_id)
        REFERENCES publishing.variants (tenant_id, id),
    CONSTRAINT ck_handover_cards_posted CHECK ((posted_at IS NULL) = (posted_by IS NULL))
);
