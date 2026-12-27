# SPDX-License-Identifier: GPL-3.0-or-later
"""Impact: breaks an object only where it gets hit."""
import bpy

from . import core
from .edition import MAX_OBJECTS, MAX_PIECES, PREFIX, TITLE
from .fracture import ImpactError

MATERIALS = [("CONCRETE", "Concrete", "Chunky, heavy fragments")]


def settings_of(context):
    return getattr(context.scene, PREFIX)


def breaks_of(scene):
    return [c for c in scene.collection.children_recursive if "impact_targets" in c]


def targets_of(context):
    hitter = settings_of(context).hitter
    return [o for o in context.selected_objects if o.type == "MESH" and o != hitter]


class ImpactSettings(bpy.types.PropertyGroup):
    hitter: bpy.props.PointerProperty(name="Hitter", type=bpy.types.Object, description="Animated object that hits",
                                      poll=lambda self, ob: ob.type == "MESH")
    material: bpy.props.EnumProperty(name="Material", items=MATERIALS)
    pieces: bpy.props.IntProperty(name="Pieces", default=min(120, MAX_PIECES), min=4, max=MAX_PIECES,
                                  description="Fragments per object")
    reach: bpy.props.FloatProperty(name="Reach", default=.35, min=.01, max=5,
                                   description="How far the damage spreads around the hit")
    held: bpy.props.EnumProperty(name="Held by", items=[
        ("BASE", "Base", "Stands on its base; what loses support falls"),
        ("FRAME", "Frame", "Fixed on its edges, like a window"), ("NONE", "Nothing", "Shatters entirely")])
    floor: bpy.props.EnumProperty(name="Floor", items=[
        ("AUTO", "Automatic", "At the lowest point of the objects"), ("HEIGHT", "Height", "At a chosen height"),
        ("NONE", "None", "Fragments fall forever")])
    floor_height: bpy.props.FloatProperty(name="Height", subtype="DISTANCE")
    colliders: bpy.props.PointerProperty(name="Obstacles", type=bpy.types.Collection,
                                         description="Optional: objects the fragments bounce on")
    seed: bpy.props.IntProperty(name="Seed", default=1, min=0, description="Change it to get another break")


class ImpactBreak(bpy.types.Operator):
    bl_idname, bl_label = f"{PREFIX}.break_objects", "Break on Impact"
    bl_description = "Break the selected objects where the hitter touches them. Originals are kept"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        settings, targets = settings_of(context), targets_of(context)
        if MAX_OBJECTS and len(targets) > MAX_OBJECTS:
            self.report({"ERROR"}, f"{TITLE} breaks one object at a time. Select a single object.")
            return {"CANCELLED"}
        context.window.cursor_set("WAIT") if context.window else None
        try:
            collection = core.break_objects(context, targets, settings.hitter, settings)
        except ImpactError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        finally:
            context.window.cursor_set("DEFAULT") if context.window else None
        self.report({"INFO"}, f"{collection['impact_fragments']} fragments baked to keyframes")
        return {"FINISHED"}


class ImpactRemove(bpy.types.Operator):
    bl_idname, bl_label = f"{PREFIX}.remove", "Remove Break"
    bl_description = "Delete the fragments and show the original again"
    bl_options = {"REGISTER", "UNDO"}
    name: bpy.props.StringProperty()

    def execute(self, context):
        collection = bpy.data.collections.get(self.name)
        if not collection or "impact_targets" not in collection:
            self.report({"ERROR"}, "This break no longer exists.")
            return {"CANCELLED"}
        core.restore(collection)
        return {"FINISHED"}


class ImpactPanel(bpy.types.Panel):
    bl_idname, bl_label, bl_category = f"{PREFIX.upper()}_PT_panel", TITLE, TITLE
    bl_space_type, bl_region_type = "VIEW_3D", "UI"

    def draw(self, context):
        settings, layout = settings_of(context), self.layout
        layout.use_property_split = True
        layout.prop(settings, "hitter")
        for name in ("pieces", "reach", "held", "floor"):
            layout.prop(settings, name)
        if settings.floor == "HEIGHT":
            layout.prop(settings, "floor_height")
        layout.prop(settings, "colliders")
        layout.prop(settings, "seed")
        count = len(targets_of(context))
        too_many = bool(MAX_OBJECTS and count > MAX_OBJECTS)
        row = layout.row()
        row.scale_y = 1.6
        row.enabled = bool(count and settings.hitter and not too_many)
        text = "Pick a hitter first" if not settings.hitter else "Select what to break" if not count else \
            "Select a single object" if too_many else f"Break {count} object{'s' * (count != 1)}"
        row.operator(ImpactBreak.bl_idname, text=text, icon="MOD_PHYSICS")
        self.breaks(context.scene, layout)

    @staticmethod
    def breaks(scene, layout):
        for collection in breaks_of(scene):
            row = layout.row()
            row.label(text=collection.name, icon="OUTLINER_COLLECTION")
            row.operator(ImpactRemove.bl_idname, text="", icon="TRASH").name = collection.name


CLASSES = [ImpactSettings, ImpactBreak, ImpactRemove, ImpactPanel]
for _cls in CLASSES:         # Blender knows a class by its name: two editions must not share theirs
    _cls.__name__ = f"{PREFIX.title().replace('_', '')}{_cls.__name__.removeprefix('Impact')}"


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    setattr(bpy.types.Scene, PREFIX, bpy.props.PointerProperty(type=ImpactSettings))


def unregister():
    delattr(bpy.types.Scene, PREFIX)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
