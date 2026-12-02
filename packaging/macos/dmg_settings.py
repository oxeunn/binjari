# dmgbuild settings: the app on the left, an Applications link on the right.
# packaging/macos/build_app.sh passes app= and icon= with -D.
import os

app = defines["app"]  # noqa: F821
name = os.path.basename(app)
files = [app]
symlinks = {"Applications": "/Applications"}
icon = defines["icon"]  # noqa: F821
format = "UDZO"
window_rect = ((200, 200), (540, 380))
default_view = "icon-view"
show_status_bar = False
show_tab_view = False
show_toolbar = False
show_pathbar = False
show_sidebar = False
icon_size = 128
text_size = 13
icon_locations = {name: (140, 170), "Applications": (400, 170)}
