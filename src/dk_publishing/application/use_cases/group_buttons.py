"""Taps on the buttons under hand-over cards in the Telegram group (ADR 0027).

"✅ I posted it" records who posted the post and when, and redraws the card for everybody, so two
people never post the same thing. "↩️ Not posted yet" undoes a mistaken tap. Neither changes the
post's state: it was `published` (handed over) when the card was sent; this is the human's part.

A tap is forgotten by Telegram only after it was handled, so a Telegram hiccup means it is handled
on the next tick, never lost. Handling the same tap twice gives the same result.
"""

from __future__ import annotations

from dataclasses import dataclass

from dk_publishing.application.ports import Clock, GroupButtons, HandoverCards, NotifyError


@dataclass
class ButtonsReport:
    handled: int = 0
    unknown: int = 0
    failed: str = ""


def handle_buttons(
    buttons: GroupButtons, cards: HandoverCards, clock: Clock, tenant_id: str = "dk"
) -> ButtonsReport:
    report = ButtonsReport()
    try:
        presses = buttons.presses()
    except NotifyError as exc:
        report.failed = str(exc)
        return report
    for press in presses:
        try:
            if press.action in ("posted", "undo"):
                posted = press.action == "posted"
                card = cards.set_posted(
                    tenant_id,
                    press.variant_id,
                    press.who if posted else None,
                    clock.now() if posted else None,
                )
                if card is None:
                    report.unknown += 1
                    buttons.answer(press.query_id, "This is a sample card: nothing to mark.")
                else:
                    buttons.redraw(card)
                    report.handled += 1
                    buttons.answer(
                        press.query_id,
                        f"✅ Marked as posted. Thank you, {press.who}!"
                        if posted
                        else "↩️ Marked as not posted yet.",
                    )
            buttons.confirm(press.update_id)
        except NotifyError as exc:
            report.failed = str(exc)  # this tap and the rest come back on the next tick
            break
    return report
