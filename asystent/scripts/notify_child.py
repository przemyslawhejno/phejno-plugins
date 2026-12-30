"""One notification, and the wait for its click."""
from __future__ import annotations

import hashlib
import html
import sys

# Not stdlib: notify-send cannot report clicks where AppArmor confines it (Ubuntu), so this
# file talks D-Bus itself and runs under the system Python, which has PyGObject.
from gi.repository import Gio, GLib

import herdr_api
import notifier

SERVICE = "org.freedesktop.Notifications"
PATH = "/org/freedesktop/Notifications"
LIFETIME = 12 * 60 * 60
# The close and the click that caused it arrive in either order.
LATE_ACTION_MS = 1000


def _call(bus: Gio.DBusConnection, name: str, path: str, interface: str, method: str,
          params: GLib.Variant, flags: Gio.DBusCallFlags = Gio.DBusCallFlags.NONE
          ) -> GLib.Variant:
    return bus.call_sync(name, path, interface, method, params, None, flags, 10_000, None)


def on_click(bus: Gio.DBusConnection, session_id: str, token: str | None) -> None:
    found = notifier.find(herdr_api.agents(), session_id)
    if not found:
        return
    herdr_api.focus(found["pane_id"])
    data = {"activation-token": GLib.Variant("s", token)} if token else {}
    try:
        # No auto start: activating a terminal that is not running would open an empty one.
        _call(bus, "org.gnome.Ptyxis", "/org/gnome/Ptyxis", "org.freedesktop.Application",
              "Activate", GLib.Variant("(a{sv})", (data,)), Gio.DBusCallFlags.NO_AUTO_START)
    except GLib.Error:
        pass  # no Ptyxis on the bus


def _replace_earlier(bus: Gio.DBusConnection, slot: str, replaced) -> None:
    """Takes over the slot's bus name; `replaced` runs when a later child takes it."""
    name = "pl.hejno.asystent.s" + hashlib.sha1(slot.encode()).hexdigest()
    bus.signal_subscribe("org.freedesktop.DBus", "org.freedesktop.DBus", "NameLost",
                         "/org/freedesktop/DBus", name, Gio.DBusSignalFlags.NONE,
                         lambda *_: replaced())
    # ALLOW_REPLACEMENT | REPLACE_EXISTING | DO_NOT_QUEUE: the daemon moves the name at once,
    # whether or not the earlier child is able to react.
    _call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
          "RequestName", GLib.Variant("(su)", (name, 1 | 2 | 4)))


def main(argv: list[str]) -> None:
    session_id, title, body, *slot = argv
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    bus.set_exit_on_close(False)
    loop = GLib.MainLoop()
    bus.connect("closed", lambda *_: loop.quit())
    seen = {"id": None, "token": None, "clicked": False}

    def signalled(_bus, _sender, _path, _interface, name, params):
        number, *value = params.unpack()
        if number != seen["id"]:
            return
        if name == "ActivationToken":
            seen["token"] = value[0]
        elif name == "ActionInvoked" and value[0] == "default":
            seen["clicked"] = True
            loop.quit()
        elif name == "NotificationClosed":
            GLib.timeout_add(LATE_ACTION_MS, loop.quit)

    def replaced():
        try:
            _call(bus, SERVICE, PATH, SERVICE, "CloseNotification",
                  GLib.Variant("(u)", (seen["id"],)))
        except GLib.Error:
            pass  # the server is gone, and its notifications with it
        loop.quit()

    _replace_earlier(bus, slot[0] if slot else session_id, replaced)
    # Before Notify, so no signal is missed; they wait in the queue until the loop runs.
    bus.signal_subscribe(SERVICE, SERVICE, None, PATH, None, Gio.DBusSignalFlags.NONE, signalled)
    seen["id"] = _call(bus, SERVICE, PATH, SERVICE, "Notify", GLib.Variant("(susssasa{sv}i)", (
        "Herdr", 0, "", title, html.escape(body, quote=False),  # the body is read as markup
        ["default", "Otwórz"], {}, -1,
    ))).unpack()[0]
    GLib.timeout_add_seconds(LIFETIME, loop.quit)
    loop.run()
    if seen["clicked"]:
        on_click(bus, session_id, seen["token"])


if __name__ == "__main__":
    main(sys.argv[1:])
