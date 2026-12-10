import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const SERVICE_NAME = 'com.myassistant.WindowControl';
const OBJECT_PATH = '/com/myassistant/WindowControl';

const IFACE_XML = `
<node>
  <interface name="${SERVICE_NAME}">
    <method name="GetMonitorLayout">
      <arg name="json" type="s" direction="out"/>
    </method>
    <method name="ListWindows">
      <arg name="json" type="s" direction="out"/>
    </method>
    <method name="ActivateWindow">
      <arg name="window_id" type="t" direction="in"/>
      <arg name="ok" type="b" direction="out"/>
      <arg name="message" type="s" direction="out"/>
    </method>
    <method name="MoveWindow">
      <arg name="window_id" type="t" direction="in"/>
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
      <arg name="ok" type="b" direction="out"/>
      <arg name="message" type="s" direction="out"/>
    </method>
    <method name="ResizeWindow">
      <arg name="window_id" type="t" direction="in"/>
      <arg name="width" type="i" direction="in"/>
      <arg name="height" type="i" direction="in"/>
      <arg name="ok" type="b" direction="out"/>
      <arg name="message" type="s" direction="out"/>
    </method>
    <method name="MoveResizeWindow">
      <arg name="window_id" type="t" direction="in"/>
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
      <arg name="width" type="i" direction="in"/>
      <arg name="height" type="i" direction="in"/>
      <arg name="ok" type="b" direction="out"/>
      <arg name="message" type="s" direction="out"/>
    </method>
    <method name="MaximizeWindow">
      <arg name="window_id" type="t" direction="in"/>
      <arg name="monitor_index" type="i" direction="in"/>
      <arg name="ok" type="b" direction="out"/>
      <arg name="message" type="s" direction="out"/>
    </method>
  </interface>
</node>
`;

const WindowControlService = GObject.registerClass(
class WindowControlService extends GObject.Object {
    constructor() {
        super();
        this._dbus = Gio.DBusExportedObject.wrapJSObject(IFACE_XML, this);
        this._dbus.export(Gio.DBus.session, OBJECT_PATH);
        this._nameId = Gio.DBus.session.own_name(
            SERVICE_NAME,
            Gio.BusNameOwnerFlags.NONE,
            null,
            () => log(`My_Assistant WindowControl lost name ${SERVICE_NAME}`)
        );
    }

    destroy() {
        if (this._nameId) {
            Gio.DBus.session.unown_name(this._nameId);
            this._nameId = 0;
        }
        this._dbus?.unexport();
        this._dbus?.run_dispose();
        this._dbus = null;
    }

    _metaWindows() {
        return global.get_window_actors()
            .map(a => a.meta_window)
            .filter(w => w && w.get_window_type() === Meta.WindowType.NORMAL);
    }

    _findWindow(windowId) {
        const id = Number(windowId);
        return this._metaWindows().find(w => Number(w.get_id()) === id) || null;
    }

    GetMonitorLayoutAsync(_params, invocation) {
        const lm = Main.layoutManager;
        const primaryIdx = lm.primaryIndex;
        const mons = lm.monitors.map((m, i) => ({
            index: i,
            x: m.x,
            y: m.y,
            width: m.width,
            height: m.height,
            primary: i === primaryIdx,
            scale: global.display.get_monitor_scale(i),
        }));
        invocation.return_value(new GLib.Variant('(s)', [JSON.stringify(mons)]));
    }

    ListWindowsAsync(_params, invocation) {
        const tracker = Shell.WindowTracker.get_default();
        const focused = global.display.get_focus_window();
        const out = this._metaWindows().map(w => {
            const rect = w.get_frame_rect();
            const app = tracker.get_window_app(w);
            return {
                window_id: Number(w.get_id()),
                title: w.get_title() || '',
                app_id: app ? app.get_id() : '',
                wm_class: w.get_wm_class() || '',
                pid: Number(w.get_pid() || 0),
                bounds: {x: rect.x, y: rect.y, width: rect.width, height: rect.height},
                workspace: w.get_workspace() ? w.get_workspace().index() : 0,
                focused: focused ? Number(focused.get_id()) === Number(w.get_id()) : false,
                hidden: Boolean(w.minimized),
                backend: 'my-assistant-gnome-extension',
            };
        });
        invocation.return_value(new GLib.Variant('(s)', [JSON.stringify(out)]));
    }

    ActivateWindowAsync([windowId], invocation) {
        const w = this._findWindow(windowId);
        if (!w) {
            invocation.return_value(new GLib.Variant('(bs)', [false, `Window ${windowId} not found`]));
            return;
        }
        w.activate(global.get_current_time());
        invocation.return_value(new GLib.Variant('(bs)', [true, 'ok']));
    }

    _unmaximize(w) {
        if (w.is_maximized?.())
            w.unmaximize();
        else if (w.get_maximized?.())
            w.unmaximize(Meta.MaximizeFlags.BOTH);
    }

    MoveWindowAsync([windowId, x, y], invocation) {
        const w = this._findWindow(windowId);
        if (!w) {
            invocation.return_value(new GLib.Variant('(bs)', [false, `Window ${windowId} not found`]));
            return;
        }
        this._unmaximize(w);
        w.move_frame(true, x, y);
        invocation.return_value(new GLib.Variant('(bs)', [true, 'ok']));
    }

    ResizeWindowAsync([windowId, width, height], invocation) {
        const w = this._findWindow(windowId);
        if (!w) {
            invocation.return_value(new GLib.Variant('(bs)', [false, `Window ${windowId} not found`]));
            return;
        }
        this._unmaximize(w);
        const rect = w.get_frame_rect();
        w.move_resize_frame(true, rect.x, rect.y, width, height);
        invocation.return_value(new GLib.Variant('(bs)', [true, 'ok']));
    }

    MoveResizeWindowAsync([windowId, x, y, width, height], invocation) {
        const w = this._findWindow(windowId);
        if (!w) {
            invocation.return_value(new GLib.Variant('(bs)', [false, `Window ${windowId} not found`]));
            return;
        }
        this._unmaximize(w);
        w.move_resize_frame(true, x, y, width, height);
        invocation.return_value(new GLib.Variant('(bs)', [true, 'ok']));
    }

    MaximizeWindowAsync([windowId, monitorIndex], invocation) {
        const w = this._findWindow(windowId);
        if (!w) {
            invocation.return_value(new GLib.Variant('(bs)', [false, `Window ${windowId} not found`]));
            return;
        }
        this._unmaximize(w);
        if (monitorIndex >= 0 && monitorIndex < Main.layoutManager.monitors.length) {
            w.move_to_monitor(monitorIndex);
        }
        if (w.maximize.length === 0)
            w.maximize();
        else
            w.maximize(Meta.MaximizeFlags.BOTH);
        invocation.return_value(new GLib.Variant('(bs)', [true, 'ok']));
    }
});

export default class MyAssistantWindowExtension extends Extension {
    enable() {
        this._svc = new WindowControlService();
    }
    disable() {
        this._svc?.destroy();
        this._svc = null;
    }
}
