"""The add-on's first start in a profile: what to change for RWKV.

RWKV-Instant decides which card comes next by the model's recall. Two of
Anki's own preset settings work against that: learning and relearning steps
(Anki brings a card back on its own timer) and a review order other than
ascending retrievability. On the first start in a profile the presets that
use RWKV and have either are listed, once, in a window that does not hold
Anki, with a button that changes them (`settings.remove_steps_and_order_by_recall`).
Before changing them, their previous steps and review order are saved in the
profile so they can be restored from Tools → RWKV review order….
Whether it was shown is kept in the profile, so it is not shown again.
"""

from __future__ import annotations

from typing import Any, Callable

from . import settings

PROFILE_KEY = "rwkv_fukibi_first_run_done"
BACKUP_KEY = "rwkv_fukibi_first_run_backup"
TITLE = "RWKV review: recommended settings"
APPLY = "Turn them on"
LATER = "Not now"
RESTORE = "Restore previous settings"
_WHAT = {"steps": "learning steps", "relearning steps": "relearning steps", "order": "review order"}


def text(presets: list[dict[str, Any]], *, fsrs: bool = True) -> str:
    lines = "\n".join(f"  • {p['name']}: " + ", ".join(_WHAT[w] for w in p["change"]) for p in presets)
    if fsrs:
        return (
            "RWKV-Instant orders your reviews by the model's recall. Two of Anki's settings work against it:\n\n"
            "• Learning and relearning steps: Anki then brings a card back on its own timer. Remove them.\n"
            "• Review sort order: set it to \"Ascending retrievability\", so that the cards you are most "
            "likely to forget come first.\n\n"
            f"Presets that differ:\n{lines}\n\n"
            f"\"{APPLY}\" removes the steps and sets the order for these presets. "
            "Your previous settings are saved and can be restored from Tools → RWKV review order… or changed in the deck options."
        )
    return (
        "RWKV-Instant orders your reviews by the model's recall. Learning and relearning steps work against it:\n\n"
        "• Learning and relearning steps: Anki then brings a card back on its own timer. Remove them.\n\n"
        f"Presets that differ:\n{lines}\n\n"
        f"\"{APPLY}\" removes the steps for these presets. "
        "Your previous settings are saved and can be restored from Tools → RWKV review order… or changed in the deck options."
    )


def due(profile: Any) -> bool:
    """Whether this profile has not had its first start yet."""
    return not (isinstance(profile, dict) and profile.get(PROFILE_KEY))


def saved_backup(profile: Any) -> dict[str, dict[str, Any]]:
    """The preset settings saved before applying the first-start recommendations, or {}."""
    if not isinstance(profile, dict):
        return {}
    raw = profile.get(BACKUP_KEY)
    if not isinstance(raw, dict):
        return {}
    return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}


def existing_backup(profile: Any, col: Any = None) -> dict[str, dict[str, Any]]:
    """Saved preset backups, filtered to presets that still exist in `col` if given."""
    backup = saved_backup(profile)
    if col is None or not backup:
        return backup
    out: dict[str, dict[str, Any]] = {}
    for key, saved in backup.items():
        try:
            conf_id = int(key)
        except (TypeError, ValueError):
            continue
        conf = col.decks.get_config(conf_id)
        if conf and int(conf.get("id", -1)) == conf_id:
            entry = dict(saved)
            entry["name"] = str(conf.get("name", saved.get("name", "")))
            out[key] = entry
    return out


def has_backup(profile: Any, col: Any = None) -> bool:
    """Whether there are saved first-start preset settings that can be restored."""
    return bool(existing_backup(profile, col))


def backup_summary(profile: Any, col: Any = None) -> str:
    """Short description of the backed-up presets for the Tools dialog."""
    backup = existing_backup(profile, col)
    names = [str(entry.get("name") or f"Preset {key}") for key, entry in backup.items()]
    listed = ", ".join(names)
    if listed:
        return f"Previous preset settings saved before applying recommended RWKV settings ({listed})."
    return "Previous preset settings saved before applying recommended RWKV settings."


