"""issue 1553 -- how the E2E report shows the release test's A/V value next to the stream dock's
(the `av_dock_compare` block of scripts/av_dock_compare.py). Pure, used by scripts/e2e_discord_report.py."""


def _block(verdict):
    b = (verdict or {}).get("av_dock_compare")
    return b if isinstance(b, dict) else None


def blocks(verdict):
    b = _block(verdict)
    return bool(b) and b.get("gates_overall_pass") is True and b.get("pass") is not True


def _ms(v):
    return "?" if v is None else f"{v:+.1f} ms".replace(".", ",")


def summary_label(verdict):
    if not blocks(verdict):
        return None
    b = _block(verdict)
    if b.get("verdict") == "FAIL":
        return (f"Zvuk voči obrazu: nahrávka ({_ms(b.get('recording_ms'))}) a merač v OBS "
                f"({_ms(b.get('dock_ms'))}) si PROTIREČIA — rozdiel {b.get('difference_ms')} ms")
    return f"Zvuk voči obrazu: porovnanie s meračom v OBS NEOVERENÉ = ZLYHANIE — {b.get('reason')}"


def section(verdict):
    b = _block(verdict)
    if not b:
        return None
    if b.get("verdict") == "SKIP":
        return "**🎯 Zvuk voči obrazu, nahrávka a merač v OBS: neporovnané** (staršie OBS hodnotu nezapisuje)"
    glyph = "✅ súhlasia" if b.get("pass") else ("❌ protirečia si" if b.get("verdict") == "FAIL" else "❌ neoverené")
    return (f"**🎯 Zvuk voči obrazu, nahrávka a merač v OBS: {glyph}**\n"
            f"nahrávka {_ms(b.get('recording_ms'))}, merač {_ms(b.get('dock_ms'))}, "
            f"dovolený rozdiel {b.get('limit_ms'):g} ms")
