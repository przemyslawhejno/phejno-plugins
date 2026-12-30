"""A notification server and a terminal on a private bus; needs the system Python's gi.

Run as `fake_desktop.py <dir> ptyxis|none`: it logs what it receives to `<dir>` and sends the
signals the test writes to `<dir>/commands`, only to the owner of the notification, as GNOME does.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from gi.repository import Gio, GLib

XML = """<node>
<interface name="org.freedesktop.Notifications">
 <method name="Notify">
  <arg type="s" direction="in"/><arg type="u" direction="in"/><arg type="s" direction="in"/>
  <arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="as" direction="in"/>
  <arg type="a{sv}" direction="in"/><arg type="i" direction="in"/><arg type="u" direction="out"/>
 </method>
 <method name="CloseNotification"><arg type="u" direction="in"/></method>
</interface>
<interface name="org.freedesktop.Application">
 <method name="Activate"><arg type="a{sv}" direction="in"/></method>
</interface>
</node>"""

root = Path(sys.argv[1])
bus = Gio.bus_get_sync(Gio.BusType.SESSION)
owners: dict[int, str] = {}


def log(name, entry):
    with open(root / name, "a", encoding="utf-8") as out:
        out.write(json.dumps(entry) + "\n")


def ask(method, params):
    return bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                         method, params, None, 0, -1).unpack()[0]


def emit(number, name, value):
    signature = "(uu)" if name == "NotificationClosed" else "(us)"
    bus.emit_signal(owners.get(number, list(owners.values())[-1]),
                    "/org/freedesktop/Notifications", "org.freedesktop.Notifications", name,
                    GLib.Variant(signature, (number, value)))


def called(connection, sender, path, interface, method, params, invocation):
    args = params.unpack()
    if method == "Activate":
        log("activated.jsonl", args[0])
        invocation.return_value(None)
    elif method == "CloseNotification":
        log("closed.jsonl", args[0])
        invocation.return_value(None)
        emit(args[0], "NotificationClosed", 3)
    else:
        number = 7 + len(owners)
        owners[number] = sender
        invocation.return_value(GLib.Variant("(u)", (number,)))
        pid = ask("GetConnectionUnixProcessID", GLib.Variant("(s)", (sender,)))
        log("notified.jsonl", {"app": args[0], "title": args[3], "body": args[4],
                               "actions": args[5], "pid": pid})


def obey():
    commands = root / "commands"
    if commands.exists():
        for name, number, value in json.loads(commands.read_text()):
            emit(number, name, value)
        commands.unlink()
    return True


owned = [("org.freedesktop.Notifications", "/org/freedesktop/Notifications")]
if sys.argv[2] == "ptyxis":
    owned.append(("org.gnome.Ptyxis", "/org/gnome/Ptyxis"))
node = Gio.DBusNodeInfo.new_for_xml(XML)
for index, (name, path) in enumerate(owned):
    bus.register_object(path, node.interfaces[index], called)
    ask("RequestName", GLib.Variant("(su)", (name, 0)))
GLib.timeout_add(10, obey)
print("ready", flush=True)
GLib.MainLoop().run()