def apply_and_backup(
    profile: Any,
    col: Any,
    conf_ids: list[int],
    save_profile: Callable[[], None] | None = None,
) -> int:
    """Snapshots each preset's steps and review order into `profile`, then
    applies the recommended settings. Returns how many presets were changed."""
    snapshot = settings.snapshot_steps_and_order(col, conf_ids)
    if snapshot and isinstance(profile, dict):
        profile[BACKUP_KEY] = snapshot
        if save_profile is not None:
            try:
                save_profile()
            except Exception:
                pass
    return settings.remove_steps_and_order_by_recall(col, conf_ids)


def restore_backup(
    profile: Any,
    col: Any,
    save_profile: Callable[[], None] | None = None,
) -> int:
    """Restores the backed-up preset settings and clears the backup from
    `profile`. Returns how many presets were restored."""
    backup = saved_backup(profile)
    if not backup:
        return 0
    restored = settings.restore_steps_and_order(col, backup)
    if isinstance(profile, dict):
        profile.pop(BACKUP_KEY, None)
        if save_profile is not None:
            try:
                save_profile()
            except Exception:
                pass
    return restored


def restore(mw: Any, col: Any, changed: Callable[[], None]) -> int:
    """Restores backed-up settings in the running Anki app and notifies the user."""
    from aqt.utils import tooltip

    count = restore_backup(mw.pm.profile, col, mw.pm.save)
    if count:
        changed()
        tooltip(f"RWKV: restored previous settings for {count} preset{'s' if count != 1 else ''}.")
    else:
        tooltip("RWKV: no saved preset settings could be restored.")
    return count


def show(
    mw: Any,
    col: Any,
    enabled_by_default: bool,
    changed: Callable[[], None],
    on_closed: Callable[[], None] | None = None,
) -> Any:
    """On the first start in the open profile: the window, if any preset
    needs a change (None otherwise). Marks the start as done either way.
    `changed`: told after the button changed presets.
    `on_closed`: called once the window has closed (or immediately if no window
    was shown)."""
    profile = mw.pm.profile
    if not due(profile):
        if on_closed is not None:
            on_closed()
        return None
    profile[PROFILE_KEY] = True
    try:
        mw.pm.save()
    except Exception:
        pass
    presets = settings.steps_or_order_to_change(col, enabled_by_default)
    if not presets:
        if on_closed is not None:
            on_closed()
        return None
    from aqt.qt import QMessageBox, Qt, QTimer
    from aqt.utils import tooltip

    fsrs_on = settings.collection_settings(col).fsrs
    box = QMessageBox(mw)
    box.setWindowTitle(TITLE)
    box.setIcon(QMessageBox.Icon.Information)
    box.setText(text(presets, fsrs=fsrs_on))
    apply = box.addButton(APPLY, QMessageBox.ButtonRole.AcceptRole)
    box.addButton(LATER, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(apply)
    box.setWindowModality(Qt.WindowModality.NonModal)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    ids = [p["id"] for p in presets]

    def done(button: Any) -> None:
        if button is apply and mw.col is col:
            count = apply_and_backup(mw.pm.profile, col, ids, mw.pm.save)
            changed()
            what = "no steps, ascending retrievability" if fsrs_on else "no steps"
            tooltip(
                f"RWKV: {count} preset{'s' if count != 1 else ''} changed: {what}. "
                "Previous settings saved in Tools → RWKV review order…."
            )

    box.buttonClicked.connect(done)
    if on_closed is not None:
        fired = [False]

        def closed(_result: int = 0) -> None:
            if not fired[0] and mw.col is col:
                fired[0] = True
                QTimer.singleShot(0, on_closed)

        box.finished.connect(closed)
    box.show()
    return box
