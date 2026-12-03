// Lets the Python app ask macOS to redraw its widget: WidgetKit has only a Swift API, so the app
// loads this library with ctypes and calls binjari_reload_widgets() (src/binjari/widget.py).
import WidgetKit

@_cdecl("binjari_reload_widgets")
public func binjariReloadWidgets() {
    WidgetCenter.shared.reloadAllTimelines()
}
