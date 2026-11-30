"""KK2Blender: import Koikatsu CharaStudio scenes exported by the KK2Blender Studio plugin.

Only the UI module touches bpy at import time, so the pure modules (k2t, space, pose, matching,
face, scenefile) can be tested without Blender.
"""


def register():
    from . import endfield_ui, outfits, ui
    ui.register()
    outfits.register()
    endfield_ui.register()


def unregister():
    from . import endfield_ui, outfits, ui
    endfield_ui.unregister()
    outfits.unregister()
    ui.unregister()
